"""Unit tests for the stdlib-only Gemini-REST-to-Chat-Completions loopback bridge."""

from __future__ import annotations

import http.client
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from typer.testing import CliRunner

from agenv.bridges import (
    GeminiBridgeConfig,
    GeminiToChatBridge,
    normalize_gemini_schema,
    parse_gemini_endpoint_path,
    translate_chat_response_to_gemini,
    translate_gemini_request_to_chat,
    translate_gemini_tools_to_openai,
)
from agenv.cli import app


class _MockUpstreamServer:
    """Local mock OpenAI Chat Completions server for testing GeminiToChatBridge end-to-end."""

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
        port = self._server.server_address[1]
        return f"http://127.0.0.1:{port}/v1"

    def __enter__(self) -> _MockUpstreamServer:
        self._thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=3.0)


def _http_get_json(url: str, headers: dict[str, str] | None = None) -> tuple[int, Any]:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _http_post_raw(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    hdrs = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=hdrs,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read().decode("utf-8")


def _parse_sse_frames(raw_sse: str) -> list[dict[str, Any]]:
    frames: list[dict[str, Any]] = []
    for line in raw_sse.splitlines():
        stripped = line.strip()
        if stripped.startswith("data:"):
            data_str = stripped[5:].strip()
            if data_str and data_str != "[DONE]":
                frames.append(json.loads(data_str))
    return frames


def test_loopback_host_guard_rejects_non_loopback() -> None:
    for bad_host in ("0.0.0.0", "::", "192.168.1.10", "example.com", ""):
        with pytest.raises(ValueError, match="loopback"):
            GeminiToChatBridge("https://api.deepseek.com/v1", host=bad_host)

    for ok_host in ("127.0.0.1", "localhost", "::1"):
        bridge = GeminiToChatBridge("https://api.deepseek.com/v1", host=ok_host)
        assert bridge.host == ok_host


def test_from_config_preserves_settings() -> None:
    cfg = GeminiBridgeConfig(
        upstream_base_url="https://api.deepseek.com/v1",
        api_key="sk-test-secret",
        host="127.0.0.1",
        port=0,
        default_model="deepseek-chat",
        override_model="deepseek-flash",
        timeout_sec=45.0,
    )
    bridge = GeminiToChatBridge.from_config(cfg)
    assert bridge.upstream_chat_url == "https://api.deepseek.com/v1/chat/completions"
    assert bridge.override_model == "deepseek-flash"
    assert bridge.timeout_sec == 45.0


def test_parse_gemini_endpoint_path_variants() -> None:
    assert parse_gemini_endpoint_path(
        "/v1beta/models/gemini-3.1-pro-preview:generateContent"
    ) == ("gemini-3.1-pro-preview", "generateContent", False)

    assert parse_gemini_endpoint_path(
        "/v1beta/models/gemini-3.1-pro-preview:streamGenerateContent?alt=sse"
    ) == ("gemini-3.1-pro-preview", "streamGenerateContent", True)

    assert parse_gemini_endpoint_path(
        "/v1/models/gemini-2.5-flash:streamGenerateContent"
    ) == ("gemini-2.5-flash", "streamGenerateContent", False)

    assert parse_gemini_endpoint_path(
        "/v1beta/projects/p1/locations/us-central1/publishers/google/models/gemini-2.5-pro:generateContent"
    ) == ("gemini-2.5-pro", "generateContent", False)

    assert parse_gemini_endpoint_path("/v1beta/models") is None
    assert parse_gemini_endpoint_path("/v1/responses") is None


def test_normalize_gemini_schema_uppercase_and_nullable() -> None:
    raw_schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "OBJECT",
        "propertyOrdering": ["path", "tags", "meta"],
        "properties": {
            "path": {"type": "STRING", "description": "File path"},
            "limit": {"type": "INTEGER", "nullable": True},
            "ratio": {"type": "NUMBER"},
            "dry_run": {"type": "BOOLEAN"},
            "tags": {
                "type": "ARRAY",
                "minItems": "1",
                "items": {"type": "STRING"},
            },
            "meta": {"type": "OBJECT"},
            "untyped_arr": {"type": "ARRAY"},
        },
        "required": ["path"],
    }
    norm = normalize_gemini_schema(raw_schema)
    assert "$schema" not in norm
    assert "propertyOrdering" not in norm
    assert norm["type"] == "object"
    assert norm["properties"]["path"] == {"type": "string", "description": "File path"}
    assert norm["properties"]["limit"] == {"type": ["integer", "null"]}
    assert norm["properties"]["ratio"] == {"type": "number"}
    assert norm["properties"]["dry_run"] == {"type": "boolean"}
    assert norm["properties"]["tags"] == {
        "type": "array",
        "minItems": 1,
        "items": {"type": "string"},
    }
    assert norm["properties"]["meta"] == {"type": "object", "properties": {}}
    assert norm["properties"]["untyped_arr"] == {"type": "array", "items": {}}


def test_translate_gemini_tools_supports_parameters_and_parameters_json_schema() -> None:
    tools = [
        {
            "functionDeclarations": [
                {
                    "name": "read_file",
                    "description": "Read a file",
                    "parametersJsonSchema": {
                        "$schema": "https://json-schema.org/draft/2020-12/schema",
                        "type": "object",
                        "properties": {"Path": {"type": "string"}},
                        "required": ["Path"],
                        "additionalProperties": False,
                    },
                },
                {
                    "name": "run_command",
                    "description": "Run shell command",
                    "parameters": {
                        "type": "OBJECT",
                        "properties": {"CommandLine": {"type": "STRING"}},
                        "required": ["CommandLine"],
                    },
                },
                # Duplicate name should be skipped
                {"name": "read_file", "description": "Duplicate"},
            ]
        }
    ]
    translated = translate_gemini_tools_to_openai(tools)
    assert len(translated) == 2
    assert translated[0]["function"]["name"] == "read_file"
    assert "$schema" not in translated[0]["function"]["parameters"]
    assert translated[0]["function"]["parameters"]["additionalProperties"] is False
    assert translated[1]["function"]["name"] == "run_command"
    assert translated[1]["function"]["parameters"]["type"] == "object"
    assert translated[1]["function"]["parameters"]["properties"]["CommandLine"]["type"] == "string"


def test_translate_request_multiturn_without_ids_and_model_role_function_response() -> None:
    # Test both Mode 1 (functionResponse under role="model" with id) and Mode 2 (no id)
    gemini_req = {
        "systemInstruction": {"parts": [{"text": "You are helpful."}]},
        "contents": [
            {"role": "user", "parts": [{"text": "Check file A and B"}]},
            {
                "role": "model",
                "parts": [
                    {"functionCall": {"name": "read_file", "args": {"Path": "/a.py"}}},
                    {"functionCall": {"name": "read_file", "args": {"Path": "/b.py"}}},
                ],
            },
            {
                "role": "user",
                "parts": [
                    {"functionResponse": {"name": "read_file", "response": {"output": "A=1"}}},
                    {"functionResponse": {"name": "read_file", "response": {"output": "B=2"}}},
                ],
            },
            {
                "role": "model",
                "parts": [
                    {
                        "functionCall": {
                            "id": "call_explicit_99",
                            "name": "run_command",
                            "args": {"CommandLine": "pytest"},
                        }
                    }
                ],
            },
            # google-genai-sdk in agy sends functionResponse with role="model"
            {
                "role": "model",
                "parts": [
                    {
                        "functionResponse": {
                            "id": "call_explicit_99",
                            "name": "run_command",
                            "response": {"output": "1 passed"},
                        }
                    }
                ],
            },
        ],
        "generationConfig": {
            "maxOutputTokens": 4096,
            "temperature": 0.2,
            "topP": 0.9,
            "stopSequences": ["STOP"],
            "responseMimeType": "application/json",
        },
        "toolConfig": {
            "functionCallingConfig": {"mode": "ANY", "allowedFunctionNames": ["read_file"]}
        },
        "tools": [
            {
                "functionDeclarations": [
                    {"name": "read_file", "parameters": {"type": "OBJECT", "properties": {}}}
                ]
            }
        ],
    }

    cache = {
        "call_explicit_99": "Running pytest now.",
        'sig::read_file::{"Path": "/a.py"}': "Let me read both files.",
    }
    chat_req = translate_gemini_request_to_chat(
        gemini_req,
        requested_model="gemini-3.1-pro-preview",
        stream=True,
        override_model="deepseek-flash",
        reasoning_cache=cache,
    )

    assert chat_req["model"] == "deepseek-flash"
    assert chat_req["stream"] is True
    assert chat_req["stream_options"] == {"include_usage": True}
    assert chat_req["max_tokens"] == 4096
    assert chat_req["temperature"] == 0.2
    assert chat_req["top_p"] == 0.9
    assert chat_req["stop"] == ["STOP"]
    assert chat_req["response_format"] == {"type": "json_object"}
    assert chat_req["tool_choice"] == {"type": "function", "function": {"name": "read_file"}}

    msgs = chat_req["messages"]
    assert msgs[0] == {"role": "system", "content": "You are helpful."}
    assert msgs[1] == {"role": "user", "content": "Check file A and B"}

    # Turn 1 assistant tool calls get deterministic synthetic IDs + cached signature reasoning
    asst1 = msgs[2]
    assert asst1["role"] == "assistant"
    assert asst1["reasoning_content"] == "Let me read both files."
    assert len(asst1["tool_calls"]) == 2
    id1 = asst1["tool_calls"][0]["id"]
    id2 = asst1["tool_calls"][1]["id"]
    assert id1 != id2
    assert msgs[3] == {"role": "tool", "tool_call_id": id1, "content": '{"output": "A=1"}'}
    assert msgs[4] == {"role": "tool", "tool_call_id": id2, "content": '{"output": "B=2"}'}

    # Turn 2 assistant tool call preserves explicit ID + cached reasoning by call_id
    asst2 = msgs[5]
    assert asst2["role"] == "assistant"
    assert asst2["reasoning_content"] == "Running pytest now."
    assert asst2["tool_calls"][0]["id"] == "call_explicit_99"
    # Even though enclosing Gemini content had role="model", it becomes role="tool"
    assert msgs[6] == {
        "role": "tool",
        "tool_call_id": "call_explicit_99",
        "content": '{"output": "1 passed"}',
    }


def test_translate_chat_response_to_gemini_handles_thought_text_and_tools() -> None:
    remembered: dict[str, str] = {}
    chat_resp = {
        "model": "deepseek-flash",
        "choices": [
            {
                "index": 0,
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "reasoning_content": "Inspecting file first.",
                    "content": "Checking calculator.py.",
                    "tool_calls": [
                        {
                            "id": "call_77",
                            "type": "function",
                            "function": {
                                "name": "read_file",
                                "arguments": '{"Path": "/repo/pkg/calculator.py"}',
                            },
                        }
                    ],
                },
            }
        ],
        "usage": {
            "prompt_tokens": 120,
            "completion_tokens": 35,
            "total_tokens": 155,
            "prompt_cache_hit_tokens": 40,
            "completion_tokens_details": {"reasoning_tokens": 12},
        },
    }
    gemini_resp = translate_chat_response_to_gemini(
        chat_resp,
        requested_model="gemini-3.1-pro-preview",
        remember_reasoning=lambda k, v: remembered.__setitem__(k, v),
    )
    cand = gemini_resp["candidates"][0]
    assert cand["finishReason"] == "STOP"
    parts = cand["content"]["parts"]
    assert parts[0] == {"thought": True, "text": "Inspecting file first."}
    assert parts[1] == {"text": "Checking calculator.py."}
    assert parts[2] == {
        "functionCall": {
            "id": "call_77",
            "name": "read_file",
            "args": {"Path": "/repo/pkg/calculator.py"},
        }
    }
    assert gemini_resp["usageMetadata"] == {
        "promptTokenCount": 120,
        "candidatesTokenCount": 35,
        "totalTokenCount": 155,
        "cachedContentTokenCount": 40,
        "thoughtsTokenCount": 12,
    }
    assert remembered["call_77"] == "Inspecting file first."


def test_bridge_non_streaming_text_and_models_endpoints() -> None:
    def upstream_handler(
        handler: BaseHTTPRequestHandler, payload: dict[str, Any], idx: int
    ) -> None:
        resp = {
            "id": "chatcmpl-1",
            "model": payload["model"],
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "Hello from DeepSeek!"},
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }
        body = json.dumps(resp).encode("utf-8")
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    with (
        _MockUpstreamServer(upstream_handler) as upstream,
        GeminiToChatBridge(
            upstream.base_url,
            api_key="sk-real-upstream-secret",
            override_model="deepseek-flash",
        ) as bridge,
    ):
        status, health = _http_get_json(f"{bridge.base_url}/health")
        assert status == 200 and health == {"status": "ok"}

        status, v1beta_models = _http_get_json(f"{bridge.base_url}/v1beta/models?pageSize=1000")
        assert status == 200
        model_names = [m["name"] for m in v1beta_models["models"]]
        assert "models/gemini-3.1-pro-preview" in model_names
        assert "models/deepseek-flash" in model_names

        status, v1_models = _http_get_json(f"{bridge.base_url}/v1/models")
        assert status == 200 and v1_models["object"] == "list"

        status, ctype, raw = _http_post_raw(
            f"{bridge.base_url}/v1beta/models/gemini-3.1-pro-preview:generateContent",
            {"contents": [{"role": "user", "parts": [{"text": "Hi"}]}]},
            headers={"X-Goog-Api-Key": "dummy-client-key"},
        )
        assert status == 200
        assert "application/json" in ctype
        parsed = json.loads(raw)
        assert parsed["candidates"][0]["content"]["parts"][0]["text"] == "Hello from DeepSeek!"
        assert parsed["candidates"][0]["finishReason"] == "STOP"
        assert parsed["usageMetadata"]["totalTokenCount"] == 15

        # Bridge used configured upstream API key (not client dummy key)
        assert len(upstream.requests) == 1
        assert upstream.requests[0]["headers"]["authorization"] == "Bearer sk-real-upstream-secret"
        assert upstream.requests[0]["payload"]["model"] == "deepseek-flash"


def test_bridge_sse_streaming_text_and_multiturn_tool_roundtrip() -> None:
    def upstream_handler(
        handler: BaseHTTPRequestHandler, payload: dict[str, Any], idx: int
    ) -> None:
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.end_headers()
        if idx == 0:
            chunks = [
                {
                    "model": "deepseek-flash",
                    "choices": [
                        {"index": 0, "delta": {"reasoning_content": "Need to read file."}}
                    ],
                },
                {
                    "model": "deepseek-flash",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call_ds_01",
                                        "type": "function",
                                        "function": {"name": "read_file", "arguments": '{"Path":'},
                                    }
                                ]
                            },
                        }
                    ],
                },
                {
                    "model": "deepseek-flash",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "function": {"arguments": ' "/tmp/demo.py"}'},
                                    }
                                ]
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 12, "total_tokens": 62},
                },
            ]
        else:
            chunks = [
                {
                    "model": "deepseek-flash",
                    "choices": [{"index": 0, "delta": {"content": "All "}}],
                },
                {
                    "model": "deepseek-flash",
                    "choices": [
                        {"index": 0, "delta": {"content": "fixed!"}, "finish_reason": "stop"}
                    ],
                    "usage": {"prompt_tokens": 90, "completion_tokens": 8, "total_tokens": 98},
                },
            ]
        for ch in chunks:
            handler.wfile.write(f"data: {json.dumps(ch)}\n\n".encode())
        handler.wfile.write(b"data: [DONE]\n\n")
        handler.wfile.flush()

    with (
        _MockUpstreamServer(upstream_handler) as upstream,
        GeminiToChatBridge(
            upstream.base_url,
            api_key="sk-test-stream",
            override_model="deepseek-flash",
        ) as bridge,
    ):
        url = (
            f"{bridge.base_url}"
            "/v1beta/models/gemini-3.1-pro-preview:streamGenerateContent?alt=sse"
        )
        # Turn 1: Expect thought SSE frame + functionCall SSE frame
        status1, ctype1, raw1 = _http_post_raw(
            url,
            {
                "contents": [{"role": "user", "parts": [{"text": "Read /tmp/demo.py"}]}],
                "tools": [
                    {
                        "functionDeclarations": [
                            {
                                "name": "read_file",
                                "parameters": {
                                    "type": "OBJECT",
                                    "properties": {"Path": {"type": "STRING"}},
                                },
                            }
                        ]
                    }
                ],
            },
        )
        assert status1 == 200
        assert "text/event-stream" in ctype1
        frames1 = _parse_sse_frames(raw1)
        assert len(frames1) == 2
        assert frames1[0]["candidates"][0]["content"]["parts"][0] == {
            "thought": True,
            "text": "Need to read file.",
        }
        fc_part = frames1[1]["candidates"][0]["content"]["parts"][0]["functionCall"]
        assert fc_part == {
            "id": "call_ds_01",
            "name": "read_file",
            "args": {"Path": "/tmp/demo.py"},
        }
        assert frames1[1]["candidates"][0]["finishReason"] == "STOP"
        assert frames1[1]["usageMetadata"]["totalTokenCount"] == 62

        # Turn 2: Replay tool result WITHOUT id and WITHOUT thought (like agy gateway mode)
        status2, _, raw2 = _http_post_raw(
            url,
            {
                "contents": [
                    {"role": "user", "parts": [{"text": "Read /tmp/demo.py"}]},
                    {
                        "role": "model",
                        "parts": [
                            {
                                "functionCall": {
                                    "name": "read_file",
                                    "args": {"Path": "/tmp/demo.py"},
                                }
                            }
                        ],
                    },
                    {
                        "role": "user",
                        "parts": [
                            {
                                "functionResponse": {
                                    "name": "read_file",
                                    "response": {"output": "x = 42"},
                                }
                            }
                        ],
                    },
                ]
            },
        )
        assert status2 == 200
        frames2 = _parse_sse_frames(raw2)
        combined_text = "".join(
            p.get("text", "")
            for fr in frames2
            for p in fr["candidates"][0].get("content", {}).get("parts", [])
        )
        assert combined_text == "All fixed!"
        assert frames2[-1]["candidates"][0]["finishReason"] == "STOP"
        assert frames2[-1]["usageMetadata"]["totalTokenCount"] == 98

        # Verify reasoning_content was replayed to upstream on Turn 2 via signature cache!
        turn2_msgs = upstream.requests[1]["payload"]["messages"]
        assert turn2_msgs[1]["role"] == "assistant"
        assert turn2_msgs[1]["reasoning_content"] == "Need to read file."
        assert turn2_msgs[2]["role"] == "tool"
        assert turn2_msgs[2]["tool_call_id"] == turn2_msgs[1]["tool_calls"][0]["id"]


def test_bridge_stream_generate_content_json_array_mode() -> None:
    def upstream_handler(
        handler: BaseHTTPRequestHandler, payload: dict[str, Any], idx: int
    ) -> None:
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.end_headers()
        chunks = [
            {"model": "deepseek-flash", "choices": [{"index": 0, "delta": {"content": "Ping"}}]},
            {
                "model": "deepseek-flash",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6},
            },
        ]
        for ch in chunks:
            handler.wfile.write(f"data: {json.dumps(ch)}\n\n".encode())
        handler.wfile.write(b"data: [DONE]\n\n")
        handler.wfile.flush()

    with (
        _MockUpstreamServer(upstream_handler) as upstream,
        GeminiToChatBridge(
            upstream.base_url,
            api_key="sk-json-arr",
            override_model="deepseek-flash",
        ) as bridge,
    ):
        status, ctype, raw = _http_post_raw(
            f"{bridge.base_url}/v1beta/models/gemini-2.5-flash:streamGenerateContent",
            {"contents": [{"role": "user", "parts": [{"text": "ping"}]}]},
        )
        assert status == 200
        assert "application/json" in ctype
        arr = json.loads(raw)
        assert isinstance(arr, list) and len(arr) >= 2
        assert arr[0]["candidates"][0]["content"]["parts"][0]["text"] == "Ping"
        assert arr[-1]["candidates"][0]["finishReason"] == "STOP"


def test_bridge_secret_redaction_on_upstream_errors() -> None:
    secret_upstream = "sk-super-secret-upstream-token-9876543210"
    secret_client = "AIzaSySecretClientKey1234567890"

    def upstream_handler(
        handler: BaseHTTPRequestHandler, payload: dict[str, Any], idx: int
    ) -> None:
        err_body = json.dumps(
            {
                "error": {
                    "message": (
                        f"Auth failed for Bearer {secret_upstream} and key {secret_client}"
                    )
                }
            }
        ).encode("utf-8")
        handler.send_response(401)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(err_body)))
        handler.end_headers()
        handler.wfile.write(err_body)

    with (
        _MockUpstreamServer(upstream_handler) as upstream,
        GeminiToChatBridge(upstream.base_url, api_key=secret_upstream) as bridge,
    ):
        status, _, raw = _http_post_raw(
            f"{bridge.base_url}/v1beta/models/gemini-2.5-flash:generateContent?key={secret_client}",
            {"contents": [{"role": "user", "parts": [{"text": "hello"}]}]},
            headers={"X-Goog-Api-Key": secret_client},
        )
        assert status == 401
        assert secret_upstream not in raw
        assert secret_client not in raw
        err_json = json.loads(raw)
        assert err_json["error"]["status"] == "UNAUTHENTICATED"
        assert "[REDACTED]" in err_json["error"]["message"]


def test_cli_bridge_gemini_help_and_loopback_rejection() -> None:
    runner = CliRunner()
    help_res = runner.invoke(
        app,
        ["bridge", "gemini", "--help"],
        env={"NO_COLOR": "1", "COLUMNS": "140"},
    )
    assert help_res.exit_code == 0
    plain_help = re.sub(r"\x1b\[[0-9;]*m", "", help_res.output)
    assert "--upstream-base-url" in plain_help
    assert "--model" in plain_help
    assert "--api-key-env" in plain_help

    bad_host_res = runner.invoke(app, ["bridge", "gemini", "--host", "0.0.0.0"])
    assert bad_host_res.exit_code == 2
    assert "loopback" in bad_host_res.output.lower()


def test_normalize_gemini_schema_max_properties_nullable_unions_and_allof_ref() -> None:
    schema_with_props = {
        "type": "OBJECT",
        "minProperties": "1",
        "maxProperties": "12",
        "properties": {
            "choice_any": {
                "anyOf": [{"type": "STRING"}, {"type": "INTEGER"}],
                "nullable": True,
            },
            "choice_any_already_null": {
                "anyOf": [{"type": "STRING"}, {"type": "NULL"}],
                "nullable": True,
            },
            "choice_one": {
                "oneOf": [{"type": "BOOLEAN"}],
                "nullable": True,
            },
        },
    }
    norm = normalize_gemini_schema(schema_with_props)
    assert norm["minProperties"] == 1
    assert norm["maxProperties"] == 12
    assert norm["properties"]["choice_any"] == {
        "anyOf": [{"type": "string"}, {"type": "integer"}, {"type": "null"}]
    }
    assert norm["properties"]["choice_any_already_null"] == {
        "anyOf": [{"type": "string"}, {"type": "null"}]
    }
    assert norm["properties"]["choice_one"] == {
        "oneOf": [{"type": "boolean"}, {"type": "null"}]
    }

    all_of_norm = normalize_gemini_schema(
        {"allOf": [{"type": "OBJECT", "properties": {"a": {"type": "STRING"}}}]}
    )
    assert "type" not in all_of_norm
    assert all_of_norm["allOf"][0]["type"] == "object"

    ref_norm = normalize_gemini_schema(
        {"$ref": "#/$defs/Item", "$defs": {"Item": {"type": "STRING"}}}
    )
    assert "type" not in ref_norm
    assert ref_norm["$ref"] == "#/$defs/Item"
    assert ref_norm["$defs"]["Item"] == {"type": "string"}


def test_translate_gemini_request_ignores_bool_max_tokens_and_clears_stale_pending_calls() -> None:
    chat_bool_camel = translate_gemini_request_to_chat(
        {
            "contents": [{"role": "user", "parts": [{"text": "hi"}]}],
            "generationConfig": {"maxOutputTokens": True},
        }
    )
    assert "max_tokens" not in chat_bool_camel

    chat_bool_snake = translate_gemini_request_to_chat(
        {
            "contents": [{"role": "user", "parts": [{"text": "hi"}]}],
            "generation_config": {"max_output_tokens": True},
        }
    )
    assert "max_tokens" not in chat_bool_snake

    # Turn 1 calls read_file (never answered), Turn 2 is a normal user turn (clears pending_calls),
    # Turn 3 calls read_file again, Turn 4 responds without an ID -> MUST match Turn 3, not Turn 1!
    chat_turns = translate_gemini_request_to_chat(
        {
            "contents": [
                {"role": "user", "parts": [{"text": "First request"}]},
                {
                    "role": "model",
                    "parts": [{"functionCall": {"name": "read_file", "args": {"Path": "/old"}}}],
                },
                {"role": "user", "parts": [{"text": "Actually never mind, check /new instead"}]},
                {
                    "role": "model",
                    "parts": [{"functionCall": {"name": "read_file", "args": {"Path": "/new"}}}],
                },
                {
                    "role": "user",
                    "parts": [
                        {"functionResponse": {"name": "read_file", "response": {"ok": True}}}
                    ],
                },
            ]
        }
    )
    msgs = chat_turns["messages"]
    old_call_id = msgs[1]["tool_calls"][0]["id"]
    new_call_id = msgs[3]["tool_calls"][0]["id"]
    assert old_call_id != new_call_id
    assert msgs[4]["role"] == "tool"
    assert msgs[4]["tool_call_id"] == new_call_id


def test_gemini_bridge_streaming_handles_null_tool_call_index() -> None:
    def upstream_handler(
        handler: BaseHTTPRequestHandler, _payload: dict[str, Any], _idx: int
    ) -> None:
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.end_headers()
        chunks = [
            {
                "model": "deepseek-flash",
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": None,
                                    "id": "call_null_idx",
                                    "type": "function",
                                    "function": {"name": "read_file", "arguments": '{"p":"x"}'},
                                }
                            ]
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
            }
        ]
        for ch in chunks:
            handler.wfile.write(f"data: {json.dumps(ch)}\n\n".encode())
        handler.wfile.write(b"data: [DONE]\n\n")
        handler.wfile.flush()

    with (
        _MockUpstreamServer(upstream_handler) as upstream,
        GeminiToChatBridge(upstream.base_url, override_model="deepseek-flash") as bridge,
    ):
        status, _, raw = _http_post_raw(
            f"{bridge.base_url}/v1beta/models/gemini-2.5-flash:streamGenerateContent?alt=sse",
            {"contents": [{"role": "user", "parts": [{"text": "call tool"}]}]},
        )
        assert status == 200
        frames = _parse_sse_frames(raw)
        fc = frames[-1]["candidates"][0]["content"]["parts"][0]["functionCall"]
        assert fc == {"id": "call_null_idx", "name": "read_file", "args": {"p": "x"}}


def test_gemini_bridge_413_oversized_body_and_chunked_transfer_encoding() -> None:
    def upstream_handler(
        handler: BaseHTTPRequestHandler, payload: dict[str, Any], _idx: int
    ) -> None:
        user_text = payload["messages"][-1]["content"]
        body = json.dumps(
            {
                "model": payload["model"],
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": f"echo:{user_text}"},
                    }
                ],
            }
        ).encode("utf-8")
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    with (
        _MockUpstreamServer(upstream_handler) as upstream,
        GeminiToChatBridge(
            upstream.base_url,
            override_model="deepseek-flash",
            max_request_body_bytes=256,
        ) as bridge,
    ):
        # 1. Oversized Content-Length returns HTTP 413.
        big_payload = {"contents": [{"role": "user", "parts": [{"text": "x" * 400}]}]}
        status_413, _, raw_413 = _http_post_raw(
            f"{bridge.base_url}/v1beta/models/gemini-2.5-flash:generateContent",
            big_payload,
        )
        assert status_413 == 413
        assert "exceeds maximum" in json.loads(raw_413)["error"]["message"].lower()

        # 2. Valid Transfer-Encoding: chunked request succeeds.
        small_body = json.dumps(
            {"contents": [{"role": "user", "parts": [{"text": "chunked_ok"}]}]}
        ).encode("utf-8")
        part1, part2 = small_body[:15], small_body[15:]
        chunked_wire = (
            f"{len(part1):x}\r\n".encode()
            + part1
            + b"\r\n"
            + f"{len(part2):x}\r\n".encode()
            + part2
            + b"\r\n0\r\n\r\n"
        )
        conn = http.client.HTTPConnection(bridge.host, bridge.port, timeout=10)
        try:
            conn.putrequest("POST", "/v1beta/models/gemini-2.5-flash:generateContent")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Transfer-Encoding", "chunked")
            conn.endheaders()
            conn.send(chunked_wire)
            resp = conn.getresponse()
            resp_data = json.loads(resp.read().decode("utf-8"))
            assert resp.status == 200
            assert resp_data["candidates"][0]["content"]["parts"][0]["text"] == "echo:chunked_ok"
        finally:
            conn.close()

        # 3. Oversized Transfer-Encoding: chunked request returns HTTP 413.
        big_chunk = b"a" * 300
        big_wire = f"{len(big_chunk):x}\r\n".encode() + big_chunk + b"\r\n0\r\n\r\n"
        conn2 = http.client.HTTPConnection(bridge.host, bridge.port, timeout=10)
        try:
            conn2.putrequest("POST", "/v1beta/models/gemini-2.5-flash:generateContent")
            conn2.putheader("Content-Type", "application/json")
            conn2.putheader("Transfer-Encoding", "chunked")
            conn2.endheaders()
            conn2.send(big_wire)
            resp2 = conn2.getresponse()
            resp2.read()
            assert resp2.status == 413
        finally:
            conn2.close()


def test_gemini_bridge_midstream_upstream_disconnect_and_timeout(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def upstream_handler(
        handler: BaseHTTPRequestHandler, payload: dict[str, Any], _idx: int
    ) -> None:
        prompt = payload["messages"][-1]["content"]
        if prompt == "pre_header_timeout":
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
            handler.end_headers()
            handler.wfile.flush()
            time.sleep(0.5)
            return
        if prompt == "json_array_disconnect":
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
            handler.send_header("Transfer-Encoding", "chunked")
            handler.end_headers()
            ch = {"model": "deepseek-flash", "choices": [{"index": 0, "delta": {"content": "hi"}}]}
            frame = f"data: {json.dumps(ch)}\n\n".encode()
            handler.wfile.write(f"{len(frame):x}\r\n".encode() + frame + b"\r\nff\r\npartial")
            handler.wfile.flush()
            # Abruptly drop socket mid-chunk -> http.client.IncompleteRead!
            handler.close_connection = True
            return
        if prompt == "mid_sse_timeout":
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
            handler.end_headers()
            ch = {
                "model": "deepseek-flash",
                "choices": [{"index": 0, "delta": {"content": "partial"}}],
            }
            handler.wfile.write(f"data: {json.dumps(ch)}\n\n".encode())
            handler.wfile.flush()
            time.sleep(0.5)
            return
        body = json.dumps(
            {
                "model": "deepseek-flash",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "recovered_ok"},
                    }
                ],
            }
        ).encode("utf-8")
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
            override_model="deepseek-flash",
            timeout_sec=0.2,
        ) as bridge,
    ):
        # 1. Timeout before first SSE chunk -> clean 504 JSON error.
        status_to, _, raw_to = _http_post_raw(
            f"{bridge.base_url}/v1beta/models/gemini-2.5-flash:streamGenerateContent?alt=sse",
            {"contents": [{"role": "user", "parts": [{"text": "pre_header_timeout"}]}]},
        )
        assert status_to == 504
        assert json.loads(raw_to)["error"]["status"] == "DEADLINE_EXCEEDED"

        # 2. Mid-stream IncompleteRead in JSON-array mode (headers not sent) -> clean 502 JSON.
        status_inc, _, raw_inc = _http_post_raw(
            f"{bridge.base_url}/v1beta/models/gemini-2.5-flash:streamGenerateContent",
            {"contents": [{"role": "user", "parts": [{"text": "json_array_disconnect"}]}]},
        )
        assert status_inc == 502
        assert json.loads(raw_inc)["error"]["status"] == "UNAVAILABLE"

        # 3. Mid-stream timeout AFTER SSE headers sent -> logs warning, closes cleanly.
        status_mid, ctype_mid, raw_mid = _http_post_raw(
            f"{bridge.base_url}/v1beta/models/gemini-2.5-flash:streamGenerateContent?alt=sse",
            {"contents": [{"role": "user", "parts": [{"text": "mid_sse_timeout"}]}]},
        )
        assert status_mid == 200
        assert "text/event-stream" in ctype_mid
        frames_mid = _parse_sse_frames(raw_mid)
        assert frames_mid[0]["candidates"][0]["content"]["parts"][0]["text"] == "partial"

        # 4. Bridge remains completely healthy afterwards.
        status_ok, _, raw_ok = _http_post_raw(
            f"{bridge.base_url}/v1beta/models/gemini-2.5-flash:generateContent",
            {"contents": [{"role": "user", "parts": [{"text": "healthy"}]}]},
        )
        assert status_ok == 200
        assert (
            json.loads(raw_ok)["candidates"][0]["content"]["parts"][0]["text"] == "recovered_ok"
        )


def test_gemini_bridge_concurrent_multithreaded_requests() -> None:
    def upstream_handler(
        handler: BaseHTTPRequestHandler, payload: dict[str, Any], _idx: int
    ) -> None:
        token = payload["messages"][-1]["content"]
        if payload.get("stream"):
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
            handler.end_headers()
            ch = {
                "model": "deepseek-flash",
                "choices": [{"index": 0, "delta": {"content": f"sse:{token}"}}],
            }
            done = {
                "model": "deepseek-flash",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            }
            handler.wfile.write(f"data: {json.dumps(ch)}\n\n".encode())
            handler.wfile.write(f"data: {json.dumps(done)}\n\n".encode())
            handler.wfile.write(b"data: [DONE]\n\n")
            handler.wfile.flush()
            return
        body = json.dumps(
            {
                "model": "deepseek-flash",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": f"json:{token}"},
                    }
                ],
            }
        ).encode("utf-8")
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    with (
        _MockUpstreamServer(upstream_handler) as upstream,
        GeminiToChatBridge(upstream.base_url, override_model="deepseek-flash") as bridge,
    ):
        def _worker(i: int) -> tuple[int, str]:
            if i % 2 == 0:
                st, _, raw = _http_post_raw(
                    f"{bridge.base_url}/v1beta/models/gemini-2.5-flash:generateContent",
                    {"contents": [{"role": "user", "parts": [{"text": f"req-{i}"}]}]},
                )
                return st, json.loads(raw)["candidates"][0]["content"]["parts"][0]["text"]
            st, _, raw = _http_post_raw(
                f"{bridge.base_url}/v1beta/models/gemini-2.5-flash:streamGenerateContent?alt=sse",
                {"contents": [{"role": "user", "parts": [{"text": f"req-{i}"}]}]},
            )
            frames = _parse_sse_frames(raw)
            text = "".join(
                p.get("text", "")
                for fr in frames
                for p in fr["candidates"][0].get("content", {}).get("parts", [])
            )
            return st, text

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(_worker, range(8)))

        for i, (st, text) in enumerate(results):
            assert st == 200
            expected_prefix = "json" if i % 2 == 0 else "sse"
            assert text == f"{expected_prefix}:req-{i}"

