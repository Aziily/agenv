"""Upstream native-engine & benchmark integration helpers (Declarative-First Policy).

Policy:
    New recipes MUST be authored declaratively via ``agpkg.toml`` (using ``[runtime]``
    ``.venv``/shims/``[[mcp]]``, ``[isolation]``, ``[fidelity]``, and ``[[roles]]``) without
    adding per-repository Python glue under ``agpkg.integrations``. This package is strictly
    scoped to native algorithm engine drivers (``openevolve``) and
    benchmark/protocol helpers (``researchboost``, ``nanolize``) and is lazy-loaded so core
    CLI startup remains fast and decoupled.
"""

from __future__ import annotations

import importlib
from typing import Any

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "NANOLIZE_UPSTREAM_SHA": ("agpkg.integrations.nanolize", "NANOLIZE_UPSTREAM_SHA"),
    "cleanup_nanolize_run": ("agpkg.integrations.nanolize", "cleanup_nanolize_run"),
    "install_runner_env_shim": ("agpkg.integrations.nanolize", "install_runner_env_shim"),
    "prepare_nanolize_run_assets": ("agpkg.integrations.nanolize", "prepare_nanolize_run_assets"),
    "probe_nanolize_mcp_stdio": ("agpkg.integrations.nanolize", "probe_nanolize_mcp_stdio"),
    "verify_nanolize_job": ("agpkg.integrations.nanolize", "verify_nanolize_job"),
    "verify_nanolize_run": ("agpkg.integrations.nanolize", "verify_nanolize_run"),
    "build_openevolve_config_yaml": (
        "agpkg.integrations.openevolve",
        "build_openevolve_config_yaml",
    ),
    "run_openevolve_engine": ("agpkg.integrations.openevolve", "run_openevolve_engine"),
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
    "install_runner_env_shim",
    "prepare_nanolize_run_assets",
    "probe_nanolize_mcp_stdio",
    "run_openevolve_engine",
    "verify_nanolize_job",
    "verify_nanolize_run",
]
