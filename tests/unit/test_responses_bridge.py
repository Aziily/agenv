"""Offline unit & loopback tests for the OpenAI Responses -> Chat Completions bridge."""

from __future__ import annotations

import http.client
import json
import logging
import os
import subprocess
import threading
import time
import tomllib
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from agenv.bridges import (
    ResponsesToChatBridge,
    render_codex_bridge_config_toml,
    translate_chat_response_to_responses,
    translate_responses_request_to_chat,
)
from agenv.bridges._common import ReasoningCache
from agenv.orchestrator import _merge_no_proxy
from tests.helpers.env import CODEX_LOCAL_BIN


class _MockChatUpstream:
    """In-process mock OpenAI Chat Completions server on 127.0.0.1:0."""

    def __init__(self, handler_fn: Any) -> None:
        self.requests: list[dict[str, Any]] = []
        self._handler_fn = handler_fn
        parent = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                pass

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b""
                body = json.loads(raw.decode("utf-8")) if raw else {}
                req_record = {
                    "path": self.path,
                    "authorization": self.headers.get("Authorization", ""),
                    "body": body,
                }
                turn_idx = len(parent.requests)
                parent.requests.append(req_record)
                parent._handler_fn(self, req_record, turn_idx)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def __enter__(self) -> _MockChatUpstream:
        self._thread.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5.0)


def _send_json_response(
    handler: BaseHTTPRequestHandler,
    status: int,
    payload: dict[str, Any],
) -> None:
    raw = json.dumps(payload).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(raw)))
    handler.send_header("Connection", "close")
    handler.end_headers()
    handler.wfile.write(raw)
    handler.wfile.flush()


def _send_sse_chunks(handler: BaseHTTPRequestHandler, chunks: list[dict[str, Any] | str]) -> None:
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Cache-Control", "no-cache")
    handler.send_header("Connection", "close")
    handler.end_headers()
    for chunk in chunks:
        data_str = chunk if isinstance(chunk, str) else json.dumps(chunk)
        handler.wfile.write(f"data: {data_str}\n\n".encode())
    handler.wfile.flush()


def _post_responses(
    base_url: str,
    payload: dict[str, Any],
    *,
    api_key: str = "sk-client-dummy-token-999999",
) -> tuple[int, str, bytes]:
    req = urllib.request.Request(
        f"{base_url}/responses",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read()


def _parse_sse_events(raw: bytes) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    cur_event = ""
    data_lines: list[str] = []
    for line in raw.decode("utf-8").splitlines():
        if not line:
            if data_lines:
                events.append((cur_event, json.loads("\n".join(data_lines))))
            cur_event = ""
            data_lines = []
        elif line.startswith("event:"):
            cur_event = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].strip())
    if data_lines:
        events.append((cur_event, json.loads("\n".join(data_lines))))
    return events


def test_loopback_host_validation_and_config_toml() -> None:
    with pytest.raises(ValueError, match="loopback"):
        ResponsesToChatBridge("https://api.deepseek.com", host="0.0.0.0")

    rendered = render_codex_bridge_config_toml(
        "http://127.0.0.1:41234/v1",
        model="deepseek-flash",
        env_key="DEEPSEEK_API_KEY",
    )
    parsed = tomllib.loads(rendered)
    assert parsed["model"] == "deepseek-flash"
    assert parsed["model_provider"] == "agenv-bridge"
    provider = parsed["model_providers"]["agenv-bridge"]
    assert provider["base_url"] == "http://127.0.0.1:41234/v1"
    assert provider["wire_api"] == "responses"
    assert provider["env_key"] == "DEEPSEEK_API_KEY"


def test_request_translation_tools_roles_and_grouping() -> None:
    req = {
        "model": "gpt-5.4-mini",
        "instructions": "Top instructions",
        "stream": False,
        "input": [
            {
                "type": "message",
                "role": "developer",
                "content": [{"type": "input_text", "text": "Dev rule"}],
            },
            {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": "Fix bug"}],
            },
            {
                "type": "function_call",
                "call_id": "call_a",
                "name": "exec_command",
                "arguments": '{"cmd":"ls"}',
            },
            {
                "type": "function_call",
                "call_id": "call_b",
                "name": "exec_command",
                "arguments": '{"cmd":"pwd"}',
            },
            {
                "type": "function_call_output",
                "call_id": "call_a",
                "output": "file1.py",
            },
            {
                "type": "function_call_output",
                "call_id": "call_b",
                "output": [{"type": "input_text", "text": "/work"}],
            },
        ],
        "tools": [
            {
                "type": "function",
                "name": "exec_command",
                "description": "Run shell command",
                "strict": False,
                "parameters": {"type": "object", "properties": {"cmd": {"type": "string"}}},
            },
            {
                "type": "namespace",
                "name": "multi_agent_v1",
                "tools": [
                    {
                        "type": "function",
                        "name": "spawn_agent",
                        "description": "Spawn subagent",
                        "parameters": {"type": "object", "properties": {}},
                    }
                ],
            },
            {"type": "custom", "name": "apply_patch", "description": "Apply patch"},
            {"type": "web_search", "external_web_access": False},
        ],
        "tool_choice": {"type": "function", "name": "exec_command"},
        "max_output_tokens": 256,
    }
    chat_req, custom_tools = translate_responses_request_to_chat(
        req,
        model_map={"gpt-5.4-mini": "deepseek-flash"},
        reasoning_by_call_id={"call_a": "Checking workspace first."},
    )
    assert chat_req["model"] == "deepseek-flash"
    assert chat_req["max_tokens"] == 256
    assert custom_tools == {"apply_patch"}
    tool_names = [t["function"]["name"] for t in chat_req["tools"]]
    assert tool_names == ["exec_command", "spawn_agent", "apply_patch"]
    assert chat_req["tool_choice"] == {"type": "function", "function": {"name": "exec_command"}}

    msgs = chat_req["messages"]
    assert [m["role"] for m in msgs] == ["system", "system", "user", "assistant", "tool", "tool"]
    assert msgs[0]["content"] == "Top instructions"
    assert msgs[1]["content"] == "Dev rule"
    assert len(msgs[3]["tool_calls"]) == 2
    assert msgs[3]["reasoning_content"] == "Checking workspace first."
    assert msgs[4] == {"role": "tool", "tool_call_id": "call_a", "content": "file1.py"}
    assert msgs[5] == {"role": "tool", "tool_call_id": "call_b", "content": "/work"}


def test_non_streaming_text_and_health_endpoints() -> None:
    def upstream_fn(handler: BaseHTTPRequestHandler, rec: dict[str, Any], _turn: int) -> None:
        assert rec["path"] == "/chat/completions"
        assert rec["authorization"] == "Bearer sk-server-configured-secret-abc"
        _send_json_response(
            handler,
            200,
            {
                "id": "chatcmpl-1",
                "object": "chat.completion",
                "created": 1700000001,
                "model": "deepseek-chat",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "Pong!"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15},
            },
        )

    with (
        _MockChatUpstream(upstream_fn) as upstream,
        ResponsesToChatBridge(
            upstream.base_url,
            api_key="sk-server-configured-secret-abc",
            default_model="deepseek-chat",
        ) as bridge,
    ):
        with urllib.request.urlopen(f"{bridge.base_url}/health", timeout=5) as resp:
            assert resp.status == 200
            assert json.loads(resp.read().decode()) == {"status": "ok"}

        status, content_type, body = _post_responses(
            bridge.base_url,
            {"input": "Ping", "stream": False},
        )
        assert status == 200
        assert "application/json" in content_type
        data = json.loads(body.decode("utf-8"))
        assert data["object"] == "response"
        assert data["status"] == "completed"
        assert data["model"] == "deepseek-chat"
        assert data["output_text"] == "Pong!"
        assert data["output"][0]["type"] == "message"
        assert data["output"][0]["content"][0]["text"] == "Pong!"
        assert data["usage"]["input_tokens"] == 12
        assert data["usage"]["output_tokens"] == 3
        assert data["usage"]["total_tokens"] == 15


def test_streaming_sse_text_response() -> None:
    def upstream_fn(handler: BaseHTTPRequestHandler, rec: dict[str, Any], _turn: int) -> None:
        assert rec["body"]["stream"] is True
        _send_sse_chunks(
            handler,
            [
                {
                    "id": "cmpl-s1",
                    "model": "deepseek-flash",
                    "choices": [{"index": 0, "delta": {"role": "assistant", "content": None}}],
                },
                {
                    "id": "cmpl-s1",
                    "model": "deepseek-flash",
                    "choices": [{"index": 0, "delta": {"content": "Hello "}}],
                },
                {
                    "id": "cmpl-s1",
                    "model": "deepseek-flash",
                    "choices": [
                        {"index": 0, "delta": {"content": "world!"}, "finish_reason": "stop"}
                    ],
                },
                {
                    "id": "cmpl-s1",
                    "model": "deepseek-flash",
                    "choices": [],
                    "usage": {"prompt_tokens": 8, "completion_tokens": 4, "total_tokens": 12},
                },
                "[DONE]",
            ],
        )

    with (
        _MockChatUpstream(upstream_fn) as upstream,
        ResponsesToChatBridge(upstream.base_url) as bridge,
    ):
        status, content_type, body = _post_responses(
            bridge.base_url,
            {"model": "deepseek-flash", "input": "Hi", "stream": True},
        )
        assert status == 200
        assert "text/event-stream" in content_type

        events = _parse_sse_events(body)
        names = [name for name, _ in events]
        assert names == [
            "response.created",
            "response.in_progress",
            "response.output_item.added",
            "response.content_part.added",
            "response.output_text.delta",
            "response.output_text.delta",
            "response.output_text.done",
            "response.content_part.done",
            "response.output_item.done",
            "response.completed",
        ]
        deltas = [ev["delta"] for name, ev in events if name == "response.output_text.delta"]
        assert "".join(deltas) == "Hello world!"
        completed = events[-1][1]["response"]
        assert completed["status"] == "completed"
        assert completed["output_text"] == "Hello world!"
        assert completed["usage"]["total_tokens"] == 12


def test_streaming_tool_call_roundtrip_preserves_reasoning_content() -> None:
    def upstream_fn(handler: BaseHTTPRequestHandler, rec: dict[str, Any], turn: int) -> None:
        if turn == 0:
            _send_sse_chunks(
                handler,
                [
                    {
                        "id": "cmpl-t0",
                        "model": "deepseek-flash",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"content": None, "reasoning_content": "Let me run echo."},
                            }
                        ],
                    },
                    {
                        "id": "cmpl-t0",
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
                                            "function": {
                                                "name": "exec_command",
                                                "arguments": '{"cmd":',
                                            },
                                        }
                                    ]
                                },
                            }
                        ],
                    },
                    {
                        "id": "cmpl-t0",
                        "model": "deepseek-flash",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "function": {"arguments": '"echo ok"}'},
                                        }
                                    ]
                                },
                                "finish_reason": "tool_calls",
                            }
                        ],
                    },
                    "[DONE]",
                ],
            )
        else:
            # Verify turn 2 includes preserved reasoning_content on the assistant message.
            msgs = rec["body"]["messages"]
            asst_msgs = [m for m in msgs if m["role"] == "assistant"]
            assert len(asst_msgs) == 1
            assert asst_msgs[0]["reasoning_content"] == "Let me run echo."
            assert asst_msgs[0]["tool_calls"][0]["id"] == "call_ds_01"
            tool_msgs = [m for m in msgs if m["role"] == "tool"]
            assert tool_msgs == [{"role": "tool", "tool_call_id": "call_ds_01", "content": "ok\n"}]

            _send_sse_chunks(
                handler,
                [
                    {
                        "id": "cmpl-t1",
                        "model": "deepseek-flash",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"content": "Command returned ok."},
                                "finish_reason": "stop",
                            }
                        ],
                    },
                    "[DONE]",
                ],
            )

    with (
        _MockChatUpstream(upstream_fn) as upstream,
        ResponsesToChatBridge(upstream.base_url) as bridge,
    ):
        status0, _, body0 = _post_responses(
            bridge.base_url,
            {
                "model": "deepseek-flash",
                "input": [{"type": "message", "role": "user", "content": "Run echo ok"}],
                "tools": [
                    {
                        "type": "function",
                        "name": "exec_command",
                        "description": "Run cmd",
                        "parameters": {"type": "object", "properties": {"cmd": {"type": "string"}}},
                    }
                ],
                "stream": True,
            },
        )
        assert status0 == 200
        events0 = _parse_sse_events(body0)
        names0 = [n for n, _ in events0]
        assert "response.output_item.added" in names0
        assert "response.function_call_arguments.delta" in names0
        assert "response.function_call_arguments.done" in names0
        assert "response.output_item.done" in names0
        assert names0[-1] == "response.completed"

        fc_item = events0[-1][1]["response"]["output"][0]
        assert fc_item["type"] == "function_call"
        assert fc_item["call_id"] == "call_ds_01"
        assert fc_item["name"] == "exec_command"
        assert json.loads(fc_item["arguments"]) == {"cmd": "echo ok"}

        # Turn 2: send function_call + function_call_output back
        status1, _, body1 = _post_responses(
            bridge.base_url,
            {
                "model": "deepseek-flash",
                "input": [
                    {"type": "message", "role": "user", "content": "Run echo ok"},
                    fc_item,
                    {"type": "function_call_output", "call_id": "call_ds_01", "output": "ok\n"},
                ],
                "stream": True,
            },
        )
        assert status1 == 200
        events1 = _parse_sse_events(body1)
        assert events1[-1][1]["response"]["output_text"] == "Command returned ok."


def test_error_handling_and_secret_redaction(caplog: pytest.LogCaptureFixture) -> None:
    secret_key = "sk-super-secret-value-do-not-leak-987654"

    def upstream_fn(handler: BaseHTTPRequestHandler, _rec: dict[str, Any], _turn: int) -> None:
        # Simulate an upstream error that dangerously echoes back the bearer token.
        _send_json_response(
            handler,
            401,
            {
                "error": {
                    "message": f"Invalid key Authorization: Bearer {secret_key}",
                    "type": "authentication_error",
                }
            },
        )

    caplog.set_level(logging.DEBUG, logger="agenv.bridges.responses_proxy")
    with (
        _MockChatUpstream(upstream_fn) as upstream,
        ResponsesToChatBridge(upstream.base_url, api_key=secret_key) as bridge,
    ):
        # 1. Upstream 401 is propagated with secret redacted in both response and logs.
        status, _, body = _post_responses(
            bridge.base_url,
            {"input": "Hi", "stream": False},
            api_key=secret_key,
        )
        assert status == 401
        body_text = body.decode("utf-8")
        assert secret_key not in body_text
        assert "[REDACTED" in body_text

        # 2. Malformed JSON returns 400.
        bad_req = urllib.request.Request(
            f"{bridge.base_url}/responses",
            data=b"{not-json",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {secret_key}"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(bad_req, timeout=5)
        assert exc_info.value.code == 400
        assert secret_key not in exc_info.value.read().decode("utf-8")

        # 3. Unknown route returns 404.
        req404 = urllib.request.Request(f"{bridge.base_url}/unknown", method="GET")
        with pytest.raises(urllib.error.HTTPError) as exc_404:
            urllib.request.urlopen(req404, timeout=5)
        assert exc_404.value.code == 404

    for record in caplog.records:
        assert secret_key not in record.getMessage()


def test_upstream_connection_failure_returns_502() -> None:
    # Bind and immediately close a socket to guarantee connection refused on loopback.
    with _MockChatUpstream(lambda *_a: None) as dead:
        dead_url = dead.base_url

    with ResponsesToChatBridge(dead_url, timeout_sec=5.0) as bridge:
        status, _, body = _post_responses(bridge.base_url, {"input": "Hi", "stream": False})
        assert status == 502
        parsed = json.loads(body.decode("utf-8"))
        assert parsed["error"]["type"] == "upstream_connection_error"


def test_non_streaming_chat_response_translator_incomplete_status() -> None:
    resp = translate_chat_response_to_responses(
        {
            "model": "deepseek-chat",
            "choices": [
                {
                    "message": {"role": "assistant", "content": "Cut off"},
                    "finish_reason": "length",
                }
            ],
            "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
        }
    )
    assert resp["status"] == "incomplete"
    assert resp["incomplete_details"] == {"reason": "max_output_tokens"}
    assert resp["output_text"] == "Cut off"


def test_codex_local_offline_roundtrip_via_bridge(tmp_path: Path) -> None:
    """Verify real codex-local binary completes a tool-call turn through ResponsesToChatBridge."""
    if not CODEX_LOCAL_BIN.is_file():
        pytest.skip(f"codex-local binary not found at {CODEX_LOCAL_BIN}")

    def upstream_fn(handler: BaseHTTPRequestHandler, rec: dict[str, Any], turn: int) -> None:
        if turn == 0:
            _send_sse_chunks(
                handler,
                [
                    {
                        "id": "cmpl-c0",
                        "model": "deepseek-flash",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"content": None, "reasoning_content": "Run pwd check."},
                            }
                        ],
                    },
                    {
                        "id": "cmpl-c0",
                        "model": "deepseek-flash",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "call_codex_1",
                                            "type": "function",
                                            "function": {
                                                "name": "exec_command",
                                                "arguments": '{"cmd":"echo bridge_ok"}',
                                            },
                                        }
                                    ]
                                },
                                "finish_reason": "tool_calls",
                            }
                        ],
                    },
                    "[DONE]",
                ],
            )
        else:
            # Confirm reasoning_content round-tripped back to upstream.
            asst = [m for m in rec["body"]["messages"] if m["role"] == "assistant"]
            assert asst and asst[-1].get("reasoning_content") == "Run pwd check."
            _send_sse_chunks(
                handler,
                [
                    {
                        "id": "cmpl-c1",
                        "model": "deepseek-flash",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"content": "Verified bridge_ok."},
                                "finish_reason": "stop",
                            }
                        ],
                    },
                    "[DONE]",
                ],
            )

    work_dir = tmp_path / "repo"
    work_dir.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=work_dir, check=True, capture_output=True)
    codex_home = tmp_path / "codex-home"
    codex_home.mkdir()

    with (
        _MockChatUpstream(upstream_fn) as upstream,
        ResponsesToChatBridge(upstream.base_url, default_model="deepseek-flash") as bridge,
    ):
        (codex_home / "config.toml").write_text(
            render_codex_bridge_config_toml(bridge.base_url, model="deepseek-flash"),
            encoding="utf-8",
        )
        env = os.environ.copy()
        env["CODEX_HOME"] = str(codex_home)
        env["AGENV_HOME"] = str(tmp_path / "agenv-home")
        env["DEEPSEEK_API_KEY"] = "sk-offline-mock-key-1234567890"
        env["AGENV_ENV_FILE"] = "/nonexistent"
        merged_np = _merge_no_proxy(env.get("NO_PROXY", ""), env.get("no_proxy", ""))
        env["NO_PROXY"] = merged_np
        env["no_proxy"] = merged_np

        proc = subprocess.run(
            [
                str(CODEX_LOCAL_BIN),
                "exec",
                "--sandbox",
                "workspace-write",
                "-c",
                'approval_policy="never"',
                "--ephemeral",
                "--json",
                "Run echo bridge_ok",
            ],
            cwd=work_dir,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        assert proc.returncode == 0, (
            f"codex-local failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
        events = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        agent_msgs = [
            ev["item"]["text"]
            for ev in events
            if ev.get("type") == "item.completed"
            and ev.get("item", {}).get("type") == "agent_message"
        ]
        assert any("bridge_ok" in msg for msg in agent_msgs), f"Unexpected events: {events}"
        assert len(upstream.requests) == 2


def test_bridge_preserves_namespace_on_function_calls_streaming_and_non_streaming() -> None:
    """Namespace tools (e.g. Codex multi_agent_v1) must echo `namespace` on function_call items."""
    from agenv.bridges.responses_proxy import extract_tool_namespaces

    raw_tools = [
        {
            "type": "function",
            "name": "exec_command",
            "parameters": {"type": "object", "properties": {}},
        },
        {
            "type": "namespace",
            "name": "multi_agent_v1",
            "tools": [
                {
                    "type": "function",
                    "name": "spawn_agent",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "agent_type": {"type": "string"},
                            "message": {"type": "string"},
                        },
                    },
                },
                {
                    "type": "function",
                    "name": "wait_agent",
                    "parameters": {"type": "object", "properties": {}},
                },
            ],
        },
    ]
    ns_map = extract_tool_namespaces(raw_tools)
    assert ns_map == {"spawn_agent": "multi_agent_v1", "wait_agent": "multi_agent_v1"}
    assert "exec_command" not in ns_map

    def upstream_fn(handler: BaseHTTPRequestHandler, rec: dict[str, Any], _idx: int) -> None:
        if rec["body"].get("stream"):
            _send_sse_chunks(
                handler,
                [
                    {
                        "id": "cmpl-ns-s",
                        "model": "deepseek-flash",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "role": "assistant",
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "call_ns_stream",
                                            "type": "function",
                                            "function": {
                                                "name": "spawn_agent",
                                                "arguments": (
                                                    '{"agent_type":"reviewer","message":"hi"}'
                                                ),
                                            },
                                        }
                                    ],
                                },
                                "finish_reason": None,
                            }
                        ],
                    },
                    {
                        "id": "cmpl-ns-s",
                        "model": "deepseek-flash",
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
                    },
                    "[DONE]",
                ],
            )
        else:
            _send_json_response(
                handler,
                200,
                {
                    "id": "cmpl-ns-1",
                    "created": 1700000000,
                    "model": "deepseek-flash",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_ns_1",
                                        "type": "function",
                                        "function": {
                                            "name": "spawn_agent",
                                            "arguments": '{"agent_type":"reviewer","message":"hi"}',
                                        },
                                    }
                                ],
                            },
                        }
                    ],
                },
            )

    with (
        _MockChatUpstream(upstream_fn) as upstream,
        ResponsesToChatBridge(upstream.base_url, default_model="deepseek-flash") as bridge,
    ):
        # 1) Non-streaming check
        status, _, raw = _post_responses(
            bridge.base_url,
            {
                "model": "deepseek-flash",
                "stream": False,
                "tools": raw_tools,
                "input": [{"role": "user", "content": "spawn reviewer"}],
            },
        )
        assert status == 200
        resp_obj = json.loads(raw.decode("utf-8"))
        fc = resp_obj["output"][0]
        assert fc["type"] == "function_call"
        assert fc["name"] == "spawn_agent"
        assert fc["namespace"] == "multi_agent_v1"

        # 2) Streaming SSE check
        status_s, _, raw_s = _post_responses(
            bridge.base_url,
            {
                "model": "deepseek-flash",
                "stream": True,
                "tools": raw_tools,
                "input": [{"role": "user", "content": "spawn reviewer"}],
            },
        )
        assert status_s == 200
        sse_events = [
            json.loads(line[5:].strip())
            for line in raw_s.decode("utf-8").splitlines()
            if line.startswith("data:")
        ]
        done_items = [
            ev["item"]
            for ev in sse_events
            if ev.get("type") == "response.output_item.done"
            and ev.get("item", {}).get("type") == "function_call"
        ]
        assert len(done_items) == 1
        assert done_items[0]["name"] == "spawn_agent"
        assert done_items[0]["namespace"] == "multi_agent_v1"
        added_items = [
            ev["item"]
            for ev in sse_events
            if ev.get("type") == "response.output_item.added"
            and ev.get("item", {}).get("type") == "function_call"
        ]
        assert added_items and added_items[0]["namespace"] == "multi_agent_v1"


def test_render_codex_bridge_config_toml_quotes_non_bare_provider_id() -> None:
    rendered = render_codex_bridge_config_toml(
        "http://127.0.0.1:41234/v1",
        model="deepseek-flash",
        provider_id="my.custom provider/v1",
        provider_name="Custom Bridge",
    )
    assert '[model_providers."my.custom provider/v1"]' in rendered
    parsed = tomllib.loads(rendered)
    assert parsed["model_provider"] == "my.custom provider/v1"
    provider = parsed["model_providers"]["my.custom provider/v1"]
    assert provider["base_url"] == "http://127.0.0.1:41234/v1"
    assert provider["wire_api"] == "responses"


def test_request_translation_ignores_bool_max_output_tokens() -> None:
    chat_req, _ = translate_responses_request_to_chat(
        {"model": "deepseek-chat", "input": "hello", "max_output_tokens": True}
    )
    assert "max_tokens" not in chat_req


def test_streaming_text_after_tool_call_opens_and_closes_second_message_item() -> None:
    def upstream_fn(handler: BaseHTTPRequestHandler, _rec: dict[str, Any], _turn: int) -> None:
        _send_sse_chunks(
            handler,
            [
                {
                    "id": "cmpl-t2",
                    "model": "deepseek-flash",
                    "choices": [{"index": 0, "delta": {"content": "Checking files. "}}],
                },
                {
                    "id": "cmpl-t2",
                    "model": "deepseek-flash",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call_mid_1",
                                        "type": "function",
                                        "function": {
                                            "name": "exec_command",
                                            "arguments": '{"cmd":"ls"}',
                                        },
                                    }
                                ]
                            },
                        }
                    ],
                },
                {
                    "id": "cmpl-t2",
                    "model": "deepseek-flash",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"content": "Trailing summary."},
                            "finish_reason": "stop",
                        }
                    ],
                },
                "[DONE]",
            ],
        )

    with (
        _MockChatUpstream(upstream_fn) as upstream,
        ResponsesToChatBridge(upstream.base_url) as bridge,
    ):
        status, _, body = _post_responses(
            bridge.base_url,
            {"model": "deepseek-flash", "input": "Check", "stream": True},
        )
        assert status == 200
        events = _parse_sse_events(body)

        msg_done_events = [
            ev
            for name, ev in events
            if name == "response.output_item.done" and ev["item"]["type"] == "message"
        ]
        assert len(msg_done_events) == 2
        assert msg_done_events[0]["output_index"] == 0
        assert msg_done_events[0]["item"]["content"][0]["text"] == "Checking files. "
        assert msg_done_events[1]["output_index"] == 2
        assert msg_done_events[1]["item"]["content"][0]["text"] == "Trailing summary."
        assert msg_done_events[0]["item"]["id"] != msg_done_events[1]["item"]["id"]

        completed = events[-1][1]["response"]
        assert completed["output_text"] == "Checking files. Trailing summary."
        assert [item["type"] for item in completed["output"]] == [
            "message",
            "function_call",
            "message",
        ]
        assert completed["output"][0]["content"][0]["text"] == "Checking files. "
        assert completed["output"][1]["call_id"] == "call_mid_1"
        assert completed["output"][2]["content"][0]["text"] == "Trailing summary."


def test_streaming_handles_null_tool_call_index() -> None:
    def upstream_fn(handler: BaseHTTPRequestHandler, _rec: dict[str, Any], _turn: int) -> None:
        _send_sse_chunks(
            handler,
            [
                {
                    "id": "cmpl-null",
                    "model": "deepseek-flash",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": None,
                                        "id": "call_null_0",
                                        "type": "function",
                                        "function": {
                                            "name": "exec_command",
                                            "arguments": '{"cmd":"pwd"}',
                                        },
                                    }
                                ]
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                },
                "[DONE]",
            ],
        )

    with (
        _MockChatUpstream(upstream_fn) as upstream,
        ResponsesToChatBridge(upstream.base_url) as bridge,
    ):
        status, _, body = _post_responses(
            bridge.base_url,
            {"model": "deepseek-flash", "input": "pwd", "stream": True},
        )
        assert status == 200
        events = _parse_sse_events(body)
        completed = events[-1][1]["response"]
        assert completed["output"][0]["call_id"] == "call_null_0"
        assert json.loads(completed["output"][0]["arguments"]) == {"cmd": "pwd"}


def test_responses_bridge_413_oversized_body_and_chunked_transfer_encoding() -> None:
    def upstream_fn(handler: BaseHTTPRequestHandler, rec: dict[str, Any], _turn: int) -> None:
        msg = rec["body"]["messages"][-1]["content"]
        _send_json_response(
            handler,
            200,
            {
                "id": "chatcmpl-c",
                "model": "deepseek-chat",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": f"ok:{msg}"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    with (
        _MockChatUpstream(upstream_fn) as upstream,
        ResponsesToChatBridge(
            upstream.base_url,
            default_model="deepseek-chat",
            max_request_body_bytes=256,
        ) as bridge,
    ):
        # 1. Oversized Content-Length returns HTTP 413.
        status_413, _, body_413 = _post_responses(
            bridge.base_url,
            {"input": "z" * 400, "stream": False},
        )
        assert status_413 == 413
        assert "exceeds maximum" in json.loads(body_413.decode("utf-8"))["error"]["message"].lower()

        # 2. Valid Transfer-Encoding: chunked request succeeds.
        small = json.dumps({"input": "chunked_resp", "stream": False}).encode("utf-8")
        p1, p2 = small[:12], small[12:]
        wire = f"{len(p1):x}\r\n".encode() + p1 + b"\r\n" + f"{len(p2):x}\r\n".encode() + p2
        wire += b"\r\n0\r\n\r\n"
        conn = http.client.HTTPConnection(bridge.host, bridge.port, timeout=10)
        try:
            conn.putrequest("POST", "/v1/responses")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Transfer-Encoding", "chunked")
            conn.endheaders()
            conn.send(wire)
            resp = conn.getresponse()
            data = json.loads(resp.read().decode("utf-8"))
            assert resp.status == 200
            assert data["output_text"] == "ok:chunked_resp"
        finally:
            conn.close()

        # 3. Oversized Transfer-Encoding: chunked request returns HTTP 413.
        big_chunk = b"b" * 300
        big_wire = f"{len(big_chunk):x}\r\n".encode() + big_chunk + b"\r\n0\r\n\r\n"
        conn2 = http.client.HTTPConnection(bridge.host, bridge.port, timeout=10)
        try:
            conn2.putrequest("POST", "/v1/responses")
            conn2.putheader("Content-Type", "application/json")
            conn2.putheader("Transfer-Encoding", "chunked")
            conn2.endheaders()
            conn2.send(big_wire)
            resp2 = conn2.getresponse()
            resp2.read()
            assert resp2.status == 413
        finally:
            conn2.close()


def test_responses_bridge_midstream_upstream_disconnect_and_timeout(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def upstream_fn(handler: BaseHTTPRequestHandler, rec: dict[str, Any], _turn: int) -> None:
        prompt = rec["body"]["messages"][-1]["content"]
        if prompt == "pre_header_timeout":
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream")
            handler.end_headers()
            handler.wfile.flush()
            time.sleep(0.5)
            return
        if prompt == "mid_stream_timeout":
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream")
            handler.end_headers()
            ch = {
                "id": "cmpl-part",
                "model": "deepseek-flash",
                "choices": [{"index": 0, "delta": {"content": "halfway"}}],
            }
            handler.wfile.write(f"data: {json.dumps(ch)}\n\n".encode())
            handler.wfile.flush()
            time.sleep(0.5)
            return
        if prompt == "mid_stream_disconnect":
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream")
            handler.send_header("Transfer-Encoding", "chunked")
            handler.end_headers()
            ch = {
                "id": "cmpl-disc",
                "model": "deepseek-flash",
                "choices": [{"index": 0, "delta": {"content": "dropped"}}],
            }
            frame = f"data: {json.dumps(ch)}\n\n".encode()
            handler.wfile.write(f"{len(frame):x}\r\n".encode() + frame + b"\r\nff\r\npartial")
            handler.wfile.flush()
            handler.close_connection = True
            return
        _send_json_response(
            handler,
            200,
            {
                "id": "cmpl-ok",
                "model": "deepseek-flash",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "bridge_alive"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    caplog.set_level(logging.WARNING, logger="agenv.bridges.responses_proxy")
    with (
        _MockChatUpstream(upstream_fn) as upstream,
        ResponsesToChatBridge(upstream.base_url, timeout_sec=0.2) as bridge,
    ):
        # 1. Timeout before first upstream SSE line -> clean 504 JSON error.
        st_to, _, body_to = _post_responses(
            bridge.base_url,
            {"model": "deepseek-flash", "input": "pre_header_timeout", "stream": True},
        )
        assert st_to == 504
        assert json.loads(body_to.decode("utf-8"))["error"]["type"] == "upstream_timeout"

        # 2. Timeout AFTER headers and first delta sent -> clean close without crashing server.
        st_mid, ctype_mid, body_mid = _post_responses(
            bridge.base_url,
            {"model": "deepseek-flash", "input": "mid_stream_timeout", "stream": True},
        )
        assert st_mid == 200
        assert "text/event-stream" in ctype_mid
        events_mid = _parse_sse_events(body_mid)
        deltas = [ev["delta"] for name, ev in events_mid if name == "response.output_text.delta"]
        assert deltas == ["halfway"]

        # 3. Mid-stream chunked IncompleteRead AFTER headers -> clean close and warning logged.
        st_disc, _, body_disc = _post_responses(
            bridge.base_url,
            {"model": "deepseek-flash", "input": "mid_stream_disconnect", "stream": True},
        )
        assert st_disc == 200
        events_disc = _parse_sse_events(body_disc)
        deltas_disc = [
            ev["delta"] for name, ev in events_disc if name == "response.output_text.delta"
        ]
        assert deltas_disc == ["dropped"]
        assert any("Upstream stream interrupted" in rec.getMessage() for rec in caplog.records)

        # 4. Subsequent request still succeeds.
        st_ok, _, body_ok = _post_responses(
            bridge.base_url,
            {"model": "deepseek-flash", "input": "alive", "stream": False},
        )
        assert st_ok == 200
        assert json.loads(body_ok.decode("utf-8"))["output_text"] == "bridge_alive"


def test_responses_bridge_concurrent_multithreaded_requests_and_reasoning_cache() -> None:
    cache = ReasoningCache(max_size=2)
    cache.remember("k1", "r1")
    cache.remember("k2", "r2")
    assert cache.get("k1") == "r1"  # Refreshes k1 as most-recently-used
    cache.remember("k3", "r3")  # Evicts k2
    assert cache.get("k2") is None
    assert cache.snapshot() == {"k1": "r1", "k3": "r3"}

    def upstream_fn(handler: BaseHTTPRequestHandler, rec: dict[str, Any], _turn: int) -> None:
        token = rec["body"]["messages"][-1]["content"]
        if rec["body"].get("stream"):
            _send_sse_chunks(
                handler,
                [
                    {
                        "id": f"cmpl-{token}",
                        "model": "deepseek-flash",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"content": f"sse:{token}"},
                                "finish_reason": "stop",
                            }
                        ],
                    },
                    "[DONE]",
                ],
            )
            return
        _send_json_response(
            handler,
            200,
            {
                "id": f"cmpl-{token}",
                "model": "deepseek-flash",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": f"json:{token}"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    with (
        _MockChatUpstream(upstream_fn) as upstream,
        ResponsesToChatBridge(upstream.base_url) as bridge,
    ):
        def _worker(i: int) -> tuple[int, str]:
            is_stream = bool(i % 2)
            st, _, raw = _post_responses(
                bridge.base_url,
                {"model": "deepseek-flash", "input": f"req-{i}", "stream": is_stream},
            )
            if is_stream:
                events = _parse_sse_events(raw)
                return st, events[-1][1]["response"]["output_text"]
            return st, json.loads(raw.decode("utf-8"))["output_text"]

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(_worker, range(8)))

        for i, (st, text) in enumerate(results):
            assert st == 200
            prefix = "sse" if i % 2 else "json"
            assert text == f"{prefix}:req-{i}"


