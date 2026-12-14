"""True upstream engine integration for stanford-oval/storm under agenv.

Drives the real upstream ``knowledge_storm.STORMWikiRunner`` + ``STORMWikiLMConfigs``
(``LitellmModel``) inside ``agenv``'s isolated ``storm`` Python environment while enforcing
a cryptographic Phase 1 -> Freeze -> Phase 2 boundary and strict symlink containment:

- Phase 1 (``researcher``): runs upstream ``STORMWikiRunner.run(do_research=True,
  do_generate_outline=True, do_generate_article=False, do_polish_article=False)``
  to curate multi-perspective evidence (``conversation_log.json``, ``url_to_info.json``,
  ``raw_search_results.json``) and generate ``storm_gen_outline.txt``.
- Freeze Checkpoint (``freeze_storm_phase1``): SHA-256 hashes and marks Phase 1 evidence
  files read-only inside ``agenv``'s OS sandbox.
- Phase 2 (``writer``): verifies Phase 1 evidence is frozen in ``freeze_manifest.json``
  and runs upstream ``STORMWikiRunner.run(do_research=False, do_generate_outline=False,
  do_generate_article=True, do_polish_article=True)`` with Phase 1 evidence mounted
  read-only so article synthesis cannot fabricate or alter curated sources.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

from agenv.errors import AgenvError, RunStateError
from agenv.paths import (
    atomic_write_text,
    get_envs_dir,
    has_symlink_ancestor,
    is_same_or_parent,
    run_dir_for,
    validate_run_id,
)
from agenv.redaction import redact_secrets
from agenv.runner import (
    append_audit_log,
    exec_in_run,
    freeze_run,
    load_run_state,
    save_run_state,
)
from agenv.schema import RunStatus, SandboxMode

DEFAULT_STORM_OUT_REL = ".agenv-storm-out"
_DEFAULT_API_KEY_ENV = "DEEPSEEK_API_KEY"
REQUIRED_PHASE1_FILES: tuple[str, ...] = (
    "conversation_log.json",
    "storm_gen_outline.txt",
)
PHASE1_EVIDENCE_FILES: tuple[str, ...] = (
    "conversation_log.json",
    "url_to_info.json",
    "raw_search_results.json",
    "storm_gen_outline.txt",
)

_STORM_ENGINE_SCRIPT = r'''"""agenv driver for upstream stanford-oval/storm STORMWikiRunner."""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

import dspy
from knowledge_storm import (
    LitellmModel,
    STORMWikiLMConfigs,
    STORMWikiRunner,
    STORMWikiRunnerArguments,
)


class LocalCorpusRM(dspy.Retrieve):
    """Deterministic keyword-ranked retriever over a local markdown/text corpus directory."""

    def __init__(self, corpus_dir: Path, k: int = 3) -> None:
        super().__init__(k=k)
        self.corpus_dir = corpus_dir.resolve()
        self.usage = 0
        self.docs: list[dict[str, Any]] = []
        for path in sorted(self.corpus_dir.rglob("*")):
            if path.is_symlink() or not path.is_file():
                continue
            try:
                resolved = path.resolve()
                resolved.relative_to(self.corpus_dir)
            except (OSError, ValueError):
                continue
            if path.suffix.lower() not in {".md", ".txt", ".rst"}:
                continue
            rel = resolved.relative_to(self.corpus_dir).as_posix()
            text = resolved.read_text(encoding="utf-8", errors="ignore").strip()
            if not text:
                continue
            first_line = text.splitlines()[0].lstrip("#").strip() or rel
            tokens = set(re.findall(r"\w+", text.lower()))
            self.docs.append(
                {
                    "title": first_line,
                    "url": f"local://{rel}",
                    "description": first_line,
                    "content": text,
                    "tokens": tokens,
                }
            )

    def get_usage_and_reset(self) -> dict[str, int]:
        u = self.usage
        self.usage = 0
        return {"LocalCorpusRM": u}

    def forward(
        self,
        query_or_queries: str | list[str],
        exclude_urls: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        queries = (
            [query_or_queries]
            if isinstance(query_or_queries, str)
            else list(query_or_queries)
        )
        excluded = set(exclude_urls or [])
        self.usage += len(queries)
        results: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        for q in queries:
            q_tokens = set(re.findall(r"\w+", str(q).lower()))
            ranked = sorted(
                (d for d in self.docs if d["url"] not in excluded),
                key=lambda d: (len(q_tokens & d["tokens"]), d["url"]),
                reverse=True,
            )
            for doc in ranked[: self.k]:
                if doc["url"] in seen_urls:
                    continue
                seen_urls.add(doc["url"])
                results.append(
                    {
                        "title": doc["title"],
                        "url": doc["url"],
                        "description": doc["description"],
                        "snippets": [doc["content"]],
                    }
                )
        return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--topic", required=True)
    parser.add_argument("--corpus-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--phase", choices=["1", "2", "all"], required=True)
    parser.add_argument("--model", default="openai/deepseek-flash")
    parser.add_argument("--api-base", default="https://api.deepseek.com")
    parser.add_argument("--max-conv-turn", type=int, default=2)
    parser.add_argument("--max-perspective", type=int, default=2)
    parser.add_argument("--search-top-k", type=int, default=3)
    args = parser.parse_args()

    api_key = (
        os.environ.get("OPENAI_API_KEY", "").strip()
        or os.environ.get("DEEPSEEK_API_KEY", "").strip()
    )
    lm_kwargs = {
        "api_key": api_key,
        "api_base": args.api_base,
        "temperature": 0.4,
        "top_p": 0.9,
        "timeout": 90,
    }
    lm_configs = STORMWikiLMConfigs()
    # Use >=4096 max_tokens so reasoning-capable models (e.g. DeepSeek-V4.1-Flash) never
    # exhaust their token budget inside reasoning_content and return empty content.
    conv_lm = LitellmModel(model=args.model, max_tokens=4096, **lm_kwargs)
    outline_lm = LitellmModel(model=args.model, max_tokens=4096, **lm_kwargs)
    article_lm = LitellmModel(model=args.model, max_tokens=4096, **lm_kwargs)
    lm_configs.set_conv_simulator_lm(conv_lm)
    lm_configs.set_question_asker_lm(conv_lm)
    lm_configs.set_outline_gen_lm(outline_lm)
    lm_configs.set_article_gen_lm(article_lm)
    lm_configs.set_article_polish_lm(article_lm)

    engine_args = STORMWikiRunnerArguments(
        output_dir=args.output_dir,
        max_conv_turn=args.max_conv_turn,
        max_perspective=args.max_perspective,
        search_top_k=args.search_top_k,
        max_thread_num=1,
    )
    rm = LocalCorpusRM(Path(args.corpus_dir), k=args.search_top_k)
    runner = STORMWikiRunner(engine_args, lm_configs, rm)

    do_p1 = args.phase in ("1", "all")
    do_p2 = args.phase in ("2", "all")
    runner.run(
        topic=args.topic,
        do_research=do_p1,
        do_generate_outline=do_p1,
        do_generate_article=do_p2,
        do_polish_article=do_p2,
        remove_duplicate=False,
    )
    runner.post_run()
    print(
        json.dumps(
            {
                "ok": True,
                "phase": args.phase,
                "article_output_dir": runner.article_output_dir,
            }
        )
    )


if __name__ == "__main__":
    main()
'''


def storm_article_dir_name(topic: str) -> str:
    """Validate topic and compute upstream STORMWikiRunner's sanitized subdirectory name."""
    cleaned = topic.strip()
    if not cleaned:
        raise AgenvError("STORM topic must be non-empty")
    if any(ch in cleaned for ch in ("\x00", "\n", "\r", "\\")):
        raise AgenvError(f"STORM topic contains forbidden characters: {topic!r}")
    sanitized = cleaned.replace(" ", "_").replace("/", "_")[:100]
    if sanitized in ("", ".", "..") or ".." in sanitized:
        raise AgenvError(f"STORM topic resolves to unsafe directory name: {topic!r}")
    return sanitized


def _assert_safe_workspace_path(
    workspace_dir: Path,
    candidate: Path,
    *,
    label: str,
    parent_bound: Path | None = None,
    forbid_equal_bound: bool = False,
) -> Path:
    ws_resolved = workspace_dir.resolve()
    bound = (parent_bound or ws_resolved).resolve()
    if candidate.is_symlink() or has_symlink_ancestor(ws_resolved, candidate):
        raise AgenvError(f"Refusing symlinked {label} path: {candidate}")
    resolved = candidate.resolve()
    if not is_same_or_parent(bound, resolved):
        raise AgenvError(f"{label} escapes allowed directory {bound}: {candidate}")
    if forbid_equal_bound and resolved == bound:
        raise AgenvError(f"{label} must be a strict child of {bound}: {candidate}")
    return resolved


def _ensure_storm_driver_script(workspace_dir: Path, out_dir: Path) -> Path:
    script_path = out_dir / "_storm_driver.py"
    _assert_safe_workspace_path(
        workspace_dir,
        script_path,
        label="_storm_driver.py",
        parent_bound=out_dir,
        forbid_equal_bound=True,
    )
    atomic_write_text(script_path, _STORM_ENGINE_SCRIPT)
    return script_path


def _resolve_storm_python(agenv_home: Path | None) -> Path:
    shim = get_envs_dir(agenv_home) / "storm" / "shims" / "python"
    if not shim.is_file():
        raise AgenvError(
            f"STORM Python shim not found at {shim}. "
            "Install it first via `agenv env create storm`."
        )
    return shim


def _resolve_api_key(api_key_env: str) -> str:
    if api_key_env != _DEFAULT_API_KEY_ENV:
        val = os.environ.get(api_key_env, "").strip()
        if not val:
            raise AgenvError(f"Missing API key for STORM: set {api_key_env!r}.")
        return val
    val = (
        os.environ.get(_DEFAULT_API_KEY_ENV, "").strip()
        or os.environ.get("OPENAI_API_KEY", "").strip()
    )
    if not val:
        raise AgenvError(
            "Missing API key for STORM: set 'DEEPSEEK_API_KEY' or 'OPENAI_API_KEY'."
        )
    return val


def _run_storm_phase(
    run_id: str,
    *,
    phase: str,
    topic: str,
    corpus_dir: str = "corpus",
    model: str = "openai/deepseek-flash",
    api_base: str = "https://api.deepseek.com",
    api_key_env: str = _DEFAULT_API_KEY_ENV,
    max_conv_turn: int = 2,
    max_perspective: int = 2,
    search_top_k: int = 3,
    sandbox_override: SandboxMode | None = None,
    timeout_s: float = 300.0,
    agenv_home: Path | None = None,
) -> dict[str, Any]:
    if max_conv_turn < 1:
        raise AgenvError(f"max_conv_turn must be >= 1, got {max_conv_turn}")
    if max_perspective < 1:
        raise AgenvError(f"max_perspective must be >= 1, got {max_perspective}")
    if search_top_k < 1:
        raise AgenvError(f"search_top_k must be >= 1, got {search_top_k}")
    if timeout_s <= 0:
        raise AgenvError(f"timeout_s must be > 0, got {timeout_s}")

    dir_name = storm_article_dir_name(topic)
    validated_id = validate_run_id(run_id)
    state = load_run_state(validated_id, agenv_home=agenv_home)
    if state.status == RunStatus.CLEANED:
        raise RunStateError(f"Cannot run STORM on cleaned run {validated_id!r}")

    workspace_dir = Path(state.workspace_dir).resolve()
    raw_corpus = Path(corpus_dir)
    if not corpus_dir or raw_corpus.is_absolute():
        raise AgenvError(f"Corpus directory must be workspace-relative: {corpus_dir!r}")
    corpus_path = _assert_safe_workspace_path(
        workspace_dir,
        workspace_dir / raw_corpus,
        label="corpus_dir",
    )
    if not corpus_path.is_dir():
        raise AgenvError(f"Corpus directory not found inside workspace: {corpus_path}")

    out_dir_cand = workspace_dir / DEFAULT_STORM_OUT_REL
    out_dir = _assert_safe_workspace_path(
        workspace_dir,
        out_dir_cand,
        label="storm output dir",
        forbid_equal_bound=True,
    )
    article_dir_cand = out_dir / dir_name
    article_dir = _assert_safe_workspace_path(
        workspace_dir,
        article_dir_cand,
        label="storm article dir",
        parent_bound=out_dir,
        forbid_equal_bound=True,
    )
    article_dir_rel = article_dir.relative_to(workspace_dir).as_posix()

    if phase == "2":
        run_dir = run_dir_for(validated_id, agenv_home=agenv_home).resolve()
        manifest_file = run_dir / "freeze_manifest.json"
        if not manifest_file.is_file():
            raise RunStateError(
                f"STORM Phase 1 evidence is not frozen for run {validated_id!r}; "
                "call freeze_storm_phase1() before Phase 2."
            )
        try:
            manifest_doc = json.loads(manifest_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            raise RunStateError(
                f"Corrupt freeze_manifest.json for run {validated_id!r}: {exc}"
            ) from exc
        frozen_files = manifest_doc.get("files", {}) if isinstance(manifest_doc, dict) else {}
        missing_frozen = [
            f"{article_dir_rel}/{req}"
            for req in REQUIRED_PHASE1_FILES
            if f"{article_dir_rel}/{req}" not in frozen_files
        ]
        if missing_frozen:
            raise RunStateError(
                f"STORM Phase 1 evidence for topic {topic!r} is not frozen in "
                f"freeze_manifest.json (missing: {missing_frozen}); "
                "call freeze_storm_phase1() before Phase 2."
            )

    python_shim = _resolve_storm_python(agenv_home)
    out_dir.mkdir(parents=True, exist_ok=True)
    storm_home_cand = out_dir / ".storm-home"
    storm_home = _assert_safe_workspace_path(
        workspace_dir,
        storm_home_cand,
        label="storm_home",
        parent_bound=out_dir,
        forbid_equal_bound=True,
    )
    storm_home.mkdir(parents=True, exist_ok=True)
    driver = _ensure_storm_driver_script(workspace_dir, out_dir)

    api_key = _resolve_api_key(api_key_env)

    cmd = [
        str(python_shim),
        driver.relative_to(workspace_dir).as_posix(),
        f"--topic={topic.strip()}",
        f"--corpus-dir={corpus_path.relative_to(workspace_dir).as_posix()}",
        f"--output-dir={out_dir.relative_to(workspace_dir).as_posix()}",
        f"--phase={phase}",
        f"--model={model}",
        f"--api-base={api_base}",
        f"--max-conv-turn={max_conv_turn}",
        f"--max-perspective={max_perspective}",
        f"--search-top-k={search_top_k}",
    ]

    exec_extra_env = {
        # Upstream knowledge_storm writes $HOME/.storm_local_cache at import time and caches
        # SentenceTransformer weights in HF_HOME; redirect both strictly inside workspace.
        "HOME": str(storm_home),
        "HF_HOME": str(storm_home / ".cache" / "huggingface"),
        "DSPY_CACHEDIR": str(storm_home / ".dspy_cache"),
        "OPENAI_API_KEY": api_key,
        "OPENAI_BASE_URL": api_base,
        "LITELLM_LOCAL_MODEL_COST_MAP": "True",
    }
    role_id = "researcher" if phase in ("1", "all") else "writer"
    t0 = time.monotonic()
    res = exec_in_run(
        validated_id,
        cmd,
        role_id=role_id,
        sandbox_override=sandbox_override,
        timeout_s=timeout_s,
        extra_env=exec_extra_env,
        agenv_home=agenv_home,
    )
    duration_s = round(time.monotonic() - t0, 3)
    rc = int(res.get("returncode", -1))
    stdout_str = str(res.get("stdout") or "")
    stderr_str = str(res.get("stderr") or "")

    # Post-exec symlink defense before inspecting any artifacts on host.
    _assert_safe_workspace_path(
        workspace_dir,
        out_dir_cand,
        label="storm output dir",
        forbid_equal_bound=True,
    )
    safe_article_dir = _assert_safe_workspace_path(
        workspace_dir,
        article_dir_cand,
        label="storm article dir",
        parent_bound=out_dir,
        forbid_equal_bound=True,
    )

    artifacts: dict[str, str] = {}
    if safe_article_dir.is_dir():
        for fname in (
            *PHASE1_EVIDENCE_FILES,
            "storm_gen_article.txt",
            "storm_gen_article_polished.txt",
        ):
            fp = safe_article_dir / fname
            if fp.exists():
                safe_fp = _assert_safe_workspace_path(
                    workspace_dir,
                    fp,
                    label=fname,
                    parent_bound=safe_article_dir,
                    forbid_equal_bound=True,
                )
                if safe_fp.is_file():
                    artifacts[fname] = str(safe_fp)

    citations = 0
    word_count = 0
    art_key = (
        "storm_gen_article_polished.txt"
        if "storm_gen_article_polished.txt" in artifacts
        else ("storm_gen_article.txt" if "storm_gen_article.txt" in artifacts else None)
    )
    if art_key is not None:
        art_txt = Path(artifacts[art_key]).read_text(encoding="utf-8", errors="ignore")
        word_count = len(art_txt.split())
        citations = len(re.findall(r"\[\d+\]", art_txt))

    ok = rc == 0 and (
        all(req in artifacts for req in REQUIRED_PHASE1_FILES)
        if phase == "1"
        else (art_key is not None)
    )
    state = load_run_state(validated_id, agenv_home=agenv_home)
    storm_meta = dict(state.metadata.get("storm_engine") or {})
    storm_meta[f"phase_{phase}"] = {
        "ok": ok,
        "returncode": rc,
        "duration_s": duration_s,
        "article_dir_rel": article_dir_rel,
        "artifacts": sorted(artifacts.keys()),
        "word_count": word_count,
        "citations": citations,
    }
    state.metadata["storm_engine"] = storm_meta
    save_run_state(state, agenv_home=agenv_home)
    append_audit_log(
        state,
        {
            "event": "storm_engine_phase",
            "run_id": validated_id,
            "phase": phase,
            "ok": ok,
            "returncode": rc,
            "duration_s": duration_s,
            "artifacts": sorted(artifacts.keys()),
        },
    )
    return {
        "ok": ok,
        "run_id": validated_id,
        "phase": phase,
        "returncode": rc,
        "duration_s": duration_s,
        "article_dir": str(safe_article_dir),
        "article_dir_rel": article_dir_rel,
        "artifacts": artifacts,
        "word_count": word_count,
        "citations": citations,
        "stdout_excerpt": redact_secrets(stdout_str[-3000:], extra_secrets=[api_key]),
        "stderr_excerpt": redact_secrets(stderr_str[-2000:], extra_secrets=[api_key]),
    }


def run_storm_engine_phase1(
    run_id: str,
    *,
    topic: str,
    corpus_dir: str = "corpus",
    model: str = "openai/deepseek-flash",
    api_base: str = "https://api.deepseek.com",
    api_key_env: str = _DEFAULT_API_KEY_ENV,
    max_conv_turn: int = 2,
    max_perspective: int = 2,
    search_top_k: int = 3,
    sandbox_override: SandboxMode | None = None,
    timeout_s: float = 300.0,
    agenv_home: Path | None = None,
) -> dict[str, Any]:
    """Run upstream STORMWikiRunner Phase 1 (research + outline) inside agenv sandbox."""
    return _run_storm_phase(
        run_id,
        phase="1",
        topic=topic,
        corpus_dir=corpus_dir,
        model=model,
        api_base=api_base,
        api_key_env=api_key_env,
        max_conv_turn=max_conv_turn,
        max_perspective=max_perspective,
        search_top_k=search_top_k,
        sandbox_override=sandbox_override,
        timeout_s=timeout_s,
        agenv_home=agenv_home,
    )


def freeze_storm_phase1(
    run_id: str,
    *,
    article_dir_rel: str,
    agenv_home: Path | None = None,
) -> dict[str, Any]:
    """SHA-256 freeze STORM Phase 1 evidence & outline files before Phase 2 writing."""
    validated_id = validate_run_id(run_id)
    state = load_run_state(validated_id, agenv_home=agenv_home)
    workspace_dir = Path(state.workspace_dir).resolve()
    raw_rel = Path(article_dir_rel)
    if not article_dir_rel or raw_rel.is_absolute():
        raise AgenvError(f"article_dir_rel must be workspace-relative: {article_dir_rel!r}")
    out_dir = _assert_safe_workspace_path(
        workspace_dir,
        workspace_dir / DEFAULT_STORM_OUT_REL,
        label="storm output dir",
        forbid_equal_bound=True,
    )
    article_dir = _assert_safe_workspace_path(
        workspace_dir,
        workspace_dir / raw_rel,
        label="article_dir_rel",
        parent_bound=out_dir,
        forbid_equal_bound=True,
    )
    if not article_dir.is_dir():
        raise AgenvError(f"STORM Phase 1 article directory missing: {article_dir}")

    missing_required = [
        req for req in REQUIRED_PHASE1_FILES if not (article_dir / req).is_file()
    ]
    if missing_required:
        raise AgenvError(
            f"STORM Phase 1 incomplete under {article_dir}; missing required files: "
            f"{missing_required}"
        )

    protect_rels: list[str] = []
    for fname in PHASE1_EVIDENCE_FILES:
        fp = article_dir / fname
        if fp.exists():
            safe_fp = _assert_safe_workspace_path(
                workspace_dir,
                fp,
                label=fname,
                parent_bound=article_dir,
                forbid_equal_bound=True,
            )
            if safe_fp.is_file():
                protect_rels.append(safe_fp.relative_to(workspace_dir).as_posix())

    manifest = freeze_run(
        validated_id,
        agenv_home=agenv_home,
        extra_protect=protect_rels,
    )
    return {
        "ok": True,
        "run_id": validated_id,
        "protected_files": sorted(manifest.files.keys()),
    }


def run_storm_engine_phase2(
    run_id: str,
    *,
    topic: str,
    corpus_dir: str = "corpus",
    model: str = "openai/deepseek-flash",
    api_base: str = "https://api.deepseek.com",
    api_key_env: str = _DEFAULT_API_KEY_ENV,
    search_top_k: int = 3,
    sandbox_override: SandboxMode | None = None,
    timeout_s: float = 300.0,
    agenv_home: Path | None = None,
) -> dict[str, Any]:
    """Run upstream STORMWikiRunner Phase 2 (article + polish) over frozen Phase 1 evidence."""
    return _run_storm_phase(
        run_id,
        phase="2",
        topic=topic,
        corpus_dir=corpus_dir,
        model=model,
        api_base=api_base,
        api_key_env=api_key_env,
        search_top_k=search_top_k,
        sandbox_override=sandbox_override,
        timeout_s=timeout_s,
        agenv_home=agenv_home,
    )
