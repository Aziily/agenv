"""Unit tests for the stdlib-only Gemini-REST-to-Chat-Completions loopback bridge."""

from __future__ import annotations

import http.client
import json
import logging
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from agenv.bridges import (
    GeminiBridgeConfig,
    GeminiToChatBridge,
    normalize_gemini_schema,
    parse_gemini_endpoint_path,
    translate_chat_response_to_gemini,
    translate_gemini_request_to_chat,
    translate_gemini_tools_to_openai,
)


class _MockUpstreamServer:
    def __init__(self, handler_fn: Any) -> None:
        self.requests: list[dict[str, Any]] = []
        self._handler_fn = handler_fn
        parent = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                pass

            def do_POST(self) -> None:  # noqa: N802
                cl = int(self.headers.get("Content-Length", "0") or 0)
                raw = self.rfile.read(cl) if cl > 0 else b""
                payload = json.loads(raw.decode("utf-8")) if raw else {}
                parent.requests.append(
                    {
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "payload": payload,
                    }
                )
                parent._handler_fn(self, payload, len(parent.requests) - 1)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}/v1"

    def __enter__(self) -> _MockUpstreamServer:
        self._thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=3.0)


def _get_json(url: str) -> tuple[int, Any]:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=10) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _post_raw(
    url: str, payload: dict[str, Any], headers: dict[str, str] | None = None
) -> tuple[int, str, str]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **(headers or {})},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.headers.get("Content-Type", ""), r.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read().decode("utf-8")


def _parse_sse_frames(raw_sse: str) -> list[dict[str, Any]]:
    return [
        json.loads(line.strip()[5:].strip())
        for line in raw_sse.splitlines()
        if line.strip().startswith("data:") and line.strip()[5:].strip() not in ("", "[DONE]")
    ]


def test_host_guard_config_endpoint_parsing_and_schema_normalization() -> None:
    for bad in ("0.0.0.0", "::", "example.com", ""):
        with pytest.raises(ValueError, match="loopback"):
            GeminiToChatBridge("https://api.deepseek.com/v1", host=bad)

    bridge = GeminiToChatBridge.from_config(
        GeminiBridgeConfig(
            upstream_base_url="https://api.deepseek.com/v1",
            api_key="sk-test",
            override_model="deepseek-flash",
            timeout_sec=45.0,
        )
    )
    assert bridge.upstream_chat_url == "https://api.deepseek.com/v1/chat/completions"

    assert parse_gemini_endpoint_path("/v1beta/models/gemini-3.1-pro-preview:generateContent") == (
        "gemini-3.1-pro-preview",
        "generateContent",
        False,
    )
    assert parse_gemini_endpoint_path(
        "/v1beta/models/gemini-2.5-flash:streamGenerateContent?alt=sse"
    ) == (
        "gemini-2.5-flash",
        "streamGenerateContent",
        True,
    )
    assert parse_gemini_endpoint_path("/v1beta/models") is None

    # Schema normalization: uppercase types, nullable, min/maxProperties, anyOf/oneOf, $ref
    norm = normalize_gemini_schema(
        {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "OBJECT",
            "minProperties": "1",
            "maxProperties": "12",
            "propertyOrdering": ["path"],
            "properties": {
                "path": {"type": "STRING"},
                "limit": {"type": "INTEGER", "nullable": True},
                "choice": {"anyOf": [{"type": "STRING"}, {"type": "INTEGER"}], "nullable": True},
                "tags": {"type": "ARRAY", "minItems": "1", "items": {"type": "STRING"}},
            },
        }
    )
    assert "$schema" not in norm and norm["minProperties"] == 1 and norm["maxProperties"] == 12
    assert norm["properties"]["limit"] == {"type": ["integer", "null"]}
    assert norm["properties"]["choice"] == {
        "anyOf": [{"type": "string"}, {"type": "integer"}, {"type": "null"}]
    }
    assert "type" not in normalize_gemini_schema(
        {"$ref": "#/$defs/I", "$defs": {"I": {"type": "STRING"}}}
    )

    tools = translate_gemini_tools_to_openai(
        [
            {
                "functionDeclarations": [
                    {
                        "name": "read_file",
                        "parametersJsonSchema": {
                            "type": "object",
                            "properties": {"P": {"type": "string"}},
                        },
                    },
                    {
                        "name": "run_command",
                        "parameters": {"type": "OBJECT", "properties": {"C": {"type": "STRING"}}},
                    },
                    {"name": "read_file", "description": "dup"},
                ]
            }
        ]
    )
    assert [t["function"]["name"] for t in tools] == ["read_file", "run_command"]


def test_request_and_response_translation_multiturn_stale_pending_and_bool_max_tokens() -> None:
    cache = {"call_99": "Running pytest.", 'sig::read_file::{"Path": "/a.py"}': "Reading files."}
    chat = translate_gemini_request_to_chat(
        {
            "systemInstruction": {"parts": [{"text": "Helpful."}]},
            "contents": [
                {"role": "user", "parts": [{"text": "Check"}]},
                {
                    "role": "model",
                    "parts": [{"functionCall": {"name": "read_file", "args": {"Path": "/a.py"}}}],
                },
                {
                    "role": "user",
                    "parts": [{"functionResponse": {"name": "read_file", "response": {"o": "1"}}}],
                },
                {
                    "role": "model",
                    "parts": [{"functionCall": {"id": "call_99", "name": "run", "args": {}}}],
                },
                {
                    "role": "model",
                    "parts": [
                        {
                            "functionResponse": {
                                "id": "call_99",
                                "name": "run",
                                "response": {"o": "ok"},
                            }
                        }
                    ],
                },
            ],
            "generationConfig": {"maxOutputTokens": 4096, "responseMimeType": "application/json"},
            "toolConfig": {
                "functionCallingConfig": {"mode": "ANY", "allowedFunctionNames": ["read_file"]}
            },
        },
        requested_model="gemini-3.1-pro-preview",
        stream=True,
        override_model="deepseek-flash",
        reasoning_cache=cache,
    )
    msgs = chat["messages"]
    assert chat["model"] == "deepseek-flash" and chat["response_format"] == {"type": "json_object"}
    assert msgs[2]["reasoning_content"] == "Reading files."
    assert msgs[4]["reasoning_content"] == "Running pytest." and msgs[5]["role"] == "tool"

    # Boolean max tokens ignored & stale unanswered tool call cleared by normal user turn
    assert "max_tokens" not in translate_gemini_request_to_chat(
        {
            "contents": [{"role": "user", "parts": [{"text": "hi"}]}],
            "generationConfig": {"maxOutputTokens": True},
        }
    )
    stale = translate_gemini_request_to_chat(
        {
            "contents": [
                {"role": "user", "parts": [{"text": "1"}]},
                {
                    "role": "model",
                    "parts": [{"functionCall": {"name": "read_file", "args": {"P": "/old"}}}],
                },
                {"role": "user", "parts": [{"text": "never mind"}]},
                {
                    "role": "model",
                    "parts": [{"functionCall": {"name": "read_file", "args": {"P": "/new"}}}],
                },
                {
                    "role": "user",
                    "parts": [
                        {"functionResponse": {"name": "read_file", "response": {"ok": True}}}
                    ],
                },
            ]
        }
    )["messages"]
    assert stale[4]["tool_call_id"] == stale[3]["tool_calls"][0]["id"]

    # Chat -> Gemini response translation with thought, text, tool call, and usageMetadata
    remembered: dict[str, str] = {}
    gem = translate_chat_response_to_gemini(
        {
            "model": "deepseek-flash",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "reasoning_content": "Inspecting.",
                        "content": "Checking.",
                        "tool_calls": [
                            {
                                "id": "c77",
                                "type": "function",
                                "function": {"name": "read_file", "arguments": '{"P":"/x"}'},
                            }
                        ],
                    },
                }
            ],
            "usage": {
                "prompt_tokens": 10,
                "completion_tokens": 5,
                "total_tokens": 15,
                "prompt_cache_hit_tokens": 4,
            },
        },
        requested_model="gemini-3.1-pro-preview",
        remember_reasoning=lambda k, v: remembered.__setitem__(k, v),
    )
    parts = gem["candidates"][0]["content"]["parts"]
    assert (
        parts[0] == {"thought": True, "text": "Inspecting."}
        and parts[2]["functionCall"]["id"] == "c77"
    )
    assert remembered["c77"] == "Inspecting."


def test_bridge_non_streaming_sse_json_array_and_multiturn_tools() -> None:
    def upstream_handler(
        handler: BaseHTTPRequestHandler, payload: dict[str, Any], idx: int
    ) -> None:
        if not payload.get("stream"):
            body = json.dumps(
                {
                    "id": "c1",
                    "model": payload["model"],
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "stop",
                            "message": {"role": "assistant", "content": "Hello!"},
                        }
                    ],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
                }
            ).encode()
            handler.send_response(200)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", str(len(body)))
            handler.end_headers()
            handler.wfile.write(body)
            return
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.end_headers()
        if idx == 1:
            chunks = [
                {
                    "model": "deepseek-flash",
                    "choices": [{"index": 0, "delta": {"reasoning_content": "Need file."}}],
                },
                {
                    "model": "deepseek-flash",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": None,
                                        "id": "call_ds_01",
                                        "type": "function",
                                        "function": {
                                            "name": "read_file",
                                            "arguments": '{"P":"/d.py"}',
                                        },
                                    }
                                ]
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                },
            ]
        else:
            chunks = [
                {
                    "model": "deepseek-flash",
                    "choices": [{"index": 0, "delta": {"content": "Fixed!"}}],
                },
                {
                    "model": "deepseek-flash",
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                },
            ]
        for ch in chunks:
            handler.wfile.write(f"data: {json.dumps(ch)}\n\n".encode())
        handler.wfile.write(b"data: [DONE]\n\n")
        handler.wfile.flush()

    with (
        _MockUpstreamServer(upstream_handler) as upstream,
        GeminiToChatBridge(
            upstream.base_url, api_key="sk-real-secret", override_model="deepseek-flash"
        ) as bridge,
    ):
        assert _get_json(f"{bridge.base_url}/health") == (200, {"status": "ok"})
        st_m, models = _get_json(f"{bridge.base_url}/v1beta/models")
        assert st_m == 200 and "models/deepseek-flash" in [m["name"] for m in models["models"]]

        # 1. Non-streaming generateContent
        st0, _, raw0 = _post_raw(
            f"{bridge.base_url}/v1beta/models/gemini-3.1-pro-preview:generateContent",
            {"contents": [{"role": "user", "parts": [{"text": "Hi"}]}]},
        )
        assert (
            st0 == 200
            and json.loads(raw0)["candidates"][0]["content"]["parts"][0]["text"] == "Hello!"
        )

        # 2. SSE streaming tool call (null index) + Turn 2 replay restores reasoning_content
        sse_url = (
            f"{bridge.base_url}/v1beta/models/gemini-3.1-pro-preview:streamGenerateContent?alt=sse"
        )
        st1, _, raw1 = _post_raw(
            sse_url, {"contents": [{"role": "user", "parts": [{"text": "Read"}]}]}
        )
        frames1 = _parse_sse_frames(raw1)
        assert (
            st1 == 200
            and frames1[1]["candidates"][0]["content"]["parts"][0]["functionCall"]["id"]
            == "call_ds_01"
        )

        st2, _, raw2 = _post_raw(
            sse_url,
            {
                "contents": [
                    {"role": "user", "parts": [{"text": "Read"}]},
                    {
                        "role": "model",
                        "parts": [{"functionCall": {"name": "read_file", "args": {"P": "/d.py"}}}],
                    },
                    {
                        "role": "user",
                        "parts": [
                            {"functionResponse": {"name": "read_file", "response": {"o": "ok"}}}
                        ],
                    },
                ]
            },
        )
        assert (
            st2 == 200
            and upstream.requests[2]["payload"]["messages"][1]["reasoning_content"] == "Need file."
        )

        # 3. JSON-array mode (no ?alt=sse)
        st3, ctype3, raw3 = _post_raw(
            f"{bridge.base_url}/v1beta/models/gemini-2.5-flash:streamGenerateContent",
            {"contents": [{"role": "user", "parts": [{"text": "ping"}]}]},
        )
        assert st3 == 200 and "application/json" in ctype3 and isinstance(json.loads(raw3), list)


def test_errors_redaction_413_chunked_disconnect_and_concurrency(
    caplog: pytest.LogCaptureFixture,
) -> None:
    sec_up = "sk-super-secret-upstream-token-9876543210"
    sec_cl = "AIzaSySecretClientKey1234567890"

    def upstream_handler(
        handler: BaseHTTPRequestHandler, payload: dict[str, Any], _idx: int
    ) -> None:
        prompt = payload["messages"][-1]["content"]
        if prompt == "auth_err":
            body = json.dumps({"error": {"message": f"Bearer {sec_up} key {sec_cl}"}}).encode()
            handler.send_response(401)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", str(len(body)))
            handler.end_headers()
            handler.wfile.write(body)
            return
        if prompt == "pre_timeout":
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream")
            handler.end_headers()
            handler.wfile.flush()
            time.sleep(0.25)
            return
        if prompt == "arr_disc":
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream")
            handler.send_header("Transfer-Encoding", "chunked")
            handler.end_headers()
            ch = {"model": "m", "choices": [{"index": 0, "delta": {"content": "hi"}}]}
            f = f"data: {json.dumps(ch)}\n\n".encode()
            handler.wfile.write(f"{len(f):x}\r\n".encode() + f + b"\r\nff\r\npartial")
            handler.wfile.flush()
            handler.close_connection = True
            return
        if payload.get("stream"):
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream")
            handler.end_headers()
            ch = {
                "model": "m",
                "choices": [
                    {"index": 0, "delta": {"content": f"sse:{prompt}"}, "finish_reason": "stop"}
                ],
            }
            handler.wfile.write(f"data: {json.dumps(ch)}\n\n".encode())
            handler.wfile.write(b"data: [DONE]\n\n")
            handler.wfile.flush()
            return
        body = json.dumps(
            {
                "model": "m",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": f"json:{prompt}"},
                    }
                ],
            }
        ).encode()
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    caplog.set_level(logging.WARNING, logger="agenv.bridges.gemini_proxy")
    with (
        _MockUpstreamServer(upstream_handler) as upstream,
        GeminiToChatBridge(
            upstream.base_url,
            api_key=sec_up,
            override_model="deepseek-flash",
            max_request_body_bytes=256,
            timeout_sec=0.12,
        ) as bridge,
    ):
        # 401 redaction, 413 oversized, chunked ok, 504 timeout, 502 json-array disconnect
        st401, _, raw401 = _post_raw(
            f"{bridge.base_url}/v1beta/models/gemini-2.5-flash:generateContent?key={sec_cl}",
            {"contents": [{"role": "user", "parts": [{"text": "auth_err"}]}]},
            headers={"X-Goog-Api-Key": sec_cl},
        )
        assert (
            st401 == 401
            and sec_up not in raw401
            and sec_cl not in raw401
            and "[REDACTED]" in raw401
        )

        assert (
            _post_raw(
                f"{bridge.base_url}/v1beta/models/gemini-2.5-flash:generateContent",
                {"contents": [{"role": "user", "parts": [{"text": "x" * 400}]}]},
            )[0]
            == 413
        )

        small = json.dumps({"contents": [{"role": "user", "parts": [{"text": "chk"}]}]}).encode()
        wire = (
            f"{len(small[:15]):x}\r\n".encode()
            + small[:15]
            + b"\r\n"
            + f"{len(small[15:]):x}\r\n".encode()
            + small[15:]
            + b"\r\n0\r\n\r\n"
        )
        conn = http.client.HTTPConnection(bridge.host, bridge.port, timeout=5)
        try:
            conn.putrequest("POST", "/v1beta/models/gemini-2.5-flash:generateContent")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Transfer-Encoding", "chunked")
            conn.endheaders()
            conn.send(wire)
            resp = conn.getresponse()
            assert (
                resp.status == 200
                and json.loads(resp.read().decode())["candidates"][0]["content"]["parts"][0]["text"]
                == "json:chk"
            )
        finally:
            conn.close()

        assert (
            _post_raw(
                f"{bridge.base_url}/v1beta/models/gemini-2.5-flash:streamGenerateContent?alt=sse",
                {"contents": [{"role": "user", "parts": [{"text": "pre_timeout"}]}]},
            )[0]
            == 504
        )
        assert (
            _post_raw(
                f"{bridge.base_url}/v1beta/models/gemini-2.5-flash:streamGenerateContent",
                {"contents": [{"role": "user", "parts": [{"text": "arr_disc"}]}]},
            )[0]
            == 502
        )

        # Concurrent mixed requests remain healthy
        def _worker(i: int) -> tuple[int, str]:
            if i % 2 == 0:
                st, _, raw = _post_raw(
                    f"{bridge.base_url}/v1beta/models/gemini-2.5-flash:generateContent",
                    {"contents": [{"role": "user", "parts": [{"text": f"r{i}"}]}]},
                )
                return st, json.loads(raw)["candidates"][0]["content"]["parts"][0]["text"]
            st, _, raw = _post_raw(
                f"{bridge.base_url}/v1beta/models/gemini-2.5-flash:streamGenerateContent?alt=sse",
                {"contents": [{"role": "user", "parts": [{"text": f"r{i}"}]}]},
            )
            return st, _parse_sse_frames(raw)[0]["candidates"][0]["content"]["parts"][0]["text"]

        with ThreadPoolExecutor(max_workers=6) as pool:
            for i, (st, txt) in enumerate(pool.map(_worker, range(6))):
                assert st == 200 and txt == f"{'json' if i % 2 == 0 else 'sse'}:r{i}"
