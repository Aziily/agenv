#!/usr/bin/env python3
"""DeepSeek official API dual-protocol connectivity check (OpenAI + Anthropic).

Loads DEEPSEEK_API_KEY from environment (or .env.local when --env-file is given)
and verifies HTTP 200 responses from:
  1. GET  https://api.deepseek.com/models
  2. POST https://api.deepseek.com/chat/completions          (OpenAI-compatible)
  3. POST https://api.deepseek.com/anthropic/v1/messages     (Anthropic-compatible)

Secrets are never printed to stdout/stderr.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from agpkg.redaction import redact_secrets  # noqa: E402


def _load_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        # Expand simple ${VAR} references already in os.environ
        if value.startswith("${") and value.endswith("}"):
            ref = value[2:-1]
            value = os.environ.get(ref, value)
        os.environ.setdefault(key, value)


def _http_json(
    url: str,
    headers: dict[str, str],
    payload: dict[str, object] | None = None,
    timeout: float = 30.0,
) -> tuple[int, dict[str, object], float]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return resp.status, body, round((time.perf_counter() - t0) * 1000, 1)
    except urllib.error.HTTPError as err:
        with err:
            raw = err.read().decode("utf-8", errors="replace")
        return err.code, {"error": redact_secrets(raw)}, round((time.perf_counter() - t0) * 1000, 1)
    except (urllib.error.URLError, TimeoutError) as err:
        return 0, {"error": redact_secrets(str(err))}, round((time.perf_counter() - t0) * 1000, 1)


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify DeepSeek OpenAI & Anthropic endpoints.")
    parser.add_argument(
        "--env-file",
        type=Path,
        default=REPO_ROOT / ".env.local",
        help="Optional env file to source if DEEPSEEK_API_KEY is unset.",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Model ID to test (defaults to AGPKG_TEST_MODEL or deepseek-flash).",
    )
    args = parser.parse_args()

    if not os.environ.get("DEEPSEEK_API_KEY"):
        _load_env_file(args.env_file)

    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        print(
            json.dumps({"ok": False, "error": "DEEPSEEK_API_KEY is not set"}, indent=2),
            file=sys.stderr,
        )
        return 2

    model = args.model or os.environ.get("AGPKG_TEST_MODEL") or "deepseek-flash"
    openai_base = os.environ.get("OPENAI_BASE_URL", "https://api.deepseek.com").rstrip("/")
    anthropic_base = os.environ.get(
        "ANTHROPIC_BASE_URL", "https://api.deepseek.com/anthropic"
    ).rstrip("/")

    results: dict[str, object] = {"model": model, "checks": {}}

    # 1. List models
    status_m, body_m, ms_m = _http_json(
        f"{openai_base}/models",
        headers={"Authorization": f"Bearer {api_key}"},
    )
    model_ids = (
        [m.get("id") for m in body_m.get("data", []) if isinstance(m, dict)]
        if isinstance(body_m, dict)
        else []
    )
    results["checks"]["models"] = {
        "http_status": status_m,
        "latency_ms": ms_m,
        "available_models": model_ids,
        "ok": status_m == 200,
    }

    # 2. OpenAI-compatible chat completions
    status_o, body_o, ms_o = _http_json(
        f"{openai_base}/chat/completions",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        payload={
            "model": model,
            "messages": [{"role": "user", "content": "Reply with exactly: OPENAI_OK"}],
            "max_tokens": 32,
            "temperature": 0,
        },
    )
    openai_reply = None
    if (
        status_o == 200
        and isinstance(body_o, dict)
        and isinstance(body_o.get("choices"), list)
        and body_o["choices"]
    ):
        first_choice = body_o["choices"][0]
        msg = first_choice.get("message") if isinstance(first_choice, dict) else None
        if isinstance(msg, dict):
            openai_reply = (msg.get("content") or "").strip()
    results["checks"]["openai_compat"] = {
        "endpoint": f"{openai_base}/chat/completions",
        "http_status": status_o,
        "latency_ms": ms_o,
        "reply": redact_secrets(openai_reply or ""),
        "ok": status_o == 200 and bool(openai_reply),
    }

    # 3. Anthropic-compatible messages
    status_a, body_a, ms_a = _http_json(
        f"{anthropic_base}/v1/messages",
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        },
        payload={
            "model": model,
            "max_tokens": 64,
            "messages": [{"role": "user", "content": "Reply with exactly: ANTHROPIC_OK"}],
        },
    )
    anthropic_reply = None
    if status_a == 200 and isinstance(body_a, dict) and isinstance(body_a.get("content"), list):
        text_parts = [
            block.get("text") or ""
            for block in body_a["content"]
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        anthropic_reply = "".join(text_parts).strip()
    results["checks"]["anthropic_compat"] = {
        "endpoint": f"{anthropic_base}/v1/messages",
        "http_status": status_a,
        "latency_ms": ms_a,
        "reply": redact_secrets(anthropic_reply or ""),
        "ok": status_a == 200 and bool(anthropic_reply),
    }

    all_ok = all(
        bool(check.get("ok"))
        for check in results["checks"].values()  # type: ignore[union-attr]
    )
    results["ok"] = all_ok
    print(redact_secrets(json.dumps(results, indent=2, ensure_ascii=False)))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
