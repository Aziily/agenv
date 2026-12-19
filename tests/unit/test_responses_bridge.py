"""Offline unit & loopback tests for the OpenAI Responses -> Chat Completions bridge."""

from __future__ import annotations

import http.client
import json
import logging
import threading
import time
import tomllib
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from agpkg.bridges import (
    ResponsesToChatBridge,
    render_codex_bridge_config_toml,
    translate_chat_response_to_responses,
    translate_responses_request_to_chat,
)
from agpkg.bridges._common import ReasoningCache
from agpkg.bridges.responses_proxy import extract_tool_namespaces


class _MockChatUpstream:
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
                rec = {
                    "path": self.path,
                    "authorization": self.headers.get("Authorization", ""),
                    "body": json.loads(raw.decode("utf-8")) if raw else {},
                }
                idx = len(parent.requests)
                parent.requests.append(rec)
                parent._handler_fn(self, rec, idx)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def __enter__(self) -> _MockChatUpstream:
        self._thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5.0)


def _send_json(handler: BaseHTTPRequestHandler, status: int, payload: dict[str, Any]) -> None:
    raw = json.dumps(payload).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(raw)))
    handler.send_header("Connection", "close")
    handler.end_headers()
    handler.wfile.write(raw)
    handler.wfile.flush()


def _send_sse(handler: BaseHTTPRequestHandler, chunks: list[dict[str, Any] | str]) -> None:
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Connection", "close")
    handler.end_headers()
    for ch in chunks:
        handler.wfile.write(f"data: {ch if isinstance(ch, str) else json.dumps(ch)}\n\n".encode())
    handler.wfile.flush()


def _post(
    base_url: str, payload: dict[str, Any], *, api_key: str = "sk-client-dummy-999"
) -> tuple[int, str, bytes]:
    req = urllib.request.Request(
        f"{base_url}/responses",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read()


def _parse_sse(raw: bytes) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    ev_name, data = "", []
    for line in raw.decode("utf-8").splitlines():
        if not line:
            if data:
                events.append((ev_name, json.loads("\n".join(data))))
            ev_name, data = "", []
        elif line.startswith("event:"):
            ev_name = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].strip())
    if data:
        events.append((ev_name, json.loads("\n".join(data))))
    return events


def test_config_toml_host_guard_and_request_response_translation() -> None:
    with pytest.raises(ValueError, match="loopback"):
        ResponsesToChatBridge("https://api.deepseek.com", host="0.0.0.0")

    cfg = tomllib.loads(
        render_codex_bridge_config_toml(
            "http://127.0.0.1:41234/v1",
            model="deepseek-flash",
            provider_id="my.custom provider/v1",
            env_key="DEEPSEEK_API_KEY",
        )
    )
    assert cfg["model_provider"] == "my.custom provider/v1"
    assert cfg["model_providers"]["my.custom provider/v1"]["wire_api"] == "responses"

    # Request translation: roles, grouped calls, reasoning cache, namespaces, custom tools, bool cap
    req = {
        "model": "gpt-5.4-mini",
        "instructions": "Top",
        "input": [
            {
                "type": "message",
                "role": "developer",
                "content": [{"type": "input_text", "text": "Dev"}],
            },
            {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Fix"}]},
            {"type": "function_call", "call_id": "c1", "name": "exec", "arguments": '{"cmd":"ls"}'},
            {
                "type": "function_call",
                "call_id": "c2",
                "name": "exec",
                "arguments": '{"cmd":"pwd"}',
            },
            {"type": "function_call_output", "call_id": "c1", "output": "a.py"},
            {
                "type": "function_call_output",
                "call_id": "c2",
                "output": [{"type": "input_text", "text": "/w"}],
            },
        ],
        "tools": [
            {
                "type": "function",
                "name": "exec",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "type": "namespace",
                "name": "multi_agent_v1",
                "tools": [
                    {
                        "type": "function",
                        "name": "spawn_agent",
                        "parameters": {"type": "object", "properties": {}},
                    }
                ],
            },
            {"type": "custom", "name": "apply_patch"},
        ],
        "tool_choice": {"type": "function", "name": "exec"},
        "max_output_tokens": 256,
    }
    chat, custom = translate_responses_request_to_chat(
        req, model_map={"gpt-5.4-mini": "deepseek-flash"}, reasoning_by_call_id={"c1": "Thinking."}
    )
    assert chat["model"] == "deepseek-flash" and custom == {"apply_patch"}
    assert [t["function"]["name"] for t in chat["tools"]] == ["exec", "spawn_agent", "apply_patch"]
    assert [m["role"] for m in chat["messages"]] == [
        "system",
        "system",
        "user",
        "assistant",
        "tool",
        "tool",
    ]
    assert chat["messages"][3]["reasoning_content"] == "Thinking."
    assert extract_tool_namespaces(req["tools"]) == {"spawn_agent": "multi_agent_v1"}

    bool_req, _ = translate_responses_request_to_chat(
        {"model": "m", "input": "hi", "max_output_tokens": True}
    )
    assert "max_tokens" not in bool_req

    inc = translate_chat_response_to_responses(
        {
            "model": "m",
            "choices": [
                {"message": {"role": "assistant", "content": "Cut"}, "finish_reason": "length"}
            ],
        }
    )
    assert inc["status"] == "incomplete" and inc["incomplete_details"] == {
        "reason": "max_output_tokens"
    }


def test_non_streaming_sse_tool_roundtrip_and_namespace_preservation() -> None:
    ns_tools = [
        {
            "type": "namespace",
            "name": "multi_agent_v1",
            "tools": [
                {
                    "type": "function",
                    "name": "spawn_agent",
                    "parameters": {"type": "object", "properties": {}},
                }
            ],
        }
    ]

    def upstream_fn(handler: BaseHTTPRequestHandler, rec: dict[str, Any], turn: int) -> None:
        assert rec["authorization"] == "Bearer sk-upstream-secret"
        if not rec["body"].get("stream"):
            _send_json(
                handler,
                200,
                {
                    "id": "c1",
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
                                        "id": "call_ns",
                                        "type": "function",
                                        "function": {"name": "spawn_agent", "arguments": "{}"},
                                    }
                                ],
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
                },
            )
            return
        if turn == 1:
            _send_sse(
                handler,
                [
                    {
                        "id": "s0",
                        "model": "deepseek-flash",
                        "choices": [{"index": 0, "delta": {"reasoning_content": "Run tool."}}],
                    },
                    {
                        "id": "s0",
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
                                                "name": "spawn_agent",
                                                "arguments": '{"a":',
                                            },
                                        }
                                    ]
                                },
                            }
                        ],
                    },
                    {
                        "id": "s0",
                        "model": "deepseek-flash",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "tool_calls": [{"index": 0, "function": {"arguments": "1}"}}]
                                },
                                "finish_reason": "tool_calls",
                            }
                        ],
                    },
                    "[DONE]",
                ],
            )
        else:
            # Verify Turn 2 replays preserved reasoning_content
            asst = [m for m in rec["body"]["messages"] if m["role"] == "assistant"]
            assert asst and asst[0]["reasoning_content"] == "Run tool."
            _send_sse(
                handler,
                [
                    {
                        "id": "s1",
                        "model": "deepseek-flash",
                        "choices": [{"index": 0, "delta": {"content": "Pre. "}}],
                    },
                    {
                        "id": "s1",
                        "model": "deepseek-flash",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "c_mid",
                                            "type": "function",
                                            "function": {"name": "exec", "arguments": "{}"},
                                        }
                                    ]
                                },
                            }
                        ],
                    },
                    {
                        "id": "s1",
                        "model": "deepseek-flash",
                        "choices": [
                            {"index": 0, "delta": {"content": "Post."}, "finish_reason": "stop"}
                        ],
                    },
                    "[DONE]",
                ],
            )

    with (
        _MockChatUpstream(upstream_fn) as upstream,
        ResponsesToChatBridge(
            upstream.base_url, api_key="sk-upstream-secret", default_model="deepseek-flash"
        ) as bridge,
    ):
        with urllib.request.urlopen(f"{bridge.base_url}/health", timeout=5) as h:
            assert h.status == 200 and json.loads(h.read().decode()) == {"status": "ok"}

        # 1. Non-streaming preserves namespace
        st, _, raw = _post(bridge.base_url, {"input": "spawn", "tools": ns_tools, "stream": False})
        assert st == 200 and json.loads(raw.decode())["output"][0]["namespace"] == "multi_agent_v1"

        # 2. Streaming tool call with null index preserves namespace & caches reasoning
        st0, ctype0, raw0 = _post(
            bridge.base_url,
            {
                "model": "deepseek-flash",
                "input": [{"type": "message", "role": "user", "content": "go"}],
                "tools": ns_tools,
                "stream": True,
            },
        )
        assert st0 == 200 and "text/event-stream" in ctype0
        ev0 = _parse_sse(raw0)
        fc_item = ev0[-1][1]["response"]["output"][0]
        assert fc_item["call_id"] == "call_ds_01" and fc_item["namespace"] == "multi_agent_v1"

        # 3. Turn 2 replays reasoning and emits 2 distinct message items around mid-stream tool call
        st1, _, raw1 = _post(
            bridge.base_url,
            {
                "model": "deepseek-flash",
                "input": [
                    {"type": "message", "role": "user", "content": "go"},
                    fc_item,
                    {"type": "function_call_output", "call_id": "call_ds_01", "output": "ok"},
                ],
                "stream": True,
            },
        )
        assert st1 == 200
        completed = _parse_sse(raw1)[-1][1]["response"]
        assert [i["type"] for i in completed["output"]] == ["message", "function_call", "message"]
        assert completed["output_text"] == "Pre. Post."


def test_errors_redaction_413_chunked_and_502(caplog: pytest.LogCaptureFixture) -> None:
    secret = "sk-super-secret-value-do-not-leak-987654"

    def upstream_fn(handler: BaseHTTPRequestHandler, rec: dict[str, Any], _turn: int) -> None:
        prompt = rec["body"]["messages"][-1]["content"]
        if prompt == "auth_err":
            _send_json(handler, 401, {"error": {"message": f"Invalid Bearer {secret}"}})
            return
        _send_json(
            handler,
            200,
            {
                "id": "c",
                "model": "m",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": f"ok:{prompt}"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    caplog.set_level(logging.DEBUG, logger="agpkg.bridges.responses_proxy")
    with (
        _MockChatUpstream(upstream_fn) as upstream,
        ResponsesToChatBridge(
            upstream.base_url, api_key=secret, max_request_body_bytes=256
        ) as bridge,
    ):
        # 401 redaction, 400 malformed JSON, 404 unknown, 413 oversized, chunked ok
        st401, _, body401 = _post(
            bridge.base_url, {"input": "auth_err", "stream": False}, api_key=secret
        )
        assert st401 == 401 and secret not in body401.decode() and "[REDACTED" in body401.decode()
        assert all(secret not in r.getMessage() for r in caplog.records)

        with pytest.raises(urllib.error.HTTPError) as e400:
            urllib.request.urlopen(
                urllib.request.Request(
                    f"{bridge.base_url}/responses",
                    data=b"{bad",
                    headers={"Content-Type": "application/json"},
                )
            )
        assert e400.value.code == 400
        with pytest.raises(urllib.error.HTTPError) as e404:
            urllib.request.urlopen(f"{bridge.base_url}/unknown")
        assert e404.value.code == 404

        assert _post(bridge.base_url, {"input": "z" * 400, "stream": False})[0] == 413

        small = json.dumps({"input": "chunked", "stream": False}).encode()
        wire = (
            f"{len(small[:10]):x}\r\n".encode()
            + small[:10]
            + b"\r\n"
            + f"{len(small[10:]):x}\r\n".encode()
            + small[10:]
            + b"\r\n0\r\n\r\n"
        )
        conn = http.client.HTTPConnection(bridge.host, bridge.port, timeout=5)
        try:
            conn.putrequest("POST", "/v1/responses")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Transfer-Encoding", "chunked")
            conn.endheaders()
            conn.send(wire)
            resp = conn.getresponse()
            assert (
                resp.status == 200
                and json.loads(resp.read().decode())["output_text"] == "ok:chunked"
            )
        finally:
            conn.close()

    # Dead upstream -> 502
    with _MockChatUpstream(lambda *_a: None) as dead:
        dead_url = dead.base_url
    with ResponsesToChatBridge(dead_url, timeout_sec=2.0) as bridge2:
        st502, _, b502 = _post(bridge2.base_url, {"input": "hi", "stream": False})
        assert (
            st502 == 502
            and json.loads(b502.decode())["error"]["type"] == "upstream_connection_error"
        )


def test_midstream_disconnect_timeout_and_concurrent_requests(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # LRU ReasoningCache check
    cache = ReasoningCache(max_size=2)
    cache.remember("k1", "r1")
    cache.remember("k2", "r2")
    assert cache.get("k1") == "r1"
    cache.remember("k3", "r3")
    assert cache.get("k2") is None and cache.snapshot() == {"k1": "r1", "k3": "r3"}

    def upstream_fn(handler: BaseHTTPRequestHandler, rec: dict[str, Any], _turn: int) -> None:
        prompt = rec["body"]["messages"][-1]["content"]
        if prompt == "pre_timeout":
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream")
            handler.end_headers()
            handler.wfile.flush()
            time.sleep(0.25)
            return
        if prompt == "mid_disconnect":
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream")
            handler.send_header("Transfer-Encoding", "chunked")
            handler.end_headers()
            ch = {"id": "d", "model": "m", "choices": [{"index": 0, "delta": {"content": "drop"}}]}
            frame = f"data: {json.dumps(ch)}\n\n".encode()
            handler.wfile.write(f"{len(frame):x}\r\n".encode() + frame + b"\r\nff\r\npart")
            handler.wfile.flush()
            handler.close_connection = True
            return
        if rec["body"].get("stream"):
            _send_sse(
                handler,
                [
                    {
                        "id": "s",
                        "model": "m",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {"content": f"sse:{prompt}"},
                                "finish_reason": "stop",
                            }
                        ],
                    },
                    "[DONE]",
                ],
            )
        else:
            _send_json(
                handler,
                200,
                {
                    "id": "j",
                    "model": "m",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": f"json:{prompt}"},
                            "finish_reason": "stop",
                        }
                    ],
                },
            )

    caplog.set_level(logging.WARNING, logger="agpkg.bridges.responses_proxy")
    with (
        _MockChatUpstream(upstream_fn) as upstream,
        ResponsesToChatBridge(upstream.base_url, timeout_sec=0.12) as bridge,
    ):
        assert (
            _post(bridge.base_url, {"model": "m", "input": "pre_timeout", "stream": True})[0] == 504
        )
        st_d, _, raw_d = _post(
            bridge.base_url, {"model": "m", "input": "mid_disconnect", "stream": True}
        )
        assert st_d == 200 and any(ev.get("delta") == "drop" for _, ev in _parse_sse(raw_d))
        assert any("Upstream stream interrupted" in r.getMessage() for r in caplog.records)

        # Concurrent mixed streaming + non-streaming requests remain healthy
        def _worker(i: int) -> tuple[int, str]:
            st, _, raw = _post(
                bridge.base_url, {"model": "m", "input": f"r{i}", "stream": bool(i % 2)}
            )
            if i % 2:
                return st, _parse_sse(raw)[-1][1]["response"]["output_text"]
            return st, json.loads(raw.decode())["output_text"]

        with ThreadPoolExecutor(max_workers=6) as pool:
            for i, (st, txt) in enumerate(pool.map(_worker, range(6))):
                assert st == 200 and txt == f"{'sse' if i % 2 else 'json'}:r{i}"
