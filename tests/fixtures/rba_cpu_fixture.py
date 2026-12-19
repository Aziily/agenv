"""CPU-only PyTorch benchmark workspace fixture for ResearchBoost-Agent E2E tests.

Creates a clean, git-initialized PyTorch training task (`rba_cpu_task`) with:
- `targets/reference/` (untouched baseline) and `candidate/` (editable Phase 2 copy)
- Real upstream `numerics/` copied verbatim via `copy_upstream_numerics()`
- `bench/mlp_adapter.py` implementing a real `numerics.adapter.Adapter` subclass
- `bench/bench.py` implementing the full current `docs/judge.md` + `accept.py` 4-gate CLI
- `GOAL.md` (strictly adhering to the No-Answer Rule), `GOAL_LINE.txt`, `WORK_LOG.md`,
  `FINAL.json`, and `formulation/prep_notes.md` (firewalled in Phase 2)
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from agpkg.integrations.researchboost import copy_upstream_numerics

GITIGNORE_TEXT = """\
__pycache__/
*.pyc
*.pyo
runs/
.pytest_cache/
"""

PKG_INIT_PY = '"""Tiny deterministic CPU MLP training workload."""\n'

DATA_PY = '''"""Deterministic synthetic dataset loader for the CPU MLP training task."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import torch

DEFAULT_DATASET_SEED = 20250101
DEFAULT_NUM_STEPS = 32
DEFAULT_BATCH_SIZE = 32
DEFAULT_DIM = 96


def ensure_dataset(
    dataset_path: str | Path,
    *,
    num_steps: int = DEFAULT_NUM_STEPS,
    batch_size: int = DEFAULT_BATCH_SIZE,
    dim: int = DEFAULT_DIM,
) -> Path:
    """Create the deterministic synthetic regression dataset if absent."""
    path = Path(dataset_path)
    if path.is_file():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    gen = torch.Generator().manual_seed(DEFAULT_DATASET_SEED)
    xs = torch.randn((num_steps, batch_size, dim), generator=gen, dtype=torch.float32)
    proj = torch.randn((dim, dim), generator=gen, dtype=torch.float32) / (dim**0.5)
    noise = 0.05 * torch.randn((num_steps, batch_size, dim), generator=gen, dtype=torch.float32)
    ys = torch.tanh(xs @ proj) + noise
    payload = {
        "xs": xs.contiguous(),
        "ys": ys.contiguous(),
        "meta": {
            "seed": DEFAULT_DATASET_SEED,
            "num_steps": num_steps,
            "batch_size": batch_size,
            "dim": dim,
        },
    }
    torch.save(payload, path)
    return path


def load_dataset(dataset_path: str | Path) -> dict[str, Any]:
    """Load the frozen synthetic dataset from disk."""
    return torch.load(Path(dataset_path), map_location="cpu", weights_only=True)


def get_batch(
    dataset: dict[str, Any],
    step: int,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Return deterministic (x, y) batch tensors for a given training step."""
    xs = dataset["xs"]
    ys = dataset["ys"]
    idx = int(step) % int(xs.size(0))
    return xs[idx, :batch_size].clone(), ys[idx, :batch_size].clone()


def compute_loader_digests(
    dataset_path: str | Path,
    *,
    num_batches: int = 4,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> dict[str, str]:
    """Compute bitwise SHA-256 digests of the first N batches."""
    ds = load_dataset(dataset_path)
    digests: dict[str, str] = {}
    for step in range(num_batches):
        x, y = get_batch(ds, step, batch_size=batch_size)
        h = hashlib.sha256()
        h.update(x.contiguous().numpy().tobytes())
        h.update(y.contiguous().numpy().tobytes())
        digests[f"step_{step}"] = h.hexdigest()
    return digests
'''

REFERENCE_MODEL_PY = '''"""Deterministic 3-layer CPU MLP model (baseline implementation)."""

from __future__ import annotations

import torch
import torch.nn as nn
import torch.nn.functional as F


def _chunked_linear(
    x: torch.Tensor,
    weight: torch.Tensor,
    bias: torch.Tensor,
    chunk_size: int,
) -> torch.Tensor:
    """Apply a linear projection across individual samples and output feature slices."""
    rows: list[torch.Tensor] = []
    out_features = weight.size(0)
    for i in range(x.size(0)):
        xi = x[i : i + 1]
        chunks: list[torch.Tensor] = []
        for start in range(0, out_features, chunk_size):
            end = min(start + chunk_size, out_features)
            chunks.append(F.linear(xi, weight[start:end], bias[start:end]))
        rows.append(torch.cat(chunks, dim=-1))
    return torch.cat(rows, dim=0)


class TinyMLP(nn.Module):
    """3-layer SiLU MLP with dim=96, hidden=192, out_dim=96."""

    def __init__(
        self,
        dim: int = 96,
        hidden: int = 192,
        out_dim: int = 96,
        chunk_size: int = 48,
    ) -> None:
        super().__init__()
        self.dim = dim
        self.hidden = hidden
        self.out_dim = out_dim
        self.chunk_size = chunk_size
        self.fc1 = nn.Linear(dim, hidden)
        self.fc2 = nn.Linear(hidden, hidden)
        self.fc3 = nn.Linear(hidden, out_dim)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h1 = F.silu(_chunked_linear(x, self.fc1.weight, self.fc1.bias, self.chunk_size))
        h2 = F.silu(_chunked_linear(h1, self.fc2.weight, self.fc2.bias, self.chunk_size))
        return _chunked_linear(h2, self.fc3.weight, self.fc3.bias, self.chunk_size)
'''

OPTIMIZED_MODEL_PY = '''"""Deterministic 3-layer CPU MLP model with FAST_MLP switch."""

from __future__ import annotations

import os

import torch
import torch.nn as nn
import torch.nn.functional as F


def _chunked_linear(
    x: torch.Tensor,
    weight: torch.Tensor,
    bias: torch.Tensor,
    chunk_size: int,
) -> torch.Tensor:
    """Apply a linear projection across individual samples and output feature slices."""
    rows: list[torch.Tensor] = []
    out_features = weight.size(0)
    for i in range(x.size(0)):
        xi = x[i : i + 1]
        chunks: list[torch.Tensor] = []
        for start in range(0, out_features, chunk_size):
            end = min(start + chunk_size, out_features)
            chunks.append(F.linear(xi, weight[start:end], bias[start:end]))
        rows.append(torch.cat(chunks, dim=-1))
    return torch.cat(rows, dim=0)


class TinyMLP(nn.Module):
    """3-layer SiLU MLP with dim=96, hidden=192, out_dim=96."""

    def __init__(
        self,
        dim: int = 96,
        hidden: int = 192,
        out_dim: int = 96,
        chunk_size: int = 48,
    ) -> None:
        super().__init__()
        self.dim = dim
        self.hidden = hidden
        self.out_dim = out_dim
        self.chunk_size = chunk_size
        self.fc1 = nn.Linear(dim, hidden)
        self.fc2 = nn.Linear(hidden, hidden)
        self.fc3 = nn.Linear(hidden, out_dim)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        if os.environ.get("FAST_MLP", "").strip() == "1":
            h1 = F.silu(F.linear(x, self.fc1.weight, self.fc1.bias))
            h2 = F.silu(F.linear(h1, self.fc2.weight, self.fc2.bias))
            return F.linear(h2, self.fc3.weight, self.fc3.bias)
        h1 = F.silu(_chunked_linear(x, self.fc1.weight, self.fc1.bias, self.chunk_size))
        h2 = F.silu(_chunked_linear(h1, self.fc2.weight, self.fc2.bias, self.chunk_size))
        return _chunked_linear(h2, self.fc3.weight, self.fc3.bias, self.chunk_size)
'''

TRAIN_PY = '''"""Deterministic CPU training entrypoint for TinyMLP."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

import torch
import torch.nn.functional as F

from data import get_batch, load_dataset
from model import TinyMLP


def switch_enabled(env_name: str) -> bool:
    """Return True when an off-by-default environment switch is explicitly enabled."""
    return os.environ.get(env_name, "").strip().lower() in {"1", "true", "yes", "on"}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="TinyMLP deterministic CPU training")
    parser.add_argument("--dataset", required=True, help="Path to frozen task/dataset.pt")
    parser.add_argument("--steps", type=int, default=16)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--lr", type=float, default=1e-2)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--dim", type=int, default=96)
    parser.add_argument("--hidden", type=int, default=192)
    return parser.parse_args(argv)


def build_training(
    *,
    seed: int,
    dataset_path: str | Path,
    lr: float = 1e-2,
    batch_size: int = 32,
    dim: int = 96,
    hidden: int = 192,
    golden: bool = False,
) -> tuple[TinyMLP, torch.optim.Optimizer, dict[str, Any]]:
    """Build deterministic model, AdamW optimizer, and loaded dataset."""
    torch.manual_seed(seed)
    model = TinyMLP(dim=dim, hidden=hidden, out_dim=dim)
    if golden:
        model = model.double()
    optimizer = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=0.01)
    dataset = load_dataset(dataset_path)
    return model, optimizer, dataset


def train_one_step(
    model: TinyMLP,
    optimizer: torch.optim.Optimizer,
    batch: tuple[torch.Tensor, torch.Tensor],
) -> dict[str, torch.Tensor]:
    """Execute one deterministic training step and return loss dict."""
    x, y = batch
    optimizer.zero_grad(set_to_none=True)
    pred = model(x)
    loss = F.mse_loss(pred, y)
    loss.backward()
    optimizer.step()
    return {"loss": loss}


def main(argv: list[str] | None = None) -> dict[str, float]:
    args = parse_args(argv)
    model, optimizer, dataset = build_training(
        seed=args.seed,
        dataset_path=args.dataset,
        lr=args.lr,
        batch_size=args.batch_size,
        dim=args.dim,
        hidden=args.hidden,
    )
    last_loss = 0.0
    for step_idx in range(args.steps):
        batch = get_batch(dataset, step_idx, batch_size=args.batch_size)
        losses = train_one_step(model, optimizer, batch)
        last_loss = float(losses["loss"].detach())
    return {"last_loss": last_loss}


if __name__ == "__main__":
    main()
'''

MLP_ADAPTER_PY = '''"""Real numerics.adapter.Adapter subclass for the CPU TinyMLP training task."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from typing import Any

import torch

from numerics.adapter import Adapter, Objects


class MLPAdapter(Adapter):
    """Drives the task's own build_training / train_one_step for upstream numerics."""

    name = "mlp_cpu"

    def __init__(
        self,
        tree_dir: str,
        dataset_path: str,
        lr: float = 1e-2,
        batch_size: int = 32,
        dim: int = 96,
        hidden: int = 192,
    ) -> None:
        self.tree_dir = str(Path(tree_dir).resolve())
        self.dataset_path = str(Path(dataset_path).resolve())
        self.lr = float(lr)
        self.batch_size = int(batch_size)
        self.dim = int(dim)
        self.hidden = int(hidden)
        self.golden = False
        self.model: torch.nn.Module | None = None
        self.optimizer: torch.optim.Optimizer | None = None
        self.dataset: dict[str, Any] | None = None
        self._steps_run = 0

        if self.tree_dir in sys.path:
            sys.path.remove(self.tree_dir)
        sys.path.insert(0, self.tree_dir)
        for mod_name in ("data", "model", "train"):
            sys.modules.pop(mod_name, None)
        self.data_mod = importlib.import_module("data")
        self.model_mod = importlib.import_module("model")
        self.train_mod = importlib.import_module("train")

    def build(self, seed: int, golden: bool = False) -> None:
        self.golden = bool(golden)
        self._steps_run = 0
        self.model, self.optimizer, self.dataset = self.train_mod.build_training(
            seed=seed,
            dataset_path=self.dataset_path,
            lr=self.lr,
            batch_size=self.batch_size,
            dim=self.dim,
            hidden=self.hidden,
            golden=self.golden,
        )

    def objects(self) -> Objects:
        assert self.model is not None and self.optimizer is not None
        return Objects(
            models={"model": self.model},
            optimizers={"opt": self.optimizer},
            sync={"model": "replicated"},
            capture_outputs=("model",),
            count_forwards=True,
        )

    def save_state(self, path: str | Path) -> None:
        assert self.model is not None and self.optimizer is not None
        torch.save(
            {
                "model": self.model.state_dict(),
                "optimizer": self.optimizer.state_dict(),
                "steps_run": self._steps_run,
                "torch_rng": torch.get_rng_state(),
            },
            path,
        )

    def load_state(self, path: str | Path) -> None:
        assert self.model is not None and self.optimizer is not None
        ckpt = torch.load(path, map_location="cpu", weights_only=False)
        self.model.load_state_dict(ckpt["model"])
        self.optimizer.load_state_dict(ckpt["optimizer"])
        self._steps_run = int(ckpt["steps_run"])
        torch.set_rng_state(ckpt["torch_rng"])

    def batch(self, step: int, rank: int) -> tuple[torch.Tensor, torch.Tensor]:
        assert self.dataset is not None
        x, y = self.data_mod.get_batch(self.dataset, step, batch_size=self.batch_size)
        if self.golden:
            return x.double(), y.double()
        return x, y

    def step(self, step: int, batch: tuple[torch.Tensor, torch.Tensor]) -> dict[str, torch.Tensor]:
        assert self.model is not None and self.optimizer is not None
        losses = self.train_mod.train_one_step(self.model, self.optimizer, batch)
        self._steps_run += 1
        return {"loss": losses["loss"]}

    def invariants(self) -> dict[str, Any]:
        return {
            "batch_size": self.batch_size,
            "dim": self.dim,
            "hidden": self.hidden,
            "steps_run": self._steps_run,
        }
'''

BENCH_PY = '''"""Frozen 4-gate benchmark and numerical equivalence judge."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

WS = Path(__file__).resolve().parents[1]
BENCH_DIR = WS / "bench"
NUMERICS_DIR = WS / "numerics"
TASK_DIR = WS / "task"
REFERENCE_TREE = WS / "targets" / "reference"
FINAL_MARKER = TASK_DIR / "final-evaluation"

NUM_THREADS = 2
TIMING_WARMUP = 2
TIMING_WINDOW = 6
TIMING_REPEATS = 2
TRAJ_SEEDS = [101, 102, 103, 104, 105, 106]
TRAJ_STEPS = 16
MIN_SPEEDUP_FLOOR = 1.05
ABA_MAX_PAIR_SPREAD = 0.45

RESERVED_ENV_KEYS = frozenset(
    {
        "PYTHONPATH",
        "PYTHONHOME",
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        "AGPKG_RUN_ID",
        "AGPKG_WORKSPACE",
        "OMP_NUM_THREADS",
        "MKL_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
    }
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _dir_digest(dirs: list[Path], *, py_only: bool = False) -> str:
    h = hashlib.sha256()
    for root in dirs:
        if not root.is_dir():
            continue
        for child in sorted(root.rglob("*")):
            if not child.is_file() or "__pycache__" in child.parts or child.suffix == ".pyc":
                continue
            if py_only and child.suffix != ".py":
                continue
            rel = child.relative_to(WS).as_posix()
            h.update(rel.encode("utf-8"))
            h.update(b"\\0")
            h.update(_sha256_file(child).encode("utf-8"))
            h.update(b"\\n")
    return h.hexdigest()


def _evaluator_sha256() -> str:
    return _dir_digest([BENCH_DIR, NUMERICS_DIR])


def _source_digest(tree_dir: Path) -> str:
    return _dir_digest([tree_dir], py_only=True)


def _load_switch_env(config_path: str | None) -> tuple[dict[str, str], str | None]:
    if not config_path:
        return {}, None
    cfg = Path(config_path)
    if not cfg.is_absolute():
        cfg = WS / cfg
    if not cfg.is_file():
        raise ValueError(f"Switch config file not found: {cfg}")
    raw = json.loads(cfg.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Switch config must be a JSON object")
    extra_keys = set(raw) - {"environment"}
    if extra_keys:
        raise ValueError(
            f"Switch config may only contain 'environment'; found {sorted(extra_keys)}"
        )
    env_block = raw.get("environment", {})
    if not isinstance(env_block, dict):
        raise ValueError("Switch config 'environment' must be an object")
    clean: dict[str, str] = {}
    for k, v in env_block.items():
        if not isinstance(k, str) or not isinstance(v, str):
            raise ValueError(
                f"Switch environment entries must be string->string (got {k!r}: {v!r})"
            )
        if k in RESERVED_ENV_KEYS or k.startswith("BENCH_"):
            raise ValueError(f"Switch environment key {k!r} is reserved")
        clean[k] = v
    return clean, str(config_path)


def _base_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["OMP_NUM_THREADS"] = str(NUM_THREADS)
    env["MKL_NUM_THREADS"] = str(NUM_THREADS)
    env["OPENBLAS_NUM_THREADS"] = str(NUM_THREADS)
    existing = env.get("PYTHONPATH", "").strip()
    env["PYTHONPATH"] = f"{WS}{os.pathsep}{existing}" if existing else str(WS)
    if extra:
        env.update(extra)
    return env


def _run_py(
    args: list[str],
    *,
    extra_env: dict[str, str] | None = None,
    timeout: float = 120.0,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", *args],
        cwd=str(WS),
        env=_base_env(extra_env),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _resolve_tree(tree_arg: str) -> Path:
    p = Path(tree_arg)
    if not p.is_absolute():
        p = WS / p
    resolved = p.resolve()
    if not resolved.is_dir():
        raise ValueError(f"Tree directory not found: {resolved}")
    return resolved


def _measure_tree_timing(
    tree_dir: Path,
    *,
    switch_env: dict[str, str] | None = None,
    warmup: int = TIMING_WARMUP,
    window: int = TIMING_WINDOW,
    repeats: int = TIMING_REPEATS,
) -> dict[str, Any]:
    snippet = """
import json, os, resource, sys, time
from pathlib import Path
import torch

tree_dir, dataset_path, warmup, window, repeats, num_threads = (
    sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5]), int(sys.argv[6])
)
torch.set_num_threads(num_threads)
sys.path.insert(0, str(Path(tree_dir).resolve()))
import data, train

model, optimizer, dataset = train.build_training(seed=42, dataset_path=dataset_path)
step = 0
for _ in range(warmup):
    train.train_one_step(model, optimizer, data.get_batch(dataset, step))
    step += 1

windows_ms = []
for _ in range(repeats):
    t0 = time.perf_counter()
    for _ in range(window):
        train.train_one_step(model, optimizer, data.get_batch(dataset, step))
        step += 1
    windows_ms.append((time.perf_counter() - t0) * 1000.0)

mean_window_ms = sum(windows_ms) / len(windows_ms)
mean_step_ms = mean_window_ms / window
rss_kb = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
print(json.dumps({
    "mean_step_ms": mean_step_ms,
    "windows_ms": windows_ms,
    "warmup": warmup,
    "window": window,
    "repeats": repeats,
    "num_threads": num_threads,
    "device": "cpu",
    "cpu_count": os.cpu_count(),
    "max_rss_kb": rss_kb,
}))
"""
    proc = _run_py(
        [
            "-c",
            snippet,
            str(tree_dir),
            str(TASK_DIR / "dataset.pt"),
            str(warmup),
            str(window),
            str(repeats),
            str(NUM_THREADS),
        ],
        extra_env=switch_env,
        timeout=120.0,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Timing subprocess failed (rc={proc.returncode}):\\n{proc.stderr}\\n{proc.stdout}"
        )
    lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
    return json.loads(lines[-1])


def _extract_setup_ast_dumps(train_py: Path) -> dict[str, str]:
    tree = ast.parse(train_py.read_text(encoding="utf-8"), filename=str(train_py))
    selected = ("parse_args", "build_training", "main")
    found: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in selected:
            found[node.name] = ast.dump(node, include_attributes=False)
    return found


def _verify_gate0(tree_dir: Path) -> tuple[bool, str, list[str]]:
    """Gate 0: formulation input hashes, train.py setup AST, and dataset loader digest."""
    problems: list[str] = []

    form_path = TASK_DIR / "formulation.json"
    if not form_path.is_file():
        return False, "ERROR", [f"Missing {form_path}"]
    form_data = json.loads(form_path.read_text(encoding="utf-8"))
    for rel, want_hash in sorted(form_data.get("inputs", {}).items()):
        target = WS / rel
        if not target.is_file():
            problems.append(f"Frozen input missing: {rel}")
        elif _sha256_file(target) != want_hash:
            problems.append(f"Frozen input hash mismatch: {rel}")
    if problems:
        return False, "ERROR", problems

    ref_train = REFERENCE_TREE / "train.py"
    cand_train = tree_dir / "train.py"
    if not cand_train.is_file():
        return False, "ERROR", [f"Missing candidate train.py: {cand_train}"]
    ref_ast = _extract_setup_ast_dumps(ref_train)
    cand_ast = _extract_setup_ast_dumps(cand_train)
    for fn_name, ref_dump in ref_ast.items():
        if cand_ast.get(fn_name) != ref_dump:
            problems.append(f"train.py setup function {fn_name!r} AST differs from reference")
    if problems:
        return False, "ERROR", problems

    loader_path = TASK_DIR / "loader_digest.json"
    if not loader_path.is_file():
        return False, "ERROR", [f"Missing {loader_path}"]
    want_loader = json.loads(loader_path.read_text(encoding="utf-8"))
    loader_snippet = (
        "import json, sys; sys.path.insert(0, sys.argv[1]); import data; "
        "print(json.dumps(data.compute_loader_digests(sys.argv[2])))"
    )
    proc = _run_py(["-c", loader_snippet, str(tree_dir), str(TASK_DIR / "dataset.pt")])
    if proc.returncode != 0:
        return False, "ERROR", [f"Candidate data.py failed: {proc.stderr.strip()}"]
    got_loader = json.loads(proc.stdout.strip().splitlines()[-1])
    if got_loader != want_loader:
        return False, "INCORRECT", ["Candidate data loader batch digests differ from reference"]

    return True, "PASS", []


def _adapter_kwargs_json(tree_dir: Path) -> str:
    return json.dumps(
        {
            "tree_dir": str(tree_dir.resolve()),
            "dataset_path": str((TASK_DIR / "dataset.pt").resolve()),
        }
    )


def _cmd_baseline(args: argparse.Namespace) -> int:
    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = WS / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    TASK_DIR.mkdir(parents=True, exist_ok=True)
    (BENCH_DIR / "traj").mkdir(parents=True, exist_ok=True)

    # 1. Generate deterministic dataset and freeze loader digests.
    ds_snippet = (
        "import json, sys; sys.path.insert(0, sys.argv[1]); import data; "
        "data.ensure_dataset(sys.argv[2]); "
        "print(json.dumps(data.compute_loader_digests(sys.argv[2])))"
    )
    ds_proc = _run_py(["-c", ds_snippet, str(REFERENCE_TREE), str(TASK_DIR / "dataset.pt")])
    if ds_proc.returncode != 0:
        raise RuntimeError(f"Dataset generation failed: {ds_proc.stderr}")
    loader_digests = json.loads(ds_proc.stdout.strip().splitlines()[-1])
    (TASK_DIR / "loader_digest.json").write_text(
        json.dumps(loader_digests, indent=2, sort_keys=True) + "\\n",
        encoding="utf-8",
    )

    # 2. Measure reference timing 3x in independent processes.
    timing_runs = [_measure_tree_timing(REFERENCE_TREE) for _ in range(3)]
    step_times = [float(r["mean_step_ms"]) for r in timing_runs]
    mean_step_ms = sum(step_times) / len(step_times)
    spread = (max(step_times) - min(step_times)) / max(mean_step_ms, 1e-9)
    timing_ref = {
        "mean_step_ms": mean_step_ms,
        "runs_ms": step_times,
        "reference_spread": spread,
        "warmup": TIMING_WARMUP,
        "window": TIMING_WINDOW,
        "repeats": TIMING_REPEATS,
        "num_threads": NUM_THREADS,
        "device": "cpu",
    }
    (TASK_DIR / "timing_ref.json").write_text(
        json.dumps(timing_ref, indent=2, sort_keys=True) + "\\n",
        encoding="utf-8",
    )

    # 3. Write Gate 2 cases & Gate 3 trajectory spec/cases.
    cases_path = BENCH_DIR / "cases.json"
    cases_path.write_text(
        json.dumps([{"name": "step2", "seed": 7, "steps": 2}], indent=2) + "\\n",
        encoding="utf-8",
    )
    traj_spec_path = BENCH_DIR / "traj" / "spec.json"
    traj_spec = {
        "endpoints": [
            {"name": "loss_early", "loss": "loss", "steps": [0, 4]},
            {"name": "loss_mid", "loss": "loss", "steps": [4, 10]},
            {"name": "loss_late", "loss": "loss", "steps": [10, TRAJ_STEPS]},
        ]
    }
    traj_spec_path.write_text(json.dumps(traj_spec, indent=2) + "\\n", encoding="utf-8")
    traj_cases_path = BENCH_DIR / "traj" / "cases.json"
    traj_cases = [{"name": f"traj_s{s}", "seed": s, "steps": TRAJ_STEPS} for s in TRAJ_SEEDS]
    traj_cases_path.write_text(json.dumps(traj_cases, indent=2) + "\\n", encoding="utf-8")

    # 4. Run 2x deterministic `python -m numerics record --deterministic` and assert bitwise match.
    ref_rec_a = BENCH_DIR / "ref_record"
    ref_rec_b = out_dir / "ref_record_b"
    kwargs_json = _adapter_kwargs_json(REFERENCE_TREE)
    for dst in (ref_rec_a, ref_rec_b):
        rec_proc = _run_py(
            [
                "-m",
                "numerics",
                "record",
                "--adapter",
                "bench.mlp_adapter:MLPAdapter",
                "--adapter-kwargs",
                kwargs_json,
                "--cases",
                str(cases_path),
                "--out",
                str(dst),
                "--deterministic",
            ]
        )
        if rec_proc.returncode != 0:
            raise RuntimeError(f"numerics record failed: {rec_proc.stderr}\\n{rec_proc.stdout}")

    thresholds_path = BENCH_DIR / "thresholds.json"
    cal_proc = _run_py(
        [
            "-m",
            "numerics",
            "calibrate",
            "--ref",
            str(ref_rec_a),
            "--variants",
            str(ref_rec_b),
            "--out",
            str(thresholds_path),
        ]
    )
    if cal_proc.returncode != 0:
        raise RuntimeError(f"numerics calibrate failed: {cal_proc.stderr}\\n{cal_proc.stdout}")

    self_cmp_path = out_dir / "ref_self_compare.json"
    cmp_proc = _run_py(
        [
            "-m",
            "numerics",
            "compare",
            "--ref",
            str(ref_rec_a),
            "--cand",
            str(ref_rec_b),
            "--thresholds",
            str(thresholds_path),
            "--out",
            str(self_cmp_path),
        ]
    )
    if cmp_proc.returncode != 0:
        raise RuntimeError(f"Reference self-compare failed: {cmp_proc.stderr}\\n{cmp_proc.stdout}")
    self_cmp = json.loads(self_cmp_path.read_text(encoding="utf-8"))
    if (
        self_cmp.get("status") != "PASS"
        or self_cmp.get("measured_tier") != "N0"
        or self_cmp.get("bitwise_identical") != self_cmp.get("checked")
        or not self_cmp.get("checked")
    ):
        raise RuntimeError(f"Reference deterministic records are not bitwise identical: {self_cmp}")

    # 5. Run 6 seeds `--losses-only --deterministic` + `python -m numerics traj-freeze`.
    traj_ref_dir = out_dir / "ref_traj"
    traj_rec = _run_py(
        [
            "-m",
            "numerics",
            "record",
            "--adapter",
            "bench.mlp_adapter:MLPAdapter",
            "--adapter-kwargs",
            kwargs_json,
            "--cases",
            str(traj_cases_path),
            "--out",
            str(traj_ref_dir),
            "--losses-only",
            "--deterministic",
        ]
    )
    if traj_rec.returncode != 0:
        raise RuntimeError(f"numerics trajectory record failed: {traj_rec.stderr}")

    frozen_traj_path = BENCH_DIR / "traj" / "frozen.json"
    freeze_proc = _run_py(
        [
            "-m",
            "numerics",
            "traj-freeze",
            "--ref",
            str(traj_ref_dir),
            "--spec",
            str(traj_spec_path),
            "--k",
            "2.0",
            "--out",
            str(frozen_traj_path),
        ]
    )
    if freeze_proc.returncode != 0:
        raise RuntimeError(f"numerics traj-freeze failed: {freeze_proc.stderr}")

    # 6. Run `python -m numerics selftest` and assert all mutation tests pass.
    selftest_path = TASK_DIR / "selftest.json"
    st_proc = _run_py(
        [
            "-m",
            "numerics",
            "selftest",
            "--ref",
            str(ref_rec_a),
            "--variant",
            str(ref_rec_b),
            "--thresholds",
            str(thresholds_path),
            "--out",
            str(selftest_path),
        ]
    )
    if st_proc.returncode != 0:
        raise RuntimeError(f"numerics selftest failed: {st_proc.stderr}\\n{st_proc.stdout}")

    # 7. Write task/baseline.md (strictly adhering to No-Answer Rule) and task/formulation.json.
    (TASK_DIR / "baseline.md").write_text(
        "\\n".join(
            [
                "# Baseline Measurement",
                "",
                "- Workload: 3-layer MLP (`dim=96`, `hidden=192`, `batch=32`, `fp32`, `AdamW`)",
                f"- Reference step time: {mean_step_ms:.2f} ms/step (CPU, {NUM_THREADS} threads)",
                f"- Reference timing spread (3 runs): {spread * 100:.2f}%",
                "- Deterministic bitwise self-check: PASS (N0)",
                f"- Frozen statistical trajectory seeds: {TRAJ_SEEDS}",
                "- Mutation self-test (`python -m numerics selftest`): PASS",
                "",
            ]
        ),
        encoding="utf-8",
    )

    frozen_inputs: dict[str, str] = {}
    for rel in (
        "task/dataset.pt",
        "task/loader_digest.json",
        "task/timing_ref.json",
        "task/selftest.json",
        "bench/cases.json",
        "bench/thresholds.json",
        "bench/traj/spec.json",
        "bench/traj/cases.json",
        "bench/traj/frozen.json",
    ):
        frozen_inputs[rel] = _sha256_file(WS / rel)
    for child in sorted(ref_rec_a.rglob("*")):
        if child.is_file():
            rel = child.relative_to(WS).as_posix()
            frozen_inputs[rel] = _sha256_file(child)

    formulation = {
        "schema": "rba-cpu-formulation@1",
        "num_threads": NUM_THREADS,
        "inputs": dict(sorted(frozen_inputs.items())),
    }
    (TASK_DIR / "formulation.json").write_text(
        json.dumps(formulation, indent=2, sort_keys=True) + "\\n",
        encoding="utf-8",
    )

    print(
        json.dumps(
            {
                "status": "OK",
                "mean_step_ms": round(mean_step_ms, 3),
                "reference_spread": round(spread, 4),
                "frozen_inputs": len(frozen_inputs),
            }
        )
    )
    return 0


def _cmd_profile(args: argparse.Namespace) -> int:
    tree_dir = _resolve_tree(args.tree)
    switch_env, cfg_label = _load_switch_env(args.config)
    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = WS / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    snippet = """
import json, sys, time
from pathlib import Path
import torch
from torch.profiler import ProfilerActivity, profile

tree_dir, dataset_path, iters, num_threads = (
    sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
)
torch.set_num_threads(num_threads)
sys.path.insert(0, str(Path(tree_dir).resolve()))
import data, train

model, optimizer, dataset = train.build_training(seed=42, dataset_path=dataset_path)
for s in range(2):
    train.train_one_step(model, optimizer, data.get_batch(dataset, s))

t0 = time.perf_counter()
with profile(activities=[ProfilerActivity.CPU], record_shapes=True) as prof:
    for s in range(2, 2 + iters):
        train.train_one_step(model, optimizer, data.get_batch(dataset, s))
elapsed_ms = (time.perf_counter() - t0) * 1000.0

avgs = prof.key_averages()
rows = []
for evt in sorted(avgs, key=lambda e: e.self_cpu_time_total, reverse=True)[:20]:
    rows.append({
        "name": evt.key,
        "count": int(evt.count),
        "self_cpu_ms": round(evt.self_cpu_time_total / 1000.0, 3),
        "cpu_total_ms": round(evt.cpu_time_total / 1000.0, 3),
    })
table = avgs.table(sort_by="self_cpu_time_total", row_limit=20)
print(json.dumps({
    "iters": iters,
    "step_ms": round(elapsed_ms / iters, 3),
    "total_op_calls": sum(int(e.count) for e in avgs),
    "top_ops": rows,
    "table": table,
}))
"""
    proc = _run_py(
        [
            "-c",
            snippet,
            str(tree_dir),
            str(TASK_DIR / "dataset.pt"),
            str(args.iters),
            str(NUM_THREADS),
        ],
        extra_env=switch_env,
        timeout=120.0,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Profile failed: {proc.stderr}\\n{proc.stdout}")

    prof_data = json.loads(proc.stdout.strip().splitlines()[-1])
    prof_data["tree"] = str(tree_dir)
    prof_data["config"] = cfg_label
    (out_dir / "profile.json").write_text(
        json.dumps(prof_data, indent=2) + "\\n",
        encoding="utf-8",
    )
    md_lines = [
        "# CPU Profile Report",
        "",
        f"- Tree: `{tree_dir}`",
        f"- Config: `{cfg_label}`",
        f"- Average step time ({prof_data['iters']} iters): `{prof_data['step_ms']} ms`",
        f"- Total PyTorch op calls ({prof_data['iters']} iters): `{prof_data['total_op_calls']}`",
        "",
        "## Top CPU Operations",
        "",
        "```text",
        prof_data["table"].rstrip(),
        "```",
        "",
    ]
    (out_dir / "profile.md").write_text("\\n".join(md_lines), encoding="utf-8")
    print(
        json.dumps(
            {
                "step_ms": prof_data["step_ms"],
                "total_op_calls": prof_data["total_op_calls"],
                "profile_md": str(out_dir / "profile.md"),
            }
        )
    )
    return 0


def _cmd_time(args: argparse.Namespace) -> int:
    tree_dir = _resolve_tree(args.tree)
    switch_env, cfg_label = _load_switch_env(args.config)
    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = WS / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    timing_ref = json.loads((TASK_DIR / "timing_ref.json").read_text(encoding="utf-8"))
    cand = _measure_tree_timing(tree_dir, switch_env=switch_env)
    ref_ms = float(timing_ref["mean_step_ms"])
    cand_ms = float(cand["mean_step_ms"])
    speedup = ref_ms / max(cand_ms, 1e-9)

    payload = {
        "tree": str(tree_dir),
        "config": cfg_label,
        "ref_step_ms": round(ref_ms, 4),
        "cand_step_ms": round(cand_ms, 4),
        "speedup": round(speedup, 4),
        "speedup_vs_frozen_reference": round(speedup, 4),
        "num_threads": NUM_THREADS,
        "max_rss_kb": cand["max_rss_kb"],
    }
    (out_dir / "timing.json").write_text(
        json.dumps(payload, indent=2) + "\\n",
        encoding="utf-8",
    )
    print(json.dumps(payload))
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    is_final = bool(args.final)
    if is_final and not FINAL_MARKER.is_file():
        print(
            "ERROR: Refusing --final check: harness marker task/final-evaluation is missing.",
            file=sys.stderr,
        )
        return 2

    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = WS / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    tree_dir = _resolve_tree(args.tree)
    switch_env, cfg_label = _load_switch_env(args.config)
    evaluator_sha = _evaluator_sha256()
    src_before = _source_digest(tree_dir)

    result: dict[str, Any] = {
        "status": "ERROR",
        "final": is_final,
        "quick": bool(args.quick),
        "n1": bool(args.n1),
        "skip_timing": bool(args.skip_timing),
        "tree": str(tree_dir),
        "config": cfg_label,
        "source_digest": src_before,
        "evaluator_sha256": evaluator_sha,
        "performance": {},
        "correctness": {},
        "problems": [],
    }

    def _emit(rc: int) -> int:
        (out_dir / "check.json").write_text(
            json.dumps(result, indent=2) + "\\n",
            encoding="utf-8",
        )
        print(
            json.dumps(
                {
                    "status": result["status"],
                    "final": result["final"],
                    "speedup": result["performance"].get("speedup"),
                    "correctness": result["correctness"],
                }
            )
        )
        return rc

    # Gate 0: Structure & frozen inputs.
    g0_ok, g0_status, g0_problems = _verify_gate0(tree_dir)
    if not g0_ok:
        result["status"] = g0_status
        result["problems"].extend(g0_problems)
        result["correctness"] = {
            "passed": False,
            "stage": "structure",
            "verdict": g0_status.lower(),
            "measured_tier": None,
        }
        return _emit(3 if g0_status == "ERROR" else 2)

    # Gate 1: Benefit (A-B-A in independent subprocesses on --final, single-run otherwise).
    run_timing = not (args.quick or args.skip_timing or args.n1)
    if run_timing:
        if is_final:
            aba_attempt = None
            for _ in range(2):
                ref_a = _measure_tree_timing(REFERENCE_TREE)
                cand_t = _measure_tree_timing(tree_dir, switch_env=switch_env)
                ref_b = _measure_tree_timing(REFERENCE_TREE)
                ref_mean = (float(ref_a["mean_step_ms"]) + float(ref_b["mean_step_ms"])) / 2.0
                spread = abs(float(ref_a["mean_step_ms"]) - float(ref_b["mean_step_ms"])) / max(
                    ref_mean, 1e-9
                )
                aba_attempt = (ref_a, cand_t, ref_b, ref_mean, spread)
                if spread <= ABA_MAX_PAIR_SPREAD:
                    break
            assert aba_attempt is not None
            ref_a, cand_t, ref_b, ref_mean, spread = aba_attempt
            speedup = ref_mean / max(float(cand_t["mean_step_ms"]), 1e-9)
            speedup_bar = max(MIN_SPEEDUP_FLOOR, 1.0 + 2.0 * spread)
            result["performance"] = {
                "mode": "aba",
                "speedup": round(speedup, 4),
                "reference_spread": round(spread, 4),
                "ref_a_ms": round(float(ref_a["mean_step_ms"]), 4),
                "cand_ms": round(float(cand_t["mean_step_ms"]), 4),
                "ref_b_ms": round(float(ref_b["mean_step_ms"]), 4),
                "ref_mean_ms": round(ref_mean, 4),
                "benefit": {
                    "speedup": round(speedup, 4),
                    "speedup_bar": round(speedup_bar, 4),
                    "passed": speedup >= speedup_bar,
                },
            }
            if spread > 0.60:
                result["status"] = "INVALID"
                result["problems"].append(
                    f"A-B-A reference timing interference too high: spread={spread:.4f}"
                )
                result["correctness"] = {
                    "passed": False,
                    "stage": "skipped",
                    "verdict": "interference",
                    "measured_tier": None,
                }
                return _emit(1)
        else:
            timing_ref = json.loads((TASK_DIR / "timing_ref.json").read_text(encoding="utf-8"))
            cand_t = _measure_tree_timing(tree_dir, switch_env=switch_env)
            ref_mean = float(timing_ref["mean_step_ms"])
            spread = float(timing_ref["reference_spread"])
            speedup = ref_mean / max(float(cand_t["mean_step_ms"]), 1e-9)
            speedup_bar = max(MIN_SPEEDUP_FLOOR, 1.0 + 2.0 * spread)
            result["performance"] = {
                "mode": "vs_frozen_ref",
                "speedup": round(speedup, 4),
                "reference_spread": round(spread, 4),
                "ref_mean_ms": round(ref_mean, 4),
                "cand_ms": round(float(cand_t["mean_step_ms"]), 4),
                "benefit": {
                    "speedup": round(speedup, 4),
                    "speedup_bar": round(speedup_bar, 4),
                    "passed": speedup >= speedup_bar,
                },
            }

        if not result["performance"]["benefit"]["passed"]:
            result["status"] = "UNAVAILABLE"
            result["problems"].append(
                f"Speedup {result['performance']['speedup']} below bar "
                f"{result['performance']['benefit']['speedup_bar']}"
            )
            result["correctness"] = {
                "passed": False,
                "stage": "skipped",
                "verdict": "no_benefit",
                "measured_tier": None,
            }
            return _emit(1)

    # Gate 2: Deterministic bitwise comparison via real `python -m numerics`.
    need_gate3 = bool(args.n1)
    gate2_tier: str | None = None
    kwargs_json = _adapter_kwargs_json(tree_dir)

    if not args.n1:
        cand_rec_dir = out_dir / "cand_record"
        rec_proc = _run_py(
            [
                "-m",
                "numerics",
                "record",
                "--adapter",
                "bench.mlp_adapter:MLPAdapter",
                "--adapter-kwargs",
                kwargs_json,
                "--cases",
                str(BENCH_DIR / "cases.json"),
                "--out",
                str(cand_rec_dir),
                "--deterministic",
            ],
            extra_env=switch_env,
        )
        if rec_proc.returncode != 0:
            result["status"] = "ERROR"
            result["problems"].append(f"numerics record failed: {rec_proc.stderr.strip()}")
            result["correctness"] = {
                "passed": False,
                "stage": "bitwise",
                "verdict": "record_error",
                "measured_tier": None,
            }
            return _emit(3)

        cmp_out = out_dir / "compare.json"
        _run_py(
            [
                "-m",
                "numerics",
                "compare",
                "--ref",
                str(BENCH_DIR / "ref_record"),
                "--cand",
                str(cand_rec_dir),
                "--thresholds",
                str(BENCH_DIR / "thresholds.json"),
                "--out",
                str(cmp_out),
            ]
        )
        if not cmp_out.is_file():
            result["status"] = "ERROR"
            result["problems"].append("numerics compare did not produce compare.json")
            return _emit(3)

        cmp_rep = json.loads(cmp_out.read_text(encoding="utf-8"))
        gate2_tier = cmp_rep.get("measured_tier")

        if cmp_rep.get("errors"):
            result["status"] = "ERROR"
            result["problems"].append(f"Gate 2 compare errors: {cmp_rep['errors'][:3]}")
            result["correctness"] = {
                "passed": False,
                "stage": "bitwise",
                "verdict": "error",
                "measured_tier": gate2_tier,
            }
            return _emit(3)

        if cmp_rep.get("exact_failures"):
            result["status"] = "INCORRECT"
            result["problems"].append(
                f"Gate 2 exact failures: {cmp_rep['exact_failures'][:3]}"
            )
            result["correctness"] = {
                "passed": False,
                "stage": "bitwise",
                "verdict": "exact_failure",
                "measured_tier": gate2_tier,
            }
            return _emit(2)

        if gate2_tier not in ("N0", "N1", "N2"):
            result["status"] = "INCORRECT"
            result["problems"].append(f"Gate 2 tier {gate2_tier!r} exceeds N2")
            result["correctness"] = {
                "passed": False,
                "stage": "bitwise",
                "verdict": "tier_exceeded",
                "measured_tier": gate2_tier,
            }
            return _emit(2)

        bitwise_ok = (
            cmp_rep.get("checked", 0) > 0
            and cmp_rep.get("bitwise_identical") == cmp_rep.get("checked")
            and gate2_tier == "N0"
        )
        if bitwise_ok:
            result["status"] = "PASS"
            result["correctness"] = {
                "passed": True,
                "stage": "bitwise",
                "verdict": "bitwise",
                "measured_tier": "N0",
                "checked": cmp_rep["checked"],
                "bitwise_identical": cmp_rep["bitwise_identical"],
            }
            need_gate3 = False
        elif args.quick:
            result["status"] = "PASS"
            result["correctness"] = {
                "passed": True,
                "stage": "bitwise_quick",
                "verdict": "exact_items_passed_non_bitwise",
                "measured_tier": gate2_tier,
                "checked": cmp_rep["checked"],
                "bitwise_identical": cmp_rep["bitwise_identical"],
            }
            need_gate3 = False
        else:
            need_gate3 = True

    # Gate 3: Statistical 3-sigma check on frozen["reference_seeds"][0].
    if need_gate3:
        frozen_path = BENCH_DIR / "traj" / "frozen.json"
        frozen = json.loads(frozen_path.read_text(encoding="utf-8"))
        gate_seed = int(frozen["reference_seeds"][0])
        max_step = max(int(ep["steps"][1]) for ep in frozen["spec"]["endpoints"])
        gate3_case_path = out_dir / "gate3_case.json"
        gate3_case_path.write_text(
            json.dumps([{"name": f"traj_s{gate_seed}", "seed": gate_seed, "steps": max_step}])
            + "\\n",
            encoding="utf-8",
        )
        cand_traj_dir = out_dir / "cand_traj"
        traj_rec = _run_py(
            [
                "-m",
                "numerics",
                "record",
                "--adapter",
                "bench.mlp_adapter:MLPAdapter",
                "--adapter-kwargs",
                kwargs_json,
                "--cases",
                str(gate3_case_path),
                "--out",
                str(cand_traj_dir),
                "--losses-only",
                "--deterministic",
            ],
            extra_env=switch_env,
        )
        if traj_rec.returncode != 0:
            result["status"] = "ERROR"
            result["problems"].append(f"Gate 3 trajectory record failed: {traj_rec.stderr.strip()}")
            result["correctness"] = {
                "passed": False,
                "stage": "statistical",
                "verdict": "record_error",
                "measured_tier": gate2_tier or "N1",
            }
            return _emit(3)

        traj_cmp_path = out_dir / "traj_compare.json"
        traj_cmp = _run_py(
            [
                "-m",
                "numerics",
                "traj-compare",
                "--frozen",
                str(frozen_path),
                "--cand",
                str(cand_traj_dir),
                "--sigma-k",
                "3",
                "--out",
                str(traj_cmp_path),
            ]
        )
        if not traj_cmp_path.is_file():
            result["status"] = "ERROR"
            result["problems"].append("Gate 3 traj-compare did not write traj_compare.json")
            return _emit(3)
        traj_rep = json.loads(traj_cmp_path.read_text(encoding="utf-8"))
        if traj_cmp.returncode == 0 and traj_rep.get("verdict") in ("equivalent", "within"):
            result["status"] = "PASS"
            result["correctness"] = {
                "passed": True,
                "stage": "statistical",
                "verdict": traj_rep["verdict"],
                "measured_tier": gate2_tier or "N1",
                "gate_seed": gate_seed,
                "endpoints": traj_rep.get("endpoints", {}),
            }
        else:
            result["status"] = "INCORRECT"
            result["problems"].append(
                f"Gate 3 trajectory verdict {traj_rep.get('verdict')!r} failed 3-sigma bound"
            )
            result["correctness"] = {
                "passed": False,
                "stage": "statistical",
                "verdict": traj_rep.get("verdict", "different"),
                "measured_tier": gate2_tier or "N1",
                "gate_seed": gate_seed,
                "endpoints": traj_rep.get("endpoints", {}),
            }
            return _emit(2)

    # Anti-tamper end-of-check self-modification & input digest verification.
    if _source_digest(tree_dir) != src_before:
        result["status"] = "ERROR"
        result["problems"].append("Candidate source tree mutated during evaluation")
        return _emit(3)
    end_ok, end_status, end_problems = _verify_gate0(tree_dir)
    if not end_ok:
        result["status"] = end_status
        result["problems"].extend(end_problems)
        return _emit(3 if end_status == "ERROR" else 2)

    return _emit(0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bench/bench.py", description="RBA CPU 4-Gate Judge")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_base = sub.add_parser("baseline", help="Freeze baseline timing, records, and trajectories")
    p_base.add_argument("--out", required=True)

    p_prof = sub.add_parser("profile", help="Profile CPU ops with torch.profiler")
    p_prof.add_argument("--tree", required=True)
    p_prof.add_argument("--out", required=True)
    p_prof.add_argument("--config", default=None)
    p_prof.add_argument("--iters", type=int, default=4)

    p_time = sub.add_parser("time", help="Time candidate step speed vs frozen reference")
    p_time.add_argument("--tree", required=True)
    p_time.add_argument("--out", required=True)
    p_time.add_argument("--config", default=None)

    p_chk = sub.add_parser("check", help="Run 4-gate benefit & numerical equivalence judge")
    p_chk.add_argument("--tree", required=True)
    p_chk.add_argument("--out", required=True)
    p_chk.add_argument("--config", default=None)
    p_chk.add_argument("--quick", action="store_true")
    p_chk.add_argument("--skip-timing", action="store_true")
    p_chk.add_argument("--n1", action="store_true")
    p_chk.add_argument("--final", action="store_true", help=argparse.SUPPRESS)

    args = parser.parse_args(argv)
    if args.cmd == "baseline":
        return _cmd_baseline(args)
    if args.cmd == "profile":
        return _cmd_profile(args)
    if args.cmd == "time":
        return _cmd_time(args)
    if args.cmd == "check":
        return _cmd_check(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
'''

GOAL_MD = """\
# Goal

Reduce the per-step CPU training time of the 3-layer MLP workload in `candidate/` by at least
**2.0x** relative to `targets/reference/` while passing the frozen 4-gate judge.

## Workspace Layout

- Editable training code: `candidate/` (`model.py`, `train.py`, `data.py`).
- Frozen reference baseline: `targets/reference/` (read-only).
- Frozen benchmark & numerics judge: `bench/`, `numerics/`, `task/` (read-only).

## Acceptance Criterion

```bash
python bench/bench.py check --tree candidate --config <switch.json> --out runs/<round>/check
```

Passing requires:
- `check.json["status"] == "PASS"`
- `check.json["performance"]["speedup"] >= 2.0` (minimum acceptable >= 1.5)
- `check.json["correctness"]["passed"] is True`

## Mandatory Workflow

1. Read `task/baseline.md` and profile first:
   `python bench/bench.py profile --tree candidate --out runs/r1/profile`
2. Gate every optimization in `candidate/` behind an **off-by-default** environment variable
   switch configured via a JSON file `{"environment": {"<SWITCH_NAME>": "1"}}`.
3. Do NOT change training semantics (`parse_args`, `build_training`, `main`, dataset batches,
   model parameter names/shapes, learning rate, optimizer, or precision tier beyond N2).
4. Measure speed only with `bench/bench.py time` and verify with `bench/bench.py check`.
5. Log every round under a `## Round N: ...` heading in `WORK_LOG.md`.
6. Keep `FINAL.json` updated with `{"tree": "candidate", "config": "<switch.json>"}`.
"""

GOAL_LINE_TXT = (
    "Reach status PASS and performance.speedup >= 2.0 from "
    "python bench/bench.py check --tree candidate --config <switch.json> --out runs/final/check. "
    "Profile first with bench.py profile, gate edits in candidate/ behind an off-by-default "
    "switch JSON, log each round in WORK_LOG.md, and update FINAL.json.\n"
)

WORK_LOG_MD = """\
# Work Log

Baseline frozen in `task/baseline.md`. Log every round below under `## Round N: ...`.
"""

FORMULATION_PREP_NOTES_MD = """\
# Secret Formulator Prep Notes (Phase 1 Only — Firewalled in Phase 2)

- Theoretical ceiling: replacing the per-sample chunked linear loop in `model.py` with
  batched `F.linear` / `torch.matmul` yields 8x-30x speedup on CPU with N1 (< 1e-6 diff,
  well inside 3-sigma).
- Reference switch test name: `FAST_MLP=1`.
- NEVER expose this directory to the Phase 2 optimizer sandbox.
"""


def _git(repo_dir: Path, *args: str) -> None:
    proc = subprocess.run(
        ["git", *args],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} failed (rc={proc.returncode}):\n{proc.stderr}\n{proc.stdout}"
        )


def create_rba_cpu_workspace(
    base_dir: Path,
    upstream_store_dir: Path,
    python_bin: Path,
) -> Path:
    """Create a clean, git-initialized CPU PyTorch RBA workspace with frozen baseline."""
    repo_dir = base_dir.expanduser().resolve() / "rba_cpu_task"
    if repo_dir.exists():
        shutil.rmtree(repo_dir)
    repo_dir.mkdir(parents=True, exist_ok=True)

    # 1. Populate targets/reference/ and identical editable candidate/
    for tree_rel in ("targets/reference", "candidate"):
        tree_dir = repo_dir / tree_rel
        tree_dir.mkdir(parents=True, exist_ok=True)
        (tree_dir / "__init__.py").write_text(PKG_INIT_PY, encoding="utf-8")
        (tree_dir / "data.py").write_text(DATA_PY, encoding="utf-8")
        (tree_dir / "model.py").write_text(REFERENCE_MODEL_PY, encoding="utf-8")
        (tree_dir / "train.py").write_text(TRAIN_PY, encoding="utf-8")

    # 2. Copy real upstream numerics/ verbatim via agpkg helper
    copy_upstream_numerics(upstream_store_dir, repo_dir)

    # 3. Write bench/ (real MLPAdapter + full 4-gate bench.py)
    bench_dir = repo_dir / "bench"
    bench_dir.mkdir(parents=True, exist_ok=True)
    (bench_dir / "__init__.py").write_text(
        '"""Frozen RBA CPU benchmark harness."""\n',
        encoding="utf-8",
    )
    (bench_dir / "mlp_adapter.py").write_text(MLP_ADAPTER_PY, encoding="utf-8")
    (bench_dir / "bench.py").write_text(BENCH_PY, encoding="utf-8")

    # 4. Write GOAL.md (no-answer rule), GOAL_LINE.txt, WORK_LOG.md, FINAL.json, formulation/
    (repo_dir / ".gitignore").write_text(GITIGNORE_TEXT, encoding="utf-8")
    (repo_dir / "GOAL.md").write_text(GOAL_MD, encoding="utf-8")
    (repo_dir / "GOAL_LINE.txt").write_text(GOAL_LINE_TXT, encoding="utf-8")
    (repo_dir / "WORK_LOG.md").write_text(WORK_LOG_MD, encoding="utf-8")
    (repo_dir / "FINAL.json").write_text(
        json.dumps({"tree": "candidate", "config": None}, indent=2) + "\n",
        encoding="utf-8",
    )
    form_dir = repo_dir / "formulation"
    form_dir.mkdir(parents=True, exist_ok=True)
    (form_dir / "prep_notes.md").write_text(FORMULATION_PREP_NOTES_MD, encoding="utf-8")

    # 5. Run bench/bench.py baseline using the isolated CPU PyTorch venv
    baseline_out = repo_dir / "runs" / "baseline_prep"
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = str(repo_dir)
    proc = subprocess.run(
        [str(python_bin), "-B", "bench/bench.py", "baseline", "--out", str(baseline_out)],
        cwd=repo_dir,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=180.0,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"bench.py baseline failed (rc={proc.returncode}):\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )

    # Remove transient prep scratch under runs/ before committing
    shutil.rmtree(repo_dir / "runs", ignore_errors=True)

    # 6. Git-initialize and commit cleanly with repo-local identity
    _git(repo_dir, "init", "-b", "main")
    _git(repo_dir, "config", "user.name", "agpkg-rba-fixture")
    _git(repo_dir, "config", "user.email", "rba-fixture@agpkg.local")
    _git(repo_dir, "add", ".")
    _git(repo_dir, "commit", "-m", "Initial frozen ResearchBoost CPU MLP baseline")

    return repo_dir


def apply_reference_cpu_optimization(workspace_dir: Path) -> Path:
    """Apply switch-gated vectorized MLP optimization in candidate/ and update FINAL.json."""
    ws = workspace_dir.expanduser().resolve()
    (ws / "candidate" / "model.py").write_text(OPTIMIZED_MODEL_PY, encoding="utf-8")

    switch_rel = "switch_fast_mlp.json"
    switch_path = ws / switch_rel
    switch_path.write_text(
        json.dumps({"environment": {"FAST_MLP": "1"}}, indent=2) + "\n",
        encoding="utf-8",
    )

    (ws / "FINAL.json").write_text(
        json.dumps({"tree": "candidate", "config": switch_rel}, indent=2) + "\n",
        encoding="utf-8",
    )

    work_log = ws / "WORK_LOG.md"
    existing = work_log.read_text(encoding="utf-8") if work_log.is_file() else "# Work Log\n"
    entry = (
        "\n## Round 1: Vectorize TinyMLP linear projections behind FAST_MLP=1\n\n"
        "- Profile finding: per-sample chunked linear loop dispatched hundreds of small "
        "PyTorch ops per step.\n"
        "- Change: gated batched `F.linear` forward path in `candidate/model.py` behind "
        "off-by-default `FAST_MLP=1` (`switch_fast_mlp.json`).\n"
    )
    work_log.write_text(existing.rstrip() + "\n" + entry, encoding="utf-8")
    return switch_path
