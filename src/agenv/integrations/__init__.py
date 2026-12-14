"""Upstream native-engine & benchmark integration helpers (Declarative-First Policy).

Policy:
    New recipes MUST be authored declaratively via ``agenv.toml`` (using ``[runtime]``
    ``.venv``/shims/``[[mcp]]``, ``[isolation]``, ``[fidelity]``, and ``[[roles]]``) without
    adding per-repository Python glue under ``agenv.integrations``. This package is strictly
    scoped to existing native algorithm engine drivers (``openevolve``, ``storm``) and
    benchmark/protocol helpers (``researchboost``, ``nanolize``) and is lazy-loaded so core
    CLI startup remains fast and decoupled.
"""

from __future__ import annotations

import importlib
from typing import Any

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "NANOLIZE_UPSTREAM_SHA": ("agenv.integrations.nanolize", "NANOLIZE_UPSTREAM_SHA"),
    "cleanup_nanolize_run": ("agenv.integrations.nanolize", "cleanup_nanolize_run"),
    "install_runner_env_shim": ("agenv.integrations.nanolize", "install_runner_env_shim"),
    "prepare_nanolize_run_assets": ("agenv.integrations.nanolize", "prepare_nanolize_run_assets"),
    "probe_nanolize_mcp_stdio": ("agenv.integrations.nanolize", "probe_nanolize_mcp_stdio"),
    "verify_nanolize_job": ("agenv.integrations.nanolize", "verify_nanolize_job"),
    "verify_nanolize_run": ("agenv.integrations.nanolize", "verify_nanolize_run"),
    "build_openevolve_config_yaml": (
        "agenv.integrations.openevolve",
        "build_openevolve_config_yaml",
    ),
    "run_openevolve_engine": ("agenv.integrations.openevolve", "run_openevolve_engine"),
    "freeze_storm_phase1": ("agenv.integrations.storm", "freeze_storm_phase1"),
    "run_storm_engine_phase1": ("agenv.integrations.storm", "run_storm_engine_phase1"),
    "run_storm_engine_phase2": ("agenv.integrations.storm", "run_storm_engine_phase2"),
    "storm_article_dir_name": ("agenv.integrations.storm", "storm_article_dir_name"),
}


def __getattr__(name: str) -> Any:
    spec = _LAZY_EXPORTS.get(name)
    if spec is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = spec
    value = getattr(importlib.import_module(mod_name), attr_name)
    globals()[name] = value
    return value

__all__ = [
    "NANOLIZE_UPSTREAM_SHA",
    "build_openevolve_config_yaml",
    "cleanup_nanolize_run",
    "freeze_storm_phase1",
    "install_runner_env_shim",
    "prepare_nanolize_run_assets",
    "probe_nanolize_mcp_stdio",
    "run_openevolve_engine",
    "run_storm_engine_phase1",
    "run_storm_engine_phase2",
    "storm_article_dir_name",
    "verify_nanolize_job",
    "verify_nanolize_run",
]
