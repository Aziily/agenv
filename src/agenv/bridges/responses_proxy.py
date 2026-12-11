"""Local HTTP bridge translating OpenAI Responses API to OpenAI Chat Completions API.

Enables OpenAI Codex CLI (which uses ``wire_api = "responses"`` / ``POST /v1/responses``)
to operate against any OpenAI Chat Completions provider (such as DeepSeek API at
``https://api.deepseek.com/chat/completions``) using Python stdlib only.

Security invariants:
- Binds strictly to loopback addresses (default ``127.0.0.1:0``).
- Never logs, echoes, or persists ``Authorization`` headers, API keys, or secrets
  (all log and error text passes through :func:`agenv.redaction.redact_secrets`).
"""

from __future__ import annotations

import json
import logging
import socket
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections import OrderedDict
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from agenv.redaction import SecretRedactingFilter, redact_secrets

logger = logging.getLogger(__name__)
if not any(isinstance(f, SecretRedactingFilter) for f in logger.filters):
    logger.addFilter(SecretRedactingFilter())

_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
_MAX_REASONING_CACHE_SIZE = 512


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def _validate_loopback_host(host: str) -> str:
    cleaned = host.strip()
    if cleaned not in _LOOPBACK_HOSTS:
        raise ValueError(
            f"ResponsesToChatBridge only binds to loopback hosts "
            f"({', '.join(sorted(_LOOPBACK_HOSTS))}), got {host!r}"
        )
    return cleaned


def _resolve_chat_completions_url(upstream_base_url: str) -> str:
    base = upstream_base_url.strip().rstrip("/")
    if not base:
        raise ValueError("upstream_base_url must be non-empty")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


def _extract_text_from_parts(content: Any) -> str:
    """Flatten Responses API content parts (or string/dict) into plain text."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        chunks: list[str] = []
        for part in content:
            if isinstance(part, str):
                chunks.append(part)
            elif isinstance(part, dict):
                ptype = part.get("type", "")
                if ptype in ("input_text", "output_text", "text", "summary_text", "reasoning_text"):
                    text = part.get("text")
                    if isinstance(text, str):
                        chunks.append(text)
                elif ptype == "refusal":
                    refusal = part.get("refusal")
                    if isinstance(refusal, str):
                        chunks.append(refusal)
                elif "text" in part and isinstance(part["text"], str):
                    chunks.append(part["text"])
                else:
                    chunks.append(json.dumps(part, ensure_ascii=False))
            else:
                chunks.append(str(part))
        return "\n".join(c for c in chunks if c)
    if isinstance(content, dict):
        if isinstance(content.get("text"), str):
            return content["text"]
        return json.dumps(content, ensure_ascii=False)
    return str(content)


def _convert_user_content(content: Any) -> str | list[dict[str, Any]]:
    """Convert Responses API user message content to Chat Completions content."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return _extract_text_from_parts(content)

    has_non_text = any(
        isinstance(p, dict) and p.get("type") in ("input_image", "image_url") for p in content
    )
    if not has_non_text:
        return _extract_text_from_parts(content)

    blocks: list[dict[str, Any]] = []
    for part in content:
        if isinstance(part, str):
            blocks.append({"type": "text", "text": part})
        elif isinstance(part, dict):
            ptype = part.get("type", "")
            if ptype in ("input_text", "output_text", "text"):
                blocks.append({"type": "text", "text": str(part.get("text", ""))})
            elif ptype == "input_image":
                img_url = part.get("image_url")
                if isinstance(img_url, dict):
                    blocks.append({"type": "image_url", "image_url": img_url})
                elif isinstance(img_url, str) and img_url:
                    img_obj: dict[str, Any] = {"url": img_url}
                    if part.get("detail"):
                        img_obj["detail"] = part["detail"]
                    blocks.append({"type": "image_url", "image_url": img_obj})
            elif ptype == "image_url":
                blocks.append(part)
            elif "text" in part:
                blocks.append({"type": "text", "text": str(part["text"])})
    return blocks or ""


def _extract_reasoning_item_text(item: dict[str, Any]) -> str:
    """Extract text from a Responses API ``reasoning`` input item."""
    for field in ("summary", "content"):
        val = item.get(field)
        if val:
            text = _extract_text_from_parts(val)
            if text:
                return text
    if isinstance(item.get("text"), str):
        return item["text"]
    return ""


def _translate_tools(
    raw_tools: Any,
) -> tuple[list[dict[str, Any]], set[str]]:
    """Translate Responses API ``tools`` into Chat Completions function tools.

    Returns ``(chat_tools, custom_tool_names)``.
    """
    if not isinstance(raw_tools, list):
        return [], set()

    chat_tools: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    custom_tool_names: set[str] = set()

    def _add_function_tool(
        name: str,
        description: str = "",
        parameters: Any = None,
    ) -> None:
        clean_name = name.strip()
        if not clean_name or clean_name in seen_names:
            return
        seen_names.add(clean_name)
        params = (
            parameters
            if isinstance(parameters, dict)
            else {"type": "object", "properties": {}}
        )
        fn_def: dict[str, Any] = {
            "name": clean_name,
            "parameters": params,
        }
        if description:
            fn_def["description"] = description
        chat_tools.append({"type": "function", "function": fn_def})

    def _visit_tool(tool: Any) -> None:
        if not isinstance(tool, dict):
            return
        ttype = tool.get("type", "")
        if ttype == "function":
            # Responses API uses flat {type, name, description, parameters};
            # accept nested {type, function: {...}} defensively as well.
            if isinstance(tool.get("function"), dict):
                fn = tool["function"]
                _add_function_tool(
                    str(fn.get("name", "")),
                    str(fn.get("description", "")),
                    fn.get("parameters"),
                )
            else:
                _add_function_tool(
                    str(tool.get("name", "")),
                    str(tool.get("description", "")),
                    tool.get("parameters"),
                )
        elif ttype == "namespace":
            nested = tool.get("tools")
            if isinstance(nested, list):
                for sub in nested:
                    _visit_tool(sub)
        elif ttype == "custom":
            cname = str(tool.get("name", "")).strip()
            if cname:
                custom_tool_names.add(cname)
                _add_function_tool(
                    cname,
                    str(tool.get("description", "")),
                    {
                        "type": "object",
                        "properties": {
                            "input": {
                                "type": "string",
                                "description": "Raw input payload for the custom tool.",
                            }
                        },
                        "required": ["input"],
                    },
                )
        elif ttype in ("shell", "local_shell"):
            sname = str(tool.get("name") or ttype)
            _add_function_tool(
                sname,
                str(tool.get("description") or "Execute a shell command in the workspace."),
                {
                    "type": "object",
                    "properties": {
                        "command": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Command and arguments to execute.",
                        }
                    },
                    "required": ["command"],
                },
            )
        # Other built-in Responses-only tools (e.g. web_search, file_search) are skipped.

    for entry in raw_tools:
        _visit_tool(entry)

    return chat_tools, custom_tool_names


def extract_tool_namespaces(raw_tools: Any) -> dict[str, str]:
    """Map nested tool names declared inside ``type == "namespace"`` blocks to their namespace.

    Codex CLI (>= 0.175.0) declares native multi-agent tools (``spawn_agent``, ``wait_agent``,
    ``send_input``, ``close_agent``, etc.) under a Responses API ``namespace`` tool such as
    ``multi_agent_v1`` or ``collaboration`` and requires returned ``function_call`` items to
    echo that ``namespace`` field.
    """
    if not isinstance(raw_tools, list):
        return {}

    namespaces: dict[str, str] = {}

    def _collect(tool: Any, current_ns: str | None) -> None:
        if not isinstance(tool, dict):
            return
        ttype = tool.get("type", "")
        if ttype == "namespace":
            ns_name = str(tool.get("name", "")).strip() or current_ns
            nested = tool.get("tools")
            if isinstance(nested, list):
                for sub in nested:
                    _collect(sub, ns_name)
        elif current_ns:
            if ttype == "function":
                if isinstance(tool.get("function"), dict):
                    tname = str(tool["function"].get("name", "")).strip()
                else:
                    tname = str(tool.get("name", "")).strip()
                if tname and tname not in namespaces:
                    namespaces[tname] = current_ns
            elif ttype in ("custom", "shell", "local_shell"):
                tname = str(tool.get("name") or ttype).strip()
                if tname and tname not in namespaces:
                    namespaces[tname] = current_ns

    for entry in raw_tools:
        _collect(entry, None)

    return namespaces


def _translate_tool_choice(raw_choice: Any) -> Any:
    if raw_choice is None:
        return None
    if isinstance(raw_choice, str) and raw_choice in ("auto", "none", "required"):
        return raw_choice
    if isinstance(raw_choice, dict):
        if raw_choice.get("type") == "function" and raw_choice.get("name"):
            return {"type": "function", "function": {"name": str(raw_choice["name"])}}
        if (
            raw_choice.get("type") == "function"
            and isinstance(raw_choice.get("function"), dict)
            and raw_choice["function"].get("name")
        ):
            return raw_choice
    return None


def _translate_text_format(text_cfg: Any) -> dict[str, Any] | None:
    if not isinstance(text_cfg, dict):
        return None
    fmt = text_cfg.get("format")
    if not isinstance(fmt, dict):
        return None
    ftype = fmt.get("type")
    if ftype == "json_object":
        return {"type": "json_object"}
    if ftype == "json_schema" and isinstance(fmt.get("schema"), dict):
        schema_obj: dict[str, Any] = {
            "name": str(fmt.get("name") or "response_schema"),
            "schema": fmt["schema"],
        }
        if "strict" in fmt:
            schema_obj["strict"] = bool(fmt["strict"])
        return {"type": "json_schema", "json_schema": schema_obj}
    return None


def translate_responses_request_to_chat(
    payload: dict[str, Any],
    *,
    default_model: str = "deepseek-chat",
    model_map: dict[str, str] | None = None,
    override_model: str | None = None,
    reasoning_by_call_id: dict[str, str] | None = None,
    include_stream_usage: bool = True,
) -> tuple[dict[str, Any], set[str]]:
    """Translate an OpenAI Responses API request payload into a Chat Completions request.

    Returns ``(chat_payload, custom_tool_names)``.
    """
    req_model = str(payload.get("model") or "").strip()
    if override_model:
        target_model = override_model
    elif model_map and req_model in model_map:
        target_model = model_map[req_model]
    else:
        target_model = req_model or default_model

    messages: list[dict[str, Any]] = []
    instructions = payload.get("instructions")
    if isinstance(instructions, str) and instructions.strip():
        messages.append({"role": "system", "content": instructions})

    pending_reasoning: str | None = None
    reasoning_cache = reasoning_by_call_id or {}

    raw_input = payload.get("input")
    if isinstance(raw_input, str):
        messages.append({"role": "user", "content": raw_input})
    elif isinstance(raw_input, list):
        for item in raw_input:
            if isinstance(item, str):
                messages.append({"role": "user", "content": item})
                pending_reasoning = None
                continue
            if not isinstance(item, dict):
                continue

            itype = item.get("type")
            if itype == "reasoning":
                rtext = _extract_reasoning_item_text(item)
                if rtext:
                    pending_reasoning = (
                        f"{pending_reasoning}\n{rtext}" if pending_reasoning else rtext
                    )
                continue

            if itype == "message" or (itype is None and "role" in item):
                role = str(item.get("role", "user")).strip().lower()
                if role == "developer":
                    role = "system"
                raw_content = item.get("content")
                if role == "user":
                    content_val: Any = _convert_user_content(raw_content)
                else:
                    content_val = _extract_text_from_parts(raw_content)

                msg: dict[str, Any] = {"role": role, "content": content_val}
                if role == "assistant" and pending_reasoning is not None:
                    msg["reasoning_content"] = pending_reasoning
                    pending_reasoning = None
                elif role != "assistant":
                    pending_reasoning = None
                messages.append(msg)
                continue

            if itype in ("function_call", "custom_tool_call", "local_shell_call"):
                call_id = str(item.get("call_id") or item.get("id") or _new_id("call"))
                if itype == "function_call":
                    fn_name = str(item.get("name", ""))
                    raw_args = item.get("arguments", "{}")
                    args_str = (
                        raw_args
                        if isinstance(raw_args, str)
                        else json.dumps(raw_args, ensure_ascii=False)
                    )
                elif itype == "custom_tool_call":
                    fn_name = str(item.get("name", ""))
                    raw_in = item.get("input", "")
                    args_str = json.dumps({"input": raw_in}, ensure_ascii=False)
                else:
                    fn_name = "local_shell"
                    action = item.get("action") or {}
                    args_str = json.dumps(
                        {"command": action.get("command", [])},
                        ensure_ascii=False,
                    )

                tc_obj = {
                    "id": call_id,
                    "type": "function",
                    "function": {"name": fn_name, "arguments": args_str},
                }
                cached_rc = reasoning_cache.get(call_id)
                resolved_rc = pending_reasoning if pending_reasoning is not None else cached_rc
                pending_reasoning = None

                # Group consecutive tool calls (or text + tool calls) into one assistant turn.
                if messages and messages[-1].get("role") == "assistant":
                    last_asst = messages[-1]
                    last_asst.setdefault("tool_calls", []).append(tc_obj)
                    if resolved_rc is not None and "reasoning_content" not in last_asst:
                        last_asst["reasoning_content"] = resolved_rc
                else:
                    asst_msg: dict[str, Any] = {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [tc_obj],
                    }
                    if resolved_rc is not None:
                        asst_msg["reasoning_content"] = resolved_rc
                    messages.append(asst_msg)
                continue

            if itype in (
                "function_call_output",
                "custom_tool_call_output",
                "local_shell_call_output",
            ):
                call_id = str(item.get("call_id") or item.get("id") or "")
                output_str = _extract_text_from_parts(item.get("output"))
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": output_str,
                    }
                )
                pending_reasoning = None
                continue

    if not messages:
        messages.append({"role": "user", "content": ""})

    stream = bool(payload.get("stream", False))
    chat_payload: dict[str, Any] = {
        "model": target_model,
        "messages": messages,
        "stream": stream,
    }
    if stream and include_stream_usage:
        chat_payload["stream_options"] = {"include_usage": True}

    chat_tools, custom_tool_names = _translate_tools(payload.get("tools"))
    if chat_tools:
        chat_payload["tools"] = chat_tools
        translated_choice = _translate_tool_choice(payload.get("tool_choice"))
        if translated_choice is not None:
            chat_payload["tool_choice"] = translated_choice
        if payload.get("parallel_tool_calls") is not None:
            chat_payload["parallel_tool_calls"] = bool(payload["parallel_tool_calls"])

    max_output_tokens = payload.get("max_output_tokens")
    if isinstance(max_output_tokens, int) and max_output_tokens > 0:
        chat_payload["max_tokens"] = max_output_tokens

    for opt_key in ("temperature", "top_p", "stop", "user"):
        if payload.get(opt_key) is not None:
            chat_payload[opt_key] = payload[opt_key]

    resp_format = _translate_text_format(payload.get("text"))
    if resp_format is not None:
        chat_payload["response_format"] = resp_format

    return chat_payload, custom_tool_names


def _translate_usage(usage: Any) -> dict[str, Any]:
    if not isinstance(usage, dict):
        return {
            "input_tokens": 0,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens": 0,
            "output_tokens_details": {"reasoning_tokens": 0},
            "total_tokens": 0,
        }
    prompt_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    completion_tokens = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))
    prompt_details = usage.get("prompt_tokens_details") or {}
    cached_tokens = int(
        prompt_details.get("cached_tokens")
        or usage.get("prompt_cache_hit_tokens")
        or 0
    )
    completion_details = usage.get("completion_tokens_details") or {}
    reasoning_tokens = int(completion_details.get("reasoning_tokens") or 0)
    return {
        "input_tokens": prompt_tokens,
        "input_tokens_details": {"cached_tokens": cached_tokens},
        "output_tokens": completion_tokens,
        "output_tokens_details": {"reasoning_tokens": reasoning_tokens},
        "total_tokens": total_tokens,
    }


def _build_tool_output_item(
    *,
    item_id: str,
    call_id: str,
    name: str,
    arguments: str,
    custom_tool_names: set[str],
    tool_namespaces: dict[str, str] | None = None,
    status: str = "completed",
) -> dict[str, Any]:
    if name in custom_tool_names:
        raw_input = arguments
        try:
            parsed = json.loads(arguments)
            if isinstance(parsed, dict) and "input" in parsed:
                raw_input = str(parsed["input"])
        except (TypeError, ValueError):
            pass
        item: dict[str, Any] = {
            "id": item_id,
            "type": "custom_tool_call",
            "status": status,
            "call_id": call_id,
            "name": name,
            "input": raw_input,
        }
        ns = (tool_namespaces or {}).get(name)
        if ns:
            item["namespace"] = ns
        return item
    fc_item: dict[str, Any] = {
        "id": item_id,
        "type": "function_call",
        "status": status,
        "call_id": call_id,
        "name": name,
        "arguments": arguments,
    }
    ns = (tool_namespaces or {}).get(name)
    if ns:
        fc_item["namespace"] = ns
    return fc_item


def translate_chat_response_to_responses(
    chat_resp: dict[str, Any],
    *,
    requested_model: str = "",
    custom_tool_names: set[str] | None = None,
    tool_namespaces: dict[str, str] | None = None,
    remember_reasoning: Callable[[str, str], None] | None = None,
) -> dict[str, Any]:
    """Translate a non-streaming Chat Completions JSON response into a Responses API object."""
    custom_names = custom_tool_names or set()
    resp_id = _new_id("resp")
    created_at = int(chat_resp.get("created") or time.time())
    model = str(chat_resp.get("model") or requested_model or "")

    choices = chat_resp.get("choices") or []
    choice = choices[0] if choices and isinstance(choices[0], dict) else {}
    message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
    finish_reason = choice.get("finish_reason")
    reasoning_content = message.get("reasoning_content")

    output_items: list[dict[str, Any]] = []
    text_parts: list[str] = []

    content = message.get("content")
    if isinstance(content, str) and content:
        text_parts.append(content)
        output_items.append(
            {
                "id": _new_id("msg"),
                "type": "message",
                "status": "completed",
                "role": "assistant",
                "content": [
                    {
                        "type": "output_text",
                        "text": content,
                        "annotations": [],
                    }
                ],
            }
        )

    tool_calls = message.get("tool_calls")
    if isinstance(tool_calls, list):
        for tc in tool_calls:
            if not isinstance(tc, dict):
                continue
            call_id = str(tc.get("id") or _new_id("call"))
            fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
            fn_name = str(fn.get("name") or "")
            raw_args = fn.get("arguments", "{}")
            args_str = (
                raw_args
                if isinstance(raw_args, str)
                else json.dumps(raw_args, ensure_ascii=False)
            )
            if remember_reasoning is not None and isinstance(reasoning_content, str):
                remember_reasoning(call_id, reasoning_content)
            output_items.append(
                _build_tool_output_item(
                    item_id=_new_id("fc"),
                    call_id=call_id,
                    name=fn_name,
                    arguments=args_str,
                    custom_tool_names=custom_names,
                    tool_namespaces=tool_namespaces,
                    status="completed",
                )
            )

    status = "incomplete" if finish_reason == "length" else "completed"
    response_obj: dict[str, Any] = {
        "id": resp_id,
        "object": "response",
        "created_at": created_at,
        "status": status,
        "model": model,
        "output": output_items,
        "output_text": "".join(text_parts),
        "usage": _translate_usage(chat_resp.get("usage")),
    }
    if status == "incomplete":
        response_obj["incomplete_details"] = {"reason": "max_output_tokens"}
    return response_obj


def _format_sse(event_name: str, data: dict[str, Any]) -> bytes:
    return f"event: {event_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()


def _extract_error_message(raw_body: bytes, fallback: str) -> str:
    text = raw_body.decode("utf-8", errors="replace").strip()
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


class _BridgeHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_cls: type[BaseHTTPRequestHandler],
        bridge: ResponsesToChatBridge,
    ) -> None:
        self.address_family = socket.AF_INET6 if ":" in server_address[0] else socket.AF_INET
        self.bridge = bridge
        super().__init__(server_address, handler_cls)


class _ResponsesBridgeHandler(BaseHTTPRequestHandler):
    server: _BridgeHTTPServer  # type: ignore[assignment]
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Suppress default stderr logging and ensure any debug output is strictly redacted.
        try:
            rendered = format % args if args else format
        except Exception:
            rendered = format
        logger.debug("responses_bridge: %s", redact_secrets(rendered))

    def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()

    def _send_error_json(
        self,
        status_code: int,
        message: str,
        *,
        error_type: str = "invalid_request_error",
        code: str | None = None,
        extra_secrets: tuple[str, ...] = (),
    ) -> None:
        safe_message = redact_secrets(message, extra_secrets=extra_secrets)
        err: dict[str, Any] = {"message": safe_message, "type": error_type}
        if code is not None:
            err["code"] = code
        self._send_json(status_code, {"error": err})

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path in ("/health", "/v1/health"):
            self._send_json(200, {"status": "ok"})
            return
        if path in ("/v1/models", "/models"):
            model_id = self.server.bridge.override_model or self.server.bridge.default_model
            self._send_json(
                200,
                {
                    "object": "list",
                    "data": [
                        {
                            "id": model_id,
                            "object": "model",
                            "created": 0,
                            "owned_by": "agenv-bridge",
                        }
                    ],
                },
            )
            return
        self._send_error_json(404, f"Not found: {path}", error_type="not_found_error")

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path not in ("/v1/responses", "/responses"):
            self._send_error_json(404, f"Not found: {path}", error_type="not_found_error")
            return

        bridge = self.server.bridge
        incoming_auth = self.headers.get("Authorization", "")
        incoming_token = (
            incoming_auth[7:].strip()
            if incoming_auth.lower().startswith("bearer ")
            else incoming_auth.strip()
        )
        effective_api_key = bridge.api_key or incoming_token
        extra_secrets = tuple(s for s in (bridge.api_key, incoming_token) if s)

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_error_json(400, "Invalid Content-Length header", extra_secrets=extra_secrets)
            return
        if content_length < 0:
            self._send_error_json(400, "Invalid Content-Length header", extra_secrets=extra_secrets)
            return

        raw_body = self.rfile.read(content_length) if content_length > 0 else b""
        try:
            req_payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            self._send_error_json(
                400,
                f"Invalid JSON request body: {exc}",
                extra_secrets=extra_secrets,
            )
            return

        if not isinstance(req_payload, dict):
            self._send_error_json(
                400,
                "Request body must be a JSON object",
                extra_secrets=extra_secrets,
            )
            return

        stream = bool(req_payload.get("stream", False))
        tool_namespaces = extract_tool_namespaces(req_payload.get("tools"))
        chat_payload, custom_tool_names = translate_responses_request_to_chat(
            req_payload,
            default_model=bridge.default_model,
            model_map=bridge.model_map,
            override_model=bridge.override_model,
            reasoning_by_call_id=bridge.snapshot_reasoning_cache(),
            include_stream_usage=bridge.include_stream_usage,
        )
        requested_model = str(chat_payload.get("model") or bridge.default_model)

        upstream_headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if stream else "application/json",
        }
        if effective_api_key:
            upstream_headers["Authorization"] = f"Bearer {effective_api_key}"

        upstream_req = urllib.request.Request(
            bridge.upstream_chat_url,
            data=json.dumps(chat_payload, ensure_ascii=False).encode("utf-8"),
            headers=upstream_headers,
            method="POST",
        )

        try:
            upstream_resp = urllib.request.urlopen(upstream_req, timeout=bridge.timeout_sec)
        except urllib.error.HTTPError as exc:
            try:
                err_body = exc.read()
            except Exception:
                err_body = b""
            msg = _extract_error_message(err_body, f"Upstream returned HTTP {exc.code}")
            logger.warning(
                "Upstream HTTP %s: %s",
                exc.code,
                redact_secrets(msg, extra_secrets=extra_secrets),
            )
            self._send_error_json(
                exc.code,
                msg,
                error_type="upstream_error",
                code=str(exc.code),
                extra_secrets=extra_secrets,
            )
            return
        except TimeoutError as exc:
            self._send_error_json(
                504,
                f"Upstream request timed out: {exc}",
                error_type="upstream_timeout",
                extra_secrets=extra_secrets,
            )
            return
        except urllib.error.URLError as exc:
            status = 504 if isinstance(exc.reason, TimeoutError) else 502
            self._send_error_json(
                status,
                f"Upstream connection error: {exc.reason}",
                error_type="upstream_connection_error",
                extra_secrets=extra_secrets,
            )
            return
        except Exception as exc:
            self._send_error_json(
                502,
                f"Unexpected upstream error: {exc}",
                error_type="upstream_error",
                extra_secrets=extra_secrets,
            )
            return

        with upstream_resp:
            if not stream:
                self._handle_non_streaming(
                    upstream_resp,
                    requested_model=requested_model,
                    custom_tool_names=custom_tool_names,
                    tool_namespaces=tool_namespaces,
                    extra_secrets=extra_secrets,
                )
            else:
                self._handle_streaming(
                    upstream_resp,
                    requested_model=requested_model,
                    custom_tool_names=custom_tool_names,
                    tool_namespaces=tool_namespaces,
                )

    def _handle_non_streaming(
        self,
        upstream_resp: Any,
        *,
        requested_model: str,
        custom_tool_names: set[str],
        tool_namespaces: dict[str, str],
        extra_secrets: tuple[str, ...],
    ) -> None:
        raw = upstream_resp.read()
        try:
            chat_resp = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            self._send_error_json(
                502,
                f"Upstream returned invalid JSON: {exc}",
                error_type="upstream_error",
                extra_secrets=extra_secrets,
            )
            return

        resp_obj = translate_chat_response_to_responses(
            chat_resp,
            requested_model=requested_model,
            custom_tool_names=custom_tool_names,
            tool_namespaces=tool_namespaces,
            remember_reasoning=self.server.bridge.remember_reasoning,
        )
        self._send_json(200, resp_obj)

    def _handle_streaming(
        self,
        upstream_resp: Any,
        *,
        requested_model: str,
        custom_tool_names: set[str],
        tool_namespaces: dict[str, str],
    ) -> None:
        resp_id = _new_id("resp")
        created_at = int(time.time())
        resp_model = requested_model
        seq = 0

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()

        def emit(event_name: str, payload: dict[str, Any]) -> None:
            nonlocal seq
            payload["sequence_number"] = seq
            seq += 1
            self.wfile.write(_format_sse(event_name, payload))
            self.wfile.flush()

        base_response = {
            "id": resp_id,
            "object": "response",
            "created_at": created_at,
            "status": "in_progress",
            "model": resp_model,
            "output": [],
        }

        try:
            emit("response.created", {"type": "response.created", "response": dict(base_response)})
            emit(
                "response.in_progress",
                {"type": "response.in_progress", "response": dict(base_response)},
            )

            next_output_index = 0
            msg_item_id: str | None = None
            msg_output_index: int | None = None
            msg_closed = False
            text_parts: list[str] = []
            reasoning_parts: list[str] = []
            tool_calls_state: dict[int, dict[str, Any]] = {}
            final_output: list[dict[str, Any]] = []
            last_usage: dict[str, Any] | None = None
            finish_reason: str | None = None

            def close_text_message() -> None:
                nonlocal msg_closed
                if msg_item_id is None or msg_output_index is None or msg_closed:
                    return
                full_text = "".join(text_parts)
                emit(
                    "response.output_text.done",
                    {
                        "type": "response.output_text.done",
                        "item_id": msg_item_id,
                        "output_index": msg_output_index,
                        "content_index": 0,
                        "text": full_text,
                    },
                )
                part_done = {"type": "output_text", "text": full_text, "annotations": []}
                emit(
                    "response.content_part.done",
                    {
                        "type": "response.content_part.done",
                        "item_id": msg_item_id,
                        "output_index": msg_output_index,
                        "content_index": 0,
                        "part": part_done,
                    },
                )
                msg_done = {
                    "id": msg_item_id,
                    "type": "message",
                    "status": "completed",
                    "role": "assistant",
                    "content": [part_done],
                }
                emit(
                    "response.output_item.done",
                    {
                        "type": "response.output_item.done",
                        "output_index": msg_output_index,
                        "item": msg_done,
                    },
                )
                final_output.append(msg_done)
                msg_closed = True

            for raw_line in upstream_resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or line.startswith(":"):
                    continue
                if not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if not data_str:
                    continue
                if data_str == "[DONE]":
                    break

                try:
                    chunk = json.loads(data_str)
                except ValueError:
                    continue
                if not isinstance(chunk, dict):
                    continue

                if chunk.get("model"):
                    resp_model = str(chunk["model"])
                if isinstance(chunk.get("usage"), dict):
                    last_usage = chunk["usage"]

                choices = chunk.get("choices")
                if not isinstance(choices, list) or not choices:
                    continue
                choice = choices[0]
                if not isinstance(choice, dict):
                    continue
                if choice.get("finish_reason"):
                    finish_reason = str(choice["finish_reason"])

                delta = choice.get("delta")
                if not isinstance(delta, dict):
                    continue

                rc_delta = delta.get("reasoning_content")
                if isinstance(rc_delta, str) and rc_delta:
                    reasoning_parts.append(rc_delta)

                content_delta = delta.get("content")
                if isinstance(content_delta, str) and content_delta:
                    if msg_item_id is None:
                        msg_item_id = _new_id("msg")
                        msg_output_index = next_output_index
                        next_output_index += 1
                        emit(
                            "response.output_item.added",
                            {
                                "type": "response.output_item.added",
                                "output_index": msg_output_index,
                                "item": {
                                    "id": msg_item_id,
                                    "type": "message",
                                    "status": "in_progress",
                                    "role": "assistant",
                                    "content": [],
                                },
                            },
                        )
                        emit(
                            "response.content_part.added",
                            {
                                "type": "response.content_part.added",
                                "item_id": msg_item_id,
                                "output_index": msg_output_index,
                                "content_index": 0,
                                "part": {"type": "output_text", "text": "", "annotations": []},
                            },
                        )
                    text_parts.append(content_delta)
                    emit(
                        "response.output_text.delta",
                        {
                            "type": "response.output_text.delta",
                            "item_id": msg_item_id,
                            "output_index": msg_output_index,
                            "content_index": 0,
                            "delta": content_delta,
                        },
                    )

                tc_deltas = delta.get("tool_calls")
                if isinstance(tc_deltas, list) and tc_deltas:
                    if msg_item_id is not None and not msg_closed:
                        close_text_message()
                    for tc_delta in tc_deltas:
                        if not isinstance(tc_delta, dict):
                            continue
                        tc_idx = int(tc_delta.get("index", 0))
                        state = tool_calls_state.get(tc_idx)
                        fn_delta = (
                            tc_delta.get("function")
                            if isinstance(tc_delta.get("function"), dict)
                            else {}
                        )
                        if state is None:
                            state = {
                                "item_id": _new_id("fc"),
                                "call_id": str(tc_delta.get("id") or _new_id("call")),
                                "name": str(fn_delta.get("name") or ""),
                                "output_index": next_output_index,
                                "args_parts": [],
                                "added_emitted": False,
                            }
                            next_output_index += 1
                            tool_calls_state[tc_idx] = state
                        else:
                            if tc_delta.get("id"):
                                state["call_id"] = str(tc_delta["id"])
                            if fn_delta.get("name"):
                                state["name"] += str(fn_delta["name"])

                        if not state["added_emitted"] and state["name"]:
                            added_item = _build_tool_output_item(
                                item_id=state["item_id"],
                                call_id=state["call_id"],
                                name=state["name"],
                                arguments="",
                                custom_tool_names=custom_tool_names,
                                tool_namespaces=tool_namespaces,
                                status="in_progress",
                            )
                            emit(
                                "response.output_item.added",
                                {
                                    "type": "response.output_item.added",
                                    "output_index": state["output_index"],
                                    "item": added_item,
                                },
                            )
                            state["added_emitted"] = True

                        arg_chunk = fn_delta.get("arguments")
                        if isinstance(arg_chunk, str) and arg_chunk:
                            state["args_parts"].append(arg_chunk)
                            if state["added_emitted"] and state["name"] not in custom_tool_names:
                                emit(
                                    "response.function_call_arguments.delta",
                                    {
                                        "type": "response.function_call_arguments.delta",
                                        "item_id": state["item_id"],
                                        "output_index": state["output_index"],
                                        "delta": arg_chunk,
                                    },
                                )

            # Finalize open text message if any.
            if msg_item_id is not None and not msg_closed:
                close_text_message()

            # Finalize tracked tool calls in output_index order.
            full_reasoning = "".join(reasoning_parts)
            has_reasoning = bool(reasoning_parts)
            for state in sorted(tool_calls_state.values(), key=lambda s: s["output_index"]):
                if not state["added_emitted"]:
                    added_item = _build_tool_output_item(
                        item_id=state["item_id"],
                        call_id=state["call_id"],
                        name=state["name"],
                        arguments="",
                        custom_tool_names=custom_tool_names,
                        tool_namespaces=tool_namespaces,
                        status="in_progress",
                    )
                    emit(
                        "response.output_item.added",
                        {
                            "type": "response.output_item.added",
                            "output_index": state["output_index"],
                            "item": added_item,
                        },
                    )
                    state["added_emitted"] = True

                full_args = "".join(state["args_parts"]) or "{}"
                if has_reasoning:
                    self.server.bridge.remember_reasoning(state["call_id"], full_reasoning)

                if state["name"] not in custom_tool_names:
                    emit(
                        "response.function_call_arguments.done",
                        {
                            "type": "response.function_call_arguments.done",
                            "item_id": state["item_id"],
                            "output_index": state["output_index"],
                            "arguments": full_args,
                        },
                    )
                done_item = _build_tool_output_item(
                    item_id=state["item_id"],
                    call_id=state["call_id"],
                    name=state["name"],
                    arguments=full_args,
                    custom_tool_names=custom_tool_names,
                    tool_namespaces=tool_namespaces,
                    status="completed",
                )
                emit(
                    "response.output_item.done",
                    {
                        "type": "response.output_item.done",
                        "output_index": state["output_index"],
                        "item": done_item,
                    },
                )
                final_output.append(done_item)

            final_status = "incomplete" if finish_reason == "length" else "completed"
            completed_response: dict[str, Any] = {
                "id": resp_id,
                "object": "response",
                "created_at": created_at,
                "status": final_status,
                "model": resp_model,
                "output": final_output,
                "output_text": "".join(text_parts),
                "usage": _translate_usage(last_usage),
            }
            if final_status == "incomplete":
                completed_response["incomplete_details"] = {"reason": "max_output_tokens"}
            emit(
                "response.completed",
                {
                    "type": "response.completed",
                    "response": completed_response,
                },
            )
        except (BrokenPipeError, ConnectionResetError):
            logger.debug("Client disconnected during Responses SSE stream")


class ResponsesToChatBridge:
    """Loopback HTTP server translating OpenAI Responses API to Chat Completions API.

    Can be used as a context manager::

        with ResponsesToChatBridge("https://api.deepseek.com", api_key=key) as bridge:
            # Point Codex CLI base_url to bridge.base_url (e.g. http://127.0.0.1:54321/v1)
            ...
    """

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
    ) -> None:
        self.host = _validate_loopback_host(host)
        self.requested_port = int(port)
        self.upstream_base_url = upstream_base_url.strip().rstrip("/")
        self.upstream_chat_url = _resolve_chat_completions_url(upstream_base_url)
        self.api_key = api_key.strip() if isinstance(api_key, str) and api_key.strip() else None
        self.default_model = default_model
        self.model_map = dict(model_map) if model_map else {}
        self.override_model = override_model.strip() if override_model else None
        self.timeout_sec = float(timeout_sec)
        self.include_stream_usage = bool(include_stream_usage)

        self._server: _BridgeHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._cache_lock = threading.Lock()
        self._reasoning_by_call_id: OrderedDict[str, str] = OrderedDict()

    @property
    def port(self) -> int:
        if self._server is None:
            raise RuntimeError("ResponsesToChatBridge is not running")
        return int(self._server.server_address[1])

    @property
    def base_url(self) -> str:
        """OpenAI-compatible ``/v1`` base URL suitable for Codex ``model_providers.*.base_url``."""
        host_part = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host_part}:{self.port}/v1"

    def remember_reasoning(self, call_id: str, reasoning_content: str) -> None:
        """Store upstream ``reasoning_content`` keyed by ``call_id`` for multi-turn tool calls."""
        if not call_id:
            return
        with self._cache_lock:
            self._reasoning_by_call_id[call_id] = reasoning_content
            self._reasoning_by_call_id.move_to_end(call_id)
            while len(self._reasoning_by_call_id) > _MAX_REASONING_CACHE_SIZE:
                self._reasoning_by_call_id.popitem(last=False)

    def snapshot_reasoning_cache(self) -> dict[str, str]:
        with self._cache_lock:
            return dict(self._reasoning_by_call_id)

    def start(self) -> ResponsesToChatBridge:
        """Start the loopback bridge server in a background daemon thread."""
        if self._server is not None:
            return self
        server = _BridgeHTTPServer((self.host, self.requested_port), _ResponsesBridgeHandler, self)
        thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.1},
            name="agenv-responses-bridge",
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

    def __enter__(self) -> ResponsesToChatBridge:
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()


def render_codex_bridge_config_toml(
    base_url: str,
    *,
    model: str = "deepseek-flash",
    env_key: str = "DEEPSEEK_API_KEY",
    provider_id: str = "agenv-bridge",
    provider_name: str = "agenv Responses Bridge",
) -> str:
    """Render a minimal ``$CODEX_HOME/config.toml`` targeting a local Responses bridge."""
    return (
        f"model = {json.dumps(model)}\n"
        f"model_provider = {json.dumps(provider_id)}\n"
        "\n"
        f"[model_providers.{provider_id}]\n"
        f"name = {json.dumps(provider_name)}\n"
        f"base_url = {json.dumps(base_url)}\n"
        f"env_key = {json.dumps(env_key)}\n"
        'wire_api = "responses"\n'
    )


def run_responses_bridge(
    upstream_base_url: str,
    api_key: str | None = None,
    host: str = "127.0.0.1",
    port: int = 0,
    default_model: str = "deepseek-chat",
    *,
    model_map: dict[str, str] | None = None,
    override_model: str | None = None,
    timeout_sec: float = 120.0,
    on_ready: Callable[[str], None] | None = None,
) -> None:
    """Run the Responses-to-Chat bridge until interrupted (blocking CLI entrypoint helper)."""
    bridge = ResponsesToChatBridge(
        upstream_base_url=upstream_base_url,
        api_key=api_key,
        host=host,
        port=port,
        default_model=default_model,
        model_map=model_map,
        override_model=override_model,
        timeout_sec=timeout_sec,
    )
    bridge.start()
    try:
        if on_ready is not None:
            on_ready(bridge.base_url)
        else:
            print(
                f"agenv responses bridge listening on {bridge.base_url} "
                f"-> {redact_secrets(bridge.upstream_chat_url)}",
                flush=True,
            )
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        bridge.stop()
