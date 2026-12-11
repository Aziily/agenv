"""Local HTTP bridge translating Gemini REST API to OpenAI Chat Completions API.

Enables Google Antigravity CLI (``agy`` / ``agy-local``) and other Gemini REST
clients (``POST /v1beta/models/<model>:generateContent``,
``POST /v1beta/models/<model>:streamGenerateContent?alt=sse``, ``GET /v1beta/models``)
to operate against any OpenAI Chat Completions provider (such as DeepSeek API at
``https://api.deepseek.com/v1``) using Python stdlib only — zero Google OAuth required.

Supports both Antigravity CLI transport modes captured empirically:
- Gemini API key mode: ``--settings '{"modelProvider":"gemini"}'`` with
  ``GOOGLE_GEMINI_BASE_URL=http://127.0.0.1:<port>`` and ``GEMINI_API_KEY=<dummy>``
  (uses ``X-Goog-Api-Key``, ``parametersJsonSchema``, explicit ``functionCall.id``).
- LLM Gateway mode: ``AGY_LLM_GATEWAY_URL=http://127.0.0.1:<port>`` and
  ``AGY_LLM_GATEWAY_API_KEY=<dummy>``
  (queries ``GET /v1beta/models``, uses ``Authorization: Bearer``, UPPERCASE
  Gemini ``parameters`` schemas, and ID-less ``functionCall`` / ``functionResponse``).

Security invariants:
- Binds strictly to loopback addresses (default ``127.0.0.1:0``).
- Never logs, echoes, or persists ``Authorization``, ``X-Goog-Api-Key``, query ``key``,
  API keys, or secrets (all log and error text passes through
  :func:`agenv.redaction.redact_secrets`).
"""

from __future__ import annotations

import json
import logging
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from agenv.redaction import SecretRedactingFilter, redact_secrets

logger = logging.getLogger(__name__)
if not any(isinstance(f, SecretRedactingFilter) for f in logger.filters):
    logger.addFilter(SecretRedactingFilter())

_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
_MAX_REASONING_CACHE_SIZE = 512

_GEMINI_TYPE_MAP: dict[str, str] = {
    "OBJECT": "object",
    "STRING": "string",
    "INTEGER": "integer",
    "NUMBER": "number",
    "BOOLEAN": "boolean",
    "ARRAY": "array",
    "NULL": "null",
}

_STRIPPED_SCHEMA_KEYS: frozenset[str] = frozenset({"$schema", "propertyOrdering", "nullable"})

_GENERATE_PATH_RE = re.compile(
    r"^(?:/(?:v1beta|v1))?"
    r"(?:/projects/[^/]+/locations/[^/]+/publishers/[^/]+)?"
    r"/models/([^/:]+):(generateContent|streamGenerateContent)$"
)

_MODEL_DETAIL_PATH_RE = re.compile(r"^/(?:v1beta|v1)/models/([^/:]+)$")

_DEFAULT_ADVERTISED_GEMINI_MODELS: tuple[tuple[str, str], ...] = (
    ("gemini-3.1-pro-preview", "Gemini 3.1 Pro"),
    ("gemini-2.5-pro", "Gemini 2.5 Pro"),
    ("gemini-2.5-flash", "Gemini 2.5 Flash"),
    ("gemini-2.5-flash-lite", "Gemini 2.5 Flash Lite"),
)


@dataclass(frozen=True)
class GeminiBridgeConfig:
    """Configuration for :class:`GeminiToChatBridge`."""

    upstream_base_url: str = "https://api.deepseek.com/v1"
    api_key: str | None = None
    host: str = "127.0.0.1"
    port: int = 0
    default_model: str = "deepseek-flash"
    model_map: dict[str, str] | None = None
    override_model: str | None = None
    timeout_sec: float = 120.0
    include_stream_usage: bool = True


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def _validate_loopback_host(host: str) -> str:
    cleaned = host.strip()
    if cleaned not in _LOOPBACK_HOSTS:
        raise ValueError(
            f"GeminiToChatBridge only binds to loopback hosts "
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


def parse_gemini_endpoint_path(path_with_query: str) -> tuple[str, str, bool] | None:
    """Parse a Gemini REST generate endpoint path.

    Returns ``(model_name, action, want_sse)`` where ``action`` is
    ``"generateContent"`` or ``"streamGenerateContent"``, or ``None`` if unmatched.
    """
    parsed = urllib.parse.urlsplit(path_with_query)
    match = _GENERATE_PATH_RE.match(parsed.path)
    if not match:
        return None
    model_name = urllib.parse.unquote(match.group(1)).strip()
    action = match.group(2)
    qs = urllib.parse.parse_qs(parsed.query)
    alt_vals = [v.lower() for v in qs.get("alt", [])]
    want_sse = action == "streamGenerateContent" and ("sse" in alt_vals)
    return model_name, action, want_sse


def normalize_gemini_schema(schema: Any) -> dict[str, Any]:
    """Recursively normalize a Gemini Schema or JSON Schema into OpenAI-compatible JSON Schema.

    - Lowercases Gemini UPPERCASE type names (``OBJECT``, ``STRING``, ``ARRAY``,
      ``INTEGER``, ``NUMBER``, ``BOOLEAN``, ``NULL``).
    - Translates OpenAPI ``nullable: true`` into JSON Schema nullable union types
      (e.g. ``["string", "null"]``) and strips Gemini-only keywords such as
      ``$schema``, ``propertyOrdering``, and ``nullable``.
    - Ensures ``object`` schemas include ``properties`` and ``array`` schemas
      include ``items``.
    """

    def _convert(node: Any) -> Any:
        if isinstance(node, list):
            return [_convert(item) for item in node]
        if not isinstance(node, dict):
            return node

        out: dict[str, Any] = {}
        is_nullable = bool(node.get("nullable")) is True

        for key, value in node.items():
            if key in _STRIPPED_SCHEMA_KEYS:
                continue
            if key == "type":
                if isinstance(value, str):
                    lowered = _GEMINI_TYPE_MAP.get(value.upper(), value.lower())
                    out["type"] = lowered
                elif isinstance(value, list):
                    out["type"] = [
                        _GEMINI_TYPE_MAP.get(v.upper(), v.lower()) if isinstance(v, str) else v
                        for v in value
                    ]
                else:
                    out["type"] = value
            elif key == "properties" and isinstance(value, dict):
                out["properties"] = {
                    str(prop_name): _convert(prop_schema)
                    for prop_name, prop_schema in value.items()
                }
            elif key in ("items", "additionalProperties"):
                out[key] = _convert(value) if isinstance(value, (dict, list)) else value
            elif key in ("anyOf", "oneOf", "allOf") and isinstance(value, list):
                out[key] = [_convert(sub) for sub in value]
            elif key == "$defs" or key == "definitions":
                if isinstance(value, dict):
                    out[key] = {str(k): _convert(v) for k, v in value.items()}
                else:
                    out[key] = value
            elif key in ("minItems", "maxItems", "minLength", "maxLength", "minProperties"):
                if isinstance(value, str) and value.isdigit():
                    out[key] = int(value)
                else:
                    out[key] = value
            else:
                out[key] = _convert(value) if isinstance(value, (dict, list)) else value

        if is_nullable and "type" in out:
            cur_type = out["type"]
            if isinstance(cur_type, str) and cur_type != "null":
                out["type"] = [cur_type, "null"]
            elif isinstance(cur_type, list) and "null" not in cur_type:
                out["type"] = [*cur_type, "null"]

        node_type = out.get("type")
        is_object = node_type == "object" or (
            isinstance(node_type, list) and "object" in node_type
        )
        is_array = node_type == "array" or (
            isinstance(node_type, list) and "array" in node_type
        )
        if is_object and "properties" not in out:
            out["properties"] = {}
        if is_array and "items" not in out:
            out["items"] = {}

        return out

    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}}
    normalized = _convert(schema)
    if not isinstance(normalized, dict):
        return {"type": "object", "properties": {}}
    if "type" not in normalized and "anyOf" not in normalized and "oneOf" not in normalized:
        normalized["type"] = "object"
    if normalized.get("type") == "object" and "properties" not in normalized:
        normalized["properties"] = {}
    return normalized


def translate_gemini_tools_to_openai(raw_tools: Any) -> list[dict[str, Any]]:
    """Convert Gemini ``tools[].functionDeclarations`` into OpenAI ``tools[].function``."""
    if not isinstance(raw_tools, list):
        return []

    chat_tools: list[dict[str, Any]] = []
    seen_names: set[str] = set()

    for container in raw_tools:
        if not isinstance(container, dict):
            continue
        decls = container.get("functionDeclarations") or container.get("function_declarations")
        if not isinstance(decls, list):
            continue
        for decl in decls:
            if not isinstance(decl, dict):
                continue
            name = str(decl.get("name") or "").strip()
            if not name or name in seen_names:
                continue
            seen_names.add(name)

            raw_params = (
                decl.get("parametersJsonSchema")
                or decl.get("parameters_json_schema")
                or decl.get("parameters")
            )
            params = normalize_gemini_schema(raw_params)
            fn_def: dict[str, Any] = {
                "name": name,
                "parameters": params,
            }
            desc = decl.get("description")
            if isinstance(desc, str) and desc:
                fn_def["description"] = desc
            chat_tools.append({"type": "function", "function": fn_def})

    return chat_tools


def _translate_tool_config(tool_config: Any) -> Any:
    if not isinstance(tool_config, dict):
        return None
    fc_cfg = tool_config.get("functionCallingConfig") or tool_config.get(
        "function_calling_config"
    )
    if not isinstance(fc_cfg, dict):
        return None
    mode = str(fc_cfg.get("mode") or "").strip().upper()
    allowed = fc_cfg.get("allowedFunctionNames") or fc_cfg.get("allowed_function_names")
    if mode == "NONE":
        return "none"
    if mode == "AUTO":
        return "auto"
    if mode == "ANY":
        if isinstance(allowed, list) and len(allowed) == 1 and isinstance(allowed[0], str):
            return {"type": "function", "function": {"name": allowed[0]}}
        return "required"
    return None


def _extract_system_instruction_text(system_instruction: Any) -> str:
    if system_instruction is None:
        return ""
    if isinstance(system_instruction, str):
        return system_instruction
    if isinstance(system_instruction, dict):
        parts = system_instruction.get("parts")
        if isinstance(parts, list):
            chunks = [
                str(p["text"])
                for p in parts
                if isinstance(p, dict) and isinstance(p.get("text"), str) and p["text"]
            ]
            return "\n".join(chunks)
        if isinstance(system_instruction.get("text"), str):
            return system_instruction["text"]
    return ""


def _canonical_args_json(args: Any) -> str:
    if isinstance(args, str):
        try:
            parsed = json.loads(args)
            if isinstance(parsed, dict):
                return json.dumps(parsed, ensure_ascii=False, sort_keys=True)
        except ValueError:
            return args
        return args
    if isinstance(args, dict):
        return json.dumps(args, ensure_ascii=False, sort_keys=True)
    return "{}"


def _tool_signature_key(fn_name: str, args_json: str) -> str:
    return f"sig::{fn_name}::{args_json}"


def _parse_tool_args_object(raw_args: Any) -> dict[str, Any]:
    if isinstance(raw_args, dict):
        return raw_args
    if not isinstance(raw_args, str):
        return {}
    stripped = raw_args.strip()
    if not stripped:
        return {}
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed
        return {"value": parsed}
    except ValueError:
        return {"_raw": raw_args}


def _serialize_function_response(response_val: Any) -> str:
    if response_val is None:
        return "{}"
    if isinstance(response_val, str):
        return response_val
    return json.dumps(response_val, ensure_ascii=False)


def translate_gemini_request_to_chat(
    payload: dict[str, Any],
    *,
    requested_model: str = "",
    stream: bool = False,
    default_model: str = "deepseek-flash",
    model_map: dict[str, str] | None = None,
    override_model: str | None = None,
    reasoning_cache: dict[str, str] | None = None,
    include_stream_usage: bool = True,
) -> dict[str, Any]:
    """Translate a Gemini ``generateContent`` / ``streamGenerateContent`` request to OpenAI Chat."""
    req_model = requested_model.strip() or str(payload.get("model") or "").strip()
    if req_model.startswith("models/"):
        req_model = req_model[len("models/") :]

    if override_model:
        target_model = override_model
    elif model_map and req_model in model_map:
        target_model = model_map[req_model]
    else:
        target_model = req_model or default_model

    messages: list[dict[str, Any]] = []
    sys_text = _extract_system_instruction_text(
        payload.get("systemInstruction") or payload.get("system_instruction")
    )
    if sys_text.strip():
        messages.append({"role": "system", "content": sys_text})

    rc_lookup = reasoning_cache or {}
    pending_calls: list[tuple[str, str]] = []
    synth_call_seq = 0

    raw_contents = payload.get("contents")
    if isinstance(raw_contents, dict):
        raw_contents = [raw_contents]
    if isinstance(raw_contents, list):
        for entry in raw_contents:
            if isinstance(entry, str):
                messages.append({"role": "user", "content": entry})
                continue
            if not isinstance(entry, dict):
                continue

            role = str(entry.get("role") or "user").strip().lower()
            parts = entry.get("parts")
            if not isinstance(parts, list):
                parts = []

            thought_texts: list[str] = []
            normal_texts: list[str] = []
            image_blocks: list[dict[str, Any]] = []
            fn_calls: list[dict[str, Any]] = []
            fn_responses: list[dict[str, Any]] = []

            for part in parts:
                if isinstance(part, str):
                    if part:
                        normal_texts.append(part)
                    continue
                if not isinstance(part, dict):
                    continue

                if "functionCall" in part or "function_call" in part:
                    fc = part.get("functionCall") or part.get("function_call")
                    if isinstance(fc, dict):
                        fn_calls.append(fc)
                    continue

                if "functionResponse" in part or "function_response" in part:
                    fr = part.get("functionResponse") or part.get("function_response")
                    if isinstance(fr, dict):
                        fn_responses.append(fr)
                    continue

                inline_data = part.get("inlineData") or part.get("inline_data")
                if isinstance(inline_data, dict):
                    mime = str(inline_data.get("mimeType") or inline_data.get("mime_type") or "")
                    b64 = str(inline_data.get("data") or "")
                    if mime.startswith("image/") and b64:
                        image_blocks.append(
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:{mime};base64,{b64}"},
                            }
                        )
                    elif mime:
                        normal_texts.append(f"[inlineData mimeType={mime}]")
                    continue

                text_val = part.get("text")
                if isinstance(text_val, str):
                    if part.get("thought") is True:
                        if text_val:
                            thought_texts.append(text_val)
                    else:
                        normal_texts.append(text_val)

            # Handle functionResponse parts regardless of enclosing content.role
            # (google-genai-sdk in agy sends functionResponse under role="model",
            # while gateway mode sends it under role="user").
            if fn_responses:
                for fr in fn_responses:
                    fr_name = str(fr.get("name") or "")
                    explicit_id = str(fr.get("id") or "").strip()
                    matched_id = ""
                    if explicit_id:
                        matched_id = explicit_id
                        for idx, (cid, _) in enumerate(pending_calls):
                            if cid == explicit_id:
                                pending_calls.pop(idx)
                                break
                    else:
                        for idx, (cid, cname) in enumerate(pending_calls):
                            if cname == fr_name:
                                matched_id = cid
                                pending_calls.pop(idx)
                                break
                        if not matched_id and pending_calls:
                            matched_id = pending_calls.pop(0)[0]
                        if not matched_id:
                            synth_call_seq += 1
                            matched_id = f"call_gemini_{synth_call_seq}"

                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": matched_id,
                            "content": _serialize_function_response(fr.get("response")),
                        }
                    )

                # If trailing user text accompanied the functionResponse, preserve it cleanly.
                joined_trailing = "\n".join(t for t in normal_texts if t)
                if joined_trailing:
                    messages.append({"role": "user", "content": joined_trailing})
                continue

            if role in ("model", "assistant") or fn_calls:
                tool_calls_out: list[dict[str, Any]] = []
                cached_rc: str | None = None

                for fc in fn_calls:
                    fc_name = str(fc.get("name") or "")
                    args_str = _canonical_args_json(fc.get("args"))
                    explicit_id = str(fc.get("id") or "").strip()
                    if explicit_id:
                        call_id = explicit_id
                    else:
                        synth_call_seq += 1
                        call_id = f"call_gemini_{synth_call_seq}"

                    pending_calls.append((call_id, fc_name))
                    tool_calls_out.append(
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {"name": fc_name, "arguments": args_str},
                        }
                    )
                    if cached_rc is None:
                        if call_id in rc_lookup:
                            cached_rc = rc_lookup[call_id]
                        else:
                            sig_key = _tool_signature_key(fc_name, args_str)
                            if sig_key in rc_lookup:
                                cached_rc = rc_lookup[sig_key]

                text_joined = "\n".join(t for t in normal_texts if t)
                asst_msg: dict[str, Any] = {
                    "role": "assistant",
                    "content": text_joined if text_joined else (None if tool_calls_out else ""),
                }
                if tool_calls_out:
                    asst_msg["tool_calls"] = tool_calls_out

                explicit_reasoning = "\n".join(thought_texts) if thought_texts else None
                resolved_rc = explicit_reasoning if explicit_reasoning is not None else cached_rc
                if resolved_rc is not None:
                    asst_msg["reasoning_content"] = resolved_rc
                elif tool_calls_out:
                    # DeepSeek thinking models require reasoning_content on assistant
                    # tool-call turns; default to empty string if absent/unseen.
                    asst_msg["reasoning_content"] = ""

                messages.append(asst_msg)
                continue

            mapped_role = "system" if role == "system" else "user"
            if image_blocks and mapped_role == "user":
                content_blocks: list[dict[str, Any]] = []
                text_joined = "\n".join(t for t in normal_texts if t)
                if text_joined:
                    content_blocks.append({"type": "text", "text": text_joined})
                content_blocks.extend(image_blocks)
                messages.append({"role": "user", "content": content_blocks})
            else:
                messages.append({"role": mapped_role, "content": "\n".join(normal_texts)})

    if not messages:
        messages.append({"role": "user", "content": ""})

    chat_payload: dict[str, Any] = {
        "model": target_model,
        "messages": messages,
        "stream": bool(stream),
    }
    if stream and include_stream_usage:
        chat_payload["stream_options"] = {"include_usage": True}

    chat_tools = translate_gemini_tools_to_openai(payload.get("tools"))
    if chat_tools:
        chat_payload["tools"] = chat_tools
        tool_choice = _translate_tool_config(
            payload.get("toolConfig") or payload.get("tool_config")
        )
        if tool_choice is not None:
            chat_payload["tool_choice"] = tool_choice

    gen_cfg = payload.get("generationConfig") or payload.get("generation_config")
    if isinstance(gen_cfg, dict):
        max_out = gen_cfg.get("maxOutputTokens") or gen_cfg.get("max_output_tokens")
        if isinstance(max_out, int) and max_out > 0:
            chat_payload["max_tokens"] = max_out
        if gen_cfg.get("temperature") is not None:
            chat_payload["temperature"] = gen_cfg["temperature"]
        top_p = gen_cfg.get("topP") if "topP" in gen_cfg else gen_cfg.get("top_p")
        if top_p is not None:
            chat_payload["top_p"] = top_p
        stop_seqs = gen_cfg.get("stopSequences") or gen_cfg.get("stop_sequences")
        if isinstance(stop_seqs, list) and stop_seqs:
            chat_payload["stop"] = stop_seqs
        resp_mime = gen_cfg.get("responseMimeType") or gen_cfg.get("response_mime_type")
        if resp_mime == "application/json":
            chat_payload["response_format"] = {"type": "json_object"}

    return chat_payload


def _map_finish_reason_to_gemini(finish_reason: Any) -> str:
    if not isinstance(finish_reason, str):
        return "STOP"
    low = finish_reason.strip().lower()
    if low == "length":
        return "MAX_TOKENS"
    if low == "content_filter":
        return "SAFETY"
    return "STOP"


def _translate_usage_to_gemini(usage: Any) -> dict[str, Any]:
    if not isinstance(usage, dict):
        return {
            "promptTokenCount": 0,
            "candidatesTokenCount": 0,
            "totalTokenCount": 0,
        }
    prompt_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    completion_tokens = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))
    out: dict[str, Any] = {
        "promptTokenCount": prompt_tokens,
        "candidatesTokenCount": completion_tokens,
        "totalTokenCount": total_tokens,
    }
    prompt_details = usage.get("prompt_tokens_details") or {}
    cached_tokens = int(
        prompt_details.get("cached_tokens") or usage.get("prompt_cache_hit_tokens") or 0
    )
    if cached_tokens > 0:
        out["cachedContentTokenCount"] = cached_tokens
    completion_details = usage.get("completion_tokens_details") or {}
    reasoning_tokens = int(completion_details.get("reasoning_tokens") or 0)
    if reasoning_tokens > 0:
        out["thoughtsTokenCount"] = reasoning_tokens
    return out


def translate_chat_response_to_gemini(
    chat_resp: dict[str, Any],
    *,
    requested_model: str = "",
    remember_reasoning: Callable[[str, str], None] | None = None,
) -> dict[str, Any]:
    """Translate a non-streaming OpenAI Chat Completions JSON response into Gemini format."""
    model = str(chat_resp.get("model") or requested_model or "")
    choices = chat_resp.get("choices") or []
    choice = choices[0] if choices and isinstance(choices[0], dict) else {}
    message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
    finish_reason = _map_finish_reason_to_gemini(choice.get("finish_reason"))

    parts: list[dict[str, Any]] = []
    reasoning_content = message.get("reasoning_content")
    if isinstance(reasoning_content, str) and reasoning_content:
        parts.append({"thought": True, "text": reasoning_content})

    content = message.get("content")
    if isinstance(content, str) and content:
        parts.append({"text": content})

    tool_calls = message.get("tool_calls")
    if isinstance(tool_calls, list):
        for tc in tool_calls:
            if not isinstance(tc, dict):
                continue
            call_id = str(tc.get("id") or _new_id("call"))
            fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
            fn_name = str(fn.get("name") or "")
            args_dict = _parse_tool_args_object(fn.get("arguments"))
            if remember_reasoning is not None and isinstance(reasoning_content, str):
                remember_reasoning(call_id, reasoning_content)
                remember_reasoning(
                    _tool_signature_key(fn_name, _canonical_args_json(args_dict)),
                    reasoning_content,
                )
            parts.append(
                {
                    "functionCall": {
                        "id": call_id,
                        "name": fn_name,
                        "args": args_dict,
                    }
                }
            )

    if not parts:
        parts.append({"text": ""})

    return {
        "candidates": [
            {
                "content": {
                    "role": "model",
                    "parts": parts,
                },
                "finishReason": finish_reason,
                "index": 0,
            }
        ],
        "usageMetadata": _translate_usage_to_gemini(chat_resp.get("usage")),
        "modelVersion": model,
    }


def _format_gemini_sse(payload: dict[str, Any]) -> bytes:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode()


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


def _gemini_error_status(http_status: int) -> str:
    return {
        400: "INVALID_ARGUMENT",
        401: "UNAUTHENTICATED",
        403: "PERMISSION_DENIED",
        404: "NOT_FOUND",
        429: "RESOURCE_EXHAUSTED",
        500: "INTERNAL",
        502: "UNAVAILABLE",
        503: "UNAVAILABLE",
        504: "DEADLINE_EXCEEDED",
    }.get(http_status, "UNKNOWN")


class _GeminiBridgeHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_cls: type[BaseHTTPRequestHandler],
        bridge: GeminiToChatBridge,
    ) -> None:
        self.address_family = socket.AF_INET6 if ":" in server_address[0] else socket.AF_INET
        self.bridge = bridge
        super().__init__(server_address, handler_cls)


class _GeminiBridgeHandler(BaseHTTPRequestHandler):
    server: _GeminiBridgeHTTPServer  # type: ignore[assignment]
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        try:
            rendered = format % args if args else format
        except Exception:
            rendered = format
        logger.debug("gemini_bridge: %s", redact_secrets(rendered))

    def _extract_incoming_secrets(self) -> tuple[str, tuple[str, ...]]:
        bridge = self.server.bridge
        candidates: list[str] = []

        auth_header = self.headers.get("Authorization", "").strip()
        if auth_header:
            if auth_header.lower().startswith("bearer "):
                candidates.append(auth_header[7:].strip())
            else:
                candidates.append(auth_header)

        goog_key = self.headers.get("X-Goog-Api-Key", "").strip()
        if goog_key:
            candidates.append(goog_key)

        parsed = urllib.parse.urlsplit(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        for qk in qs.get("key", []):
            if qk.strip():
                candidates.append(qk.strip())

        incoming_token = candidates[0] if candidates else ""
        effective_api_key = bridge.api_key or incoming_token
        extra_secrets = tuple(
            dict.fromkeys(s for s in (bridge.api_key, *candidates) if s)
        )
        return effective_api_key, extra_secrets

    def _send_json(self, status_code: int, payload: Any) -> None:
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
        extra_secrets: tuple[str, ...] = (),
    ) -> None:
        safe_message = redact_secrets(message, extra_secrets=extra_secrets)
        self._send_json(
            status_code,
            {
                "error": {
                    "code": status_code,
                    "message": safe_message,
                    "status": _gemini_error_status(status_code),
                }
            },
        )

    def _build_gemini_model_entry(self, model_id: str, display_name: str) -> dict[str, Any]:
        return {
            "name": f"models/{model_id}",
            "displayName": display_name,
            "description": f"agenv Gemini->Chat bridge model ({model_id})",
            "inputTokenLimit": 131072,
            "outputTokenLimit": 65536,
            "supportedGenerationMethods": ["generateContent", "streamGenerateContent"],
        }

    def do_GET(self) -> None:  # noqa: N802
        _, extra_secrets = self._extract_incoming_secrets()
        path = urllib.parse.urlsplit(self.path).path

        if path in ("/health", "/v1/health", "/v1beta/health"):
            self._send_json(200, {"status": "ok"})
            return

        bridge = self.server.bridge
        configured_model = bridge.override_model or bridge.default_model

        if path in ("/v1beta/models", "/v1beta/models/"):
            entries: list[dict[str, Any]] = []
            seen: set[str] = set()
            for mid, display in _DEFAULT_ADVERTISED_GEMINI_MODELS:
                entries.append(self._build_gemini_model_entry(mid, display))
                seen.add(mid)
            if configured_model and configured_model not in seen:
                entries.append(self._build_gemini_model_entry(configured_model, configured_model))
            self._send_json(200, {"models": entries})
            return

        if path in ("/v1/models", "/v1/models/", "/models"):
            entries_v1: list[dict[str, Any]] = []
            seen_v1: set[str] = set()
            for mid, _ in _DEFAULT_ADVERTISED_GEMINI_MODELS:
                entries_v1.append(
                    {"id": mid, "object": "model", "created": 0, "owned_by": "agenv-gemini-bridge"}
                )
                seen_v1.add(mid)
            if configured_model and configured_model not in seen_v1:
                entries_v1.append(
                    {
                        "id": configured_model,
                        "object": "model",
                        "created": 0,
                        "owned_by": "agenv-gemini-bridge",
                    }
                )
            self._send_json(200, {"object": "list", "data": entries_v1})
            return

        detail_match = _MODEL_DETAIL_PATH_RE.match(path)
        if detail_match:
            mid = urllib.parse.unquote(detail_match.group(1))
            self._send_json(200, self._build_gemini_model_entry(mid, mid))
            return

        self._send_error_json(404, f"Not found: {path}", extra_secrets=extra_secrets)

    def do_POST(self) -> None:  # noqa: N802
        effective_api_key, extra_secrets = self._extract_incoming_secrets()
        endpoint = parse_gemini_endpoint_path(self.path)
        if endpoint is None:
            path = urllib.parse.urlsplit(self.path).path
            self._send_error_json(404, f"Not found: {path}", extra_secrets=extra_secrets)
            return

        req_model_name, action, want_sse = endpoint
        is_stream_endpoint = action == "streamGenerateContent"
        accept_hdr = self.headers.get("Accept", "").lower()
        use_sse = want_sse or ("text/event-stream" in accept_hdr)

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

        bridge = self.server.bridge
        chat_payload = translate_gemini_request_to_chat(
            req_payload,
            requested_model=req_model_name,
            stream=is_stream_endpoint,
            default_model=bridge.default_model,
            model_map=bridge.model_map,
            override_model=bridge.override_model,
            reasoning_cache=bridge.snapshot_reasoning_cache(),
            include_stream_usage=bridge.include_stream_usage,
        )
        upstream_model = str(chat_payload.get("model") or bridge.default_model)

        upstream_headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if is_stream_endpoint else "application/json",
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
            self._send_error_json(exc.code, msg, extra_secrets=extra_secrets)
            return
        except TimeoutError as exc:
            self._send_error_json(
                504,
                f"Upstream request timed out: {exc}",
                extra_secrets=extra_secrets,
            )
            return
        except urllib.error.URLError as exc:
            status = 504 if isinstance(exc.reason, TimeoutError) else 502
            self._send_error_json(
                status,
                f"Upstream connection error: {exc.reason}",
                extra_secrets=extra_secrets,
            )
            return
        except Exception as exc:
            self._send_error_json(
                502,
                f"Unexpected upstream error: {exc}",
                extra_secrets=extra_secrets,
            )
            return

        with upstream_resp:
            if not is_stream_endpoint:
                self._handle_non_streaming(
                    upstream_resp,
                    requested_model=req_model_name or upstream_model,
                    extra_secrets=extra_secrets,
                )
            else:
                self._handle_streaming(
                    upstream_resp,
                    requested_model=req_model_name or upstream_model,
                    use_sse=use_sse,
                )

    def _handle_non_streaming(
        self,
        upstream_resp: Any,
        *,
        requested_model: str,
        extra_secrets: tuple[str, ...],
    ) -> None:
        raw = upstream_resp.read()
        try:
            chat_resp = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            self._send_error_json(
                502,
                f"Upstream returned invalid JSON: {exc}",
                extra_secrets=extra_secrets,
            )
            return

        gemini_resp = translate_chat_response_to_gemini(
            chat_resp,
            requested_model=requested_model,
            remember_reasoning=self.server.bridge.remember_reasoning,
        )
        self._send_json(200, gemini_resp)

    def _handle_streaming(
        self,
        upstream_resp: Any,
        *,
        requested_model: str,
        use_sse: bool,
    ) -> None:
        resp_model = requested_model
        reasoning_parts: list[str] = []
        tool_calls_state: dict[int, dict[str, Any]] = {}
        last_usage: dict[str, Any] | None = None
        finish_reason: str | None = None
        emitted_any_part = False
        collected_chunks: list[dict[str, Any]] = []

        if use_sse:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()

        def emit_chunk(chunk_obj: dict[str, Any]) -> None:
            if use_sse:
                self.wfile.write(_format_gemini_sse(chunk_obj))
                self.wfile.flush()
            else:
                collected_chunks.append(chunk_obj)

        try:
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

                delta_parts: list[dict[str, Any]] = []

                rc_delta = delta.get("reasoning_content")
                if isinstance(rc_delta, str) and rc_delta:
                    reasoning_parts.append(rc_delta)
                    delta_parts.append({"thought": True, "text": rc_delta})

                content_delta = delta.get("content")
                if isinstance(content_delta, str) and content_delta:
                    delta_parts.append({"text": content_delta})

                if delta_parts:
                    emitted_any_part = True
                    emit_chunk(
                        {
                            "candidates": [
                                {
                                    "content": {"role": "model", "parts": delta_parts},
                                    "index": 0,
                                }
                            ],
                            "modelVersion": resp_model,
                        }
                    )

                tc_deltas = delta.get("tool_calls")
                if isinstance(tc_deltas, list) and tc_deltas:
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
                                "call_id": str(tc_delta.get("id") or _new_id("call")),
                                "name": str(fn_delta.get("name") or ""),
                                "args_parts": [],
                            }
                            tool_calls_state[tc_idx] = state
                        else:
                            if tc_delta.get("id"):
                                state["call_id"] = str(tc_delta["id"])
                            if fn_delta.get("name"):
                                state["name"] += str(fn_delta["name"])

                        arg_chunk = fn_delta.get("arguments")
                        if isinstance(arg_chunk, str) and arg_chunk:
                            state["args_parts"].append(arg_chunk)

            final_parts: list[dict[str, Any]] = []
            full_reasoning = "".join(reasoning_parts)
            for tc_idx in sorted(tool_calls_state):
                state = tool_calls_state[tc_idx]
                raw_args = "".join(state["args_parts"]) or "{}"
                args_dict = _parse_tool_args_object(raw_args)
                fn_name = state["name"]
                call_id = state["call_id"]
                self.server.bridge.remember_reasoning(call_id, full_reasoning)
                self.server.bridge.remember_reasoning(
                    _tool_signature_key(fn_name, _canonical_args_json(args_dict)),
                    full_reasoning,
                )
                final_parts.append(
                    {
                        "functionCall": {
                            "id": call_id,
                            "name": fn_name,
                            "args": args_dict,
                        }
                    }
                )

            if not final_parts and not emitted_any_part:
                final_parts.append({"text": ""})

            final_candidate: dict[str, Any] = {
                "finishReason": _map_finish_reason_to_gemini(finish_reason),
                "index": 0,
            }
            if final_parts:
                final_candidate["content"] = {"role": "model", "parts": final_parts}

            final_chunk: dict[str, Any] = {
                "candidates": [final_candidate],
                "usageMetadata": _translate_usage_to_gemini(last_usage),
                "modelVersion": resp_model,
            }
            emit_chunk(final_chunk)

            if not use_sse:
                self._send_json(200, collected_chunks)
        except (BrokenPipeError, ConnectionResetError):
            logger.debug("Client disconnected during Gemini SSE stream")


class GeminiToChatBridge:
    """Loopback HTTP server translating Gemini REST API to OpenAI Chat Completions API.

    Can be used as a context manager::

        with GeminiToChatBridge(
            "https://api.deepseek.com/v1",
            api_key=key,
            override_model="deepseek-flash",
        ) as bridge:
            # Point agy-local GOOGLE_GEMINI_BASE_URL or AGY_LLM_GATEWAY_URL to bridge.base_url
            ...
    """

    def __init__(
        self,
        upstream_base_url: str = "https://api.deepseek.com/v1",
        api_key: str | None = None,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        default_model: str = "deepseek-flash",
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

        self._server: _GeminiBridgeHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._cache_lock = threading.Lock()
        self._reasoning_cache: OrderedDict[str, str] = OrderedDict()

    @classmethod
    def from_config(cls, config: GeminiBridgeConfig) -> GeminiToChatBridge:
        """Instantiate :class:`GeminiToChatBridge` from a :class:`GeminiBridgeConfig`."""
        return cls(
            upstream_base_url=config.upstream_base_url,
            api_key=config.api_key,
            host=config.host,
            port=config.port,
            default_model=config.default_model,
            model_map=config.model_map,
            override_model=config.override_model,
            timeout_sec=config.timeout_sec,
            include_stream_usage=config.include_stream_usage,
        )

    @property
    def port(self) -> int:
        if self._server is None:
            raise RuntimeError("GeminiToChatBridge is not running")
        return int(self._server.server_address[1])

    @property
    def base_url(self) -> str:
        """Root HTTP URL suitable for ``GOOGLE_GEMINI_BASE_URL`` or ``AGY_LLM_GATEWAY_URL``."""
        host_part = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host_part}:{self.port}"

    def remember_reasoning(self, key: str, reasoning_content: str) -> None:
        """Store upstream ``reasoning_content`` keyed by call ID or tool signature."""
        if not key:
            return
        with self._cache_lock:
            self._reasoning_cache[key] = reasoning_content
            self._reasoning_cache.move_to_end(key)
            while len(self._reasoning_cache) > _MAX_REASONING_CACHE_SIZE:
                self._reasoning_cache.popitem(last=False)

    def snapshot_reasoning_cache(self) -> dict[str, str]:
        with self._cache_lock:
            return dict(self._reasoning_cache)

    def start(self) -> GeminiToChatBridge:
        """Start the loopback bridge server in a background daemon thread."""
        if self._server is not None:
            return self
        server = _GeminiBridgeHTTPServer(
            (self.host, self.requested_port),
            _GeminiBridgeHandler,
            self,
        )
        thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.1},
            name="agenv-gemini-bridge",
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

    def __enter__(self) -> GeminiToChatBridge:
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()


def run_gemini_bridge(
    upstream_base_url: str = "https://api.deepseek.com/v1",
    api_key: str | None = None,
    host: str = "127.0.0.1",
    port: int = 0,
    default_model: str = "deepseek-flash",
    *,
    model_map: dict[str, str] | None = None,
    override_model: str | None = None,
    timeout_sec: float = 120.0,
    on_ready: Callable[[str], None] | None = None,
) -> None:
    """Run the Gemini-to-Chat bridge until interrupted (blocking CLI entrypoint helper)."""
    bridge = GeminiToChatBridge(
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
                f"agenv gemini bridge listening on {bridge.base_url} "
                f"-> {redact_secrets(bridge.upstream_chat_url)}",
                flush=True,
            )
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        bridge.stop()
