"""Shared stdlib-only infrastructure for local loopback protocol bridges.

Centralizes loopback host validation, bounded LRU reasoning cache, redacted logger
creation, bounded HTTP request body reading (including ``Transfer-Encoding: chunked``),
leak-safe ``urllib`` upstream calls, and HTTP server lifecycle management shared by
:mod:`agpkg.bridges.gemini_proxy` and :mod:`agpkg.bridges.responses_proxy`.
"""

from __future__ import annotations

import hmac
import http.client
import json
import logging
import os
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import OrderedDict
from collections.abc import Callable, Iterable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Self

from agpkg.redaction import SecretRedactingFilter, redact_secrets

LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
MAX_REASONING_CACHE_SIZE: int = 512
MAX_REQUEST_BODY_BYTES: int = 64 * 1024 * 1024

_READ_CHUNK_SIZE = 65536
_MAX_CHUNK_LINE_BYTES = 65536


class RequestBodyError(Exception):
    """Raised when an incoming HTTP request body is malformed or exceeds limits."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


class RequestBodyTooLargeError(RequestBodyError):
    """Raised when an incoming HTTP request body exceeds ``MAX_REQUEST_BODY_BYTES``."""

    def __init__(self, message: str) -> None:
        super().__init__(413, message)


class UpstreamRequestError(Exception):
    """Structured error raised when opening an upstream Chat Completions request fails."""

    def __init__(
        self,
        status_code: int,
        message: str,
        *,
        error_type: str = "upstream_error",
        code: str | None = None,
        is_http_error: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.error_type = error_type
        self.code = code
        self.is_http_error = is_http_error


class ClientDisconnectedError(Exception):
    """Internal sentinel indicating the downstream client closed the socket."""


def new_id(prefix: str) -> str:
    """Generate a compact random identifier with the given prefix."""
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def validate_loopback_host(host: str, *, bridge_name: str = "Bridge") -> str:
    """Validate that ``host`` is strictly a loopback address."""
    cleaned = host.strip()
    if cleaned not in LOOPBACK_HOSTS:
        raise ValueError(
            f"{bridge_name} only binds to loopback hosts "
            f"({', '.join(sorted(LOOPBACK_HOSTS))}), got {host!r}"
        )
    return cleaned


def resolve_chat_completions_url(base_url: str) -> str:
    """Normalize an OpenAI-compatible HTTP(S) base URL into a ``/chat/completions`` URL."""
    base = base_url.strip().rstrip("/")
    if not base:
        raise ValueError("upstream_base_url must be non-empty")
    parsed = urllib.parse.urlsplit(base)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValueError(
            f"upstream_base_url must use http:// or https:// with a host, got {base_url!r}"
        )
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


def extract_error_message(body_bytes: bytes, status: int | str) -> str:
    """Extract a concise human-readable error message from an upstream error payload."""
    fallback = f"Upstream returned HTTP {status}" if isinstance(status, int) else str(status)
    text = body_bytes.decode("utf-8", errors="replace").strip()
    if not text:
        return fallback
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"])
            if isinstance(err, str) and err:
                return err
            if parsed.get("message"):
                return str(parsed["message"])
    except ValueError:
        pass
    return text[:500]


def make_redacted_bridge_logger(name: str) -> logging.Logger:
    """Return a module logger with :class:`SecretRedactingFilter` attached once."""
    log = logging.getLogger(name)
    if not any(isinstance(f, SecretRedactingFilter) for f in log.filters):
        log.addFilter(SecretRedactingFilter())
    return log


class ReasoningCache:
    """Thread-safe bounded LRU cache for upstream ``reasoning_content`` strings."""

    def __init__(self, max_size: int = MAX_REASONING_CACHE_SIZE) -> None:
        self._max_size = max(1, int(max_size))
        self._lock = threading.Lock()
        self._data: OrderedDict[str, str] = OrderedDict()

    def remember(self, key: str, text: str) -> None:
        """Insert or refresh ``key -> text``, evicting the least-recently-used entry if full."""
        if not key:
            return
        with self._lock:
            self._data[key] = text
            self._data.move_to_end(key)
            while len(self._data) > self._max_size:
                self._data.popitem(last=False)

    def get(self, key: str, default: str | None = None) -> str | None:
        """Look up ``key`` without leaking internal lock state."""
        if not key:
            return default
        with self._lock:
            if key not in self._data:
                return default
            self._data.move_to_end(key)
            return self._data[key]

    def snapshot(self) -> dict[str, str]:
        """Return a shallow copy of the current cache contents."""
        with self._lock:
            return dict(self._data)

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)


def _read_exact(rfile: Any, size: int) -> bytes:
    chunks: list[bytes] = []
    remaining = size
    while remaining > 0:
        piece = rfile.read(min(remaining, _READ_CHUNK_SIZE))
        if not piece:
            raise RequestBodyError(400, "Truncated request body")
        chunks.append(piece)
        remaining -= len(piece)
    return b"".join(chunks)


def _read_chunked_body(rfile: Any, *, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        size_line = rfile.readline(_MAX_CHUNK_LINE_BYTES + 1)
        if not size_line:
            raise RequestBodyError(400, "Truncated chunked request body")
        if len(size_line) > _MAX_CHUNK_LINE_BYTES:
            raise RequestBodyError(400, "Chunk size header line too long")
        size_str = size_line.split(b";", 1)[0].strip()
        try:
            chunk_size = int(size_str, 16)
        except ValueError as exc:
            raise RequestBodyError(400, "Invalid chunked transfer encoding") from exc
        if chunk_size < 0:
            raise RequestBodyError(400, "Invalid chunked transfer encoding")
        if chunk_size == 0:
            while True:
                trailer = rfile.readline(_MAX_CHUNK_LINE_BYTES + 1)
                if not trailer or trailer in (b"\r\n", b"\n"):
                    break
                if len(trailer) > _MAX_CHUNK_LINE_BYTES:
                    raise RequestBodyError(400, "Chunk trailer line too long")
            break
        if total + chunk_size > max_bytes:
            raise RequestBodyTooLargeError(
                f"Request body exceeds maximum allowed size of {max_bytes} bytes"
            )
        chunks.append(_read_exact(rfile, chunk_size))
        total += chunk_size
        crlf = rfile.readline(_MAX_CHUNK_LINE_BYTES + 1)
        if crlf not in (b"\r\n", b"\n"):
            raise RequestBodyError(400, "Invalid chunk terminator")
    return b"".join(chunks)


def read_http_request_body(
    rfile: Any,
    headers: Any,
    *,
    max_bytes: int | None = None,
) -> bytes:
    """Read an HTTP request body enforcing ``max_bytes`` (HTTP 413) and chunked encoding."""
    limit = MAX_REQUEST_BODY_BYTES if max_bytes is None else max_bytes
    transfer_encoding = str(headers.get("Transfer-Encoding", "") or "")
    te_tokens = [tok.strip().lower() for tok in transfer_encoding.split(",") if tok.strip()]
    if "chunked" in te_tokens:
        return _read_chunked_body(rfile, max_bytes=limit)

    raw_cl = headers.get("Content-Length")
    if raw_cl is None or not str(raw_cl).strip():
        return b""
    try:
        content_length = int(str(raw_cl).strip())
    except ValueError as exc:
        raise RequestBodyError(400, "Invalid Content-Length header") from exc
    if content_length < 0:
        raise RequestBodyError(400, "Invalid Content-Length header")
    if content_length > limit:
        raise RequestBodyTooLargeError(
            f"Request body exceeds maximum allowed size of {limit} bytes"
        )
    if content_length == 0:
        return b""
    return _read_exact(rfile, content_length)


def send_json_response(
    handler: BaseHTTPRequestHandler,
    status_code: int,
    payload: Any,
) -> None:
    """Serialize ``payload`` as UTF-8 JSON and send with ``Connection: close``."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.close_connection = True
    handler.send_response(status_code)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Connection", "close")
    handler.end_headers()
    handler.wfile.write(body)
    handler.wfile.flush()


def _build_upstream_ssl_context(url: str) -> ssl.SSLContext | None:
    """Build a verified SSLContext for HTTPS URLs preserving SSL_CERT_DIR/capath."""
    if not url.lower().startswith("https://"):
        return None
    for env_key in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE"):
        cafile = os.environ.get(env_key, "").strip()
        if cafile and os.path.isfile(cafile):
            return ssl.create_default_context(cafile=cafile)
    ctx = ssl.create_default_context()
    try:
        if ctx.cert_store_stats().get("x509_ca", 0) == 0:
            import certifi  # type: ignore[import-not-found]

            # Augment existing context instead of replacing so SSL_CERT_DIR / capath remain active.
            ctx.load_verify_locations(cafile=certifi.where())
    except Exception:
        pass
    return ctx


def open_upstream_chat_request(
    url: str,
    chat_payload: dict[str, Any],
    *,
    api_key: str = "",
    stream: bool = False,
    timeout_sec: float = 120.0,
) -> Any:
    """POST ``chat_payload`` to an OpenAI Chat Completions endpoint using stdlib ``urllib``.

    Always closes :class:`urllib.error.HTTPError` via ``with exc:`` so response file
    descriptors never leak, and normalizes transport failures into
    :class:`UpstreamRequestError`.
    """
    upstream_headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream" if stream else "application/json",
    }
    if api_key:
        upstream_headers["Authorization"] = f"Bearer {api_key}"

    upstream_req = urllib.request.Request(
        url,
        data=json.dumps(chat_payload, ensure_ascii=False).encode("utf-8"),
        headers=upstream_headers,
        method="POST",
    )

    try:
        ssl_ctx = _build_upstream_ssl_context(url)
        if ssl_ctx is not None:
            return urllib.request.urlopen(upstream_req, timeout=timeout_sec, context=ssl_ctx)
        return urllib.request.urlopen(upstream_req, timeout=timeout_sec)
    except urllib.error.HTTPError as exc:
        with exc:
            try:
                err_body = exc.read()
            except Exception:
                err_body = b""
        msg = extract_error_message(err_body, exc.code)
        raise UpstreamRequestError(
            status_code=exc.code,
            message=msg,
            error_type="upstream_error",
            code=str(exc.code),
            is_http_error=True,
        ) from exc
    except TimeoutError as exc:
        raise UpstreamRequestError(
            status_code=504,
            message=f"Upstream request timed out: {exc}",
            error_type="upstream_timeout",
        ) from exc
    except urllib.error.URLError as exc:
        status = 504 if isinstance(exc.reason, TimeoutError) else 502
        raise UpstreamRequestError(
            status_code=status,
            message=f"Upstream connection error: {exc.reason}",
            error_type="upstream_connection_error",
        ) from exc
    except http.client.HTTPException as exc:
        raise UpstreamRequestError(
            status_code=502,
            message=f"Upstream HTTP protocol error: {exc}",
            error_type="upstream_error",
        ) from exc
    except OSError as exc:
        status = 504 if isinstance(exc, TimeoutError) else 502
        raise UpstreamRequestError(
            status_code=status,
            message=f"Upstream connection error: {exc}",
            error_type="upstream_connection_error",
        ) from exc
    except Exception as exc:
        raise UpstreamRequestError(
            status_code=502,
            message=f"Unexpected upstream error: {exc}",
            error_type="upstream_error",
        ) from exc


class LoopbackBridgeHTTPServer(ThreadingHTTPServer):
    """Multi-threaded loopback HTTP server bound to a bridge instance."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_cls: type[BaseHTTPRequestHandler],
        bridge: Any,
    ) -> None:
        self.address_family = socket.AF_INET6 if ":" in server_address[0] else socket.AF_INET
        self.bridge = bridge
        super().__init__(server_address, handler_cls)


class BaseLoopbackBridge:
    """Shared lifecycle and configuration base for local loopback protocol bridges."""

    _handler_cls: type[BaseHTTPRequestHandler]
    _thread_name: str = "agpkg-bridge"
    _base_url_suffix: str = ""

    def __init__(
        self,
        upstream_base_url: str,
        api_key: str | None = None,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        default_model: str = "deepseek-chat",
        model_map: dict[str, str] | None = None,
        override_model: str | None = None,
        timeout_sec: float = 120.0,
        include_stream_usage: bool = True,
        max_request_body_bytes: int | None = None,
        expected_auth_token: str | None = None,
    ) -> None:
        self.host = validate_loopback_host(host, bridge_name=type(self).__name__)
        self.requested_port = int(port)
        self.upstream_base_url = upstream_base_url.strip().rstrip("/")
        self.upstream_chat_url = resolve_chat_completions_url(upstream_base_url)
        self.api_key = api_key.strip() if isinstance(api_key, str) and api_key.strip() else None
        if expected_auth_token is not None:
            cleaned_tok = expected_auth_token.strip()
            if not cleaned_tok:
                raise ValueError("expected_auth_token must be non-empty when provided")
            self.expected_auth_token: str | None = cleaned_tok
        else:
            self.expected_auth_token = None
        self.default_model = default_model
        self.model_map = dict(model_map) if model_map else {}
        self.override_model = override_model.strip() if override_model else None
        self.timeout_sec = float(timeout_sec)
        self.include_stream_usage = bool(include_stream_usage)
        self.max_request_body_bytes = max_request_body_bytes

        self._server: LoopbackBridgeHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._reasoning_cache = ReasoningCache(MAX_REASONING_CACHE_SIZE)

    def verify_client_token(self, candidates: Iterable[str]) -> bool:
        """Verify incoming loopback client auth token using constant-time comparison."""
        if self.expected_auth_token is None:
            return True
        for cand in candidates:
            if cand and hmac.compare_digest(cand, self.expected_auth_token):
                return True
        return False

    @property
    def port(self) -> int:
        if self._server is None:
            raise RuntimeError(f"{type(self).__name__} is not running")
        return int(self._server.server_address[1])

    @property
    def base_url(self) -> str:
        host_part = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host_part}:{self.port}{self._base_url_suffix}"

    def remember_reasoning(self, key: str, reasoning_content: str) -> None:
        """Store upstream ``reasoning_content`` in the bounded thread-safe LRU cache."""
        self._reasoning_cache.remember(key, reasoning_content)

    def snapshot_reasoning_cache(self) -> dict[str, str]:
        """Return a snapshot dictionary of cached reasoning entries."""
        return self._reasoning_cache.snapshot()

    def start(self) -> Self:
        """Start the loopback bridge server in a background daemon thread."""
        if self._server is not None:
            return self
        server = LoopbackBridgeHTTPServer(
            (self.host, self.requested_port),
            self._handler_cls,
            self,
        )
        thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.1},
            name=self._thread_name,
            daemon=True,
        )
        thread.start()
        self._server = server
        self._thread = thread
        return self

    def stop(self) -> None:
        """Stop the loopback bridge server and release its socket."""
        server = self._server
        thread = self._thread
        self._server = None
        self._thread = None
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None and thread.is_alive():
            thread.join(timeout=5.0)

    def serve_forever_blocking(
        self,
        *,
        label: str,
        on_ready: Callable[[str], None] | None = None,
    ) -> None:
        """Start the loopback bridge and block until KeyboardInterrupt, always stopping cleanly."""
        self.start()
        try:
            if on_ready is not None:
                on_ready(self.base_url)
            else:
                print(
                    f"agpkg {label} bridge listening on {self.base_url} "
                    f"-> {redact_secrets(self.upstream_chat_url)}",
                    flush=True,
                )
            while True:
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()
