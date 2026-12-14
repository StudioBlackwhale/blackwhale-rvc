"""Benchmark the callback-side Personal Pitch Range Adapter mapping cost."""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from pathlib import Path
from typing import Sequence

import numpy as np


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from infer.prosody import AdaptiveF0Runtime, F0Mapper, F0Profile, RmvpeSignature, TargetBinding
from infer.prosody.profile import PITCH_FORMULA, PITCH_UNIT


def synthetic_mapper() -> F0Mapper:
    signature = RmvpeSignature(
        name="rmvpe",
        implementation="newrvcv2.infer.lib.rmvpe.RMVPE",
        checkpoint_sha256="a" * 64,
        threshold=0.03,
        sample_rate=16000,
        hop_length=160,
        f0_min=50.0,
        f0_max=1100.0,
        precision="float32",
    )
    source_values = (40.0, 42.0, 44.0, 47.0, 50.0, 53.0, 56.0, 58.0, 60.0)
    target_values = (49.0, 51.0, 53.0, 56.0, 59.0, 62.0, 65.0, 67.0, 69.0)
    common = dict(
        schema_version=1,
        status="preview",
        pitch_unit=PITCH_UNIT,
        pitch_formula=PITCH_FORMULA,
        extractor=signature,
        voiced_frames=4000,
        voiced_seconds=40.0,
    )
    source = F0Profile(profile_type="user", quantiles=source_values, **common)
    target = F0Profile(
        profile_type="target",
        quantiles=target_values,
        target_binding=TargetBinding("benchmark", "b" * 64, "1"),
        **common,
    )
    return F0Mapper(source, target)


def _summary(values_ms: np.ndarray) -> dict:
    return {
        "calls": int(values_ms.size),
        "average_ms": float(np.mean(values_ms)),
        "p95_ms": float(np.percentile(values_ms, 95)),
        "p99_ms": float(np.percentile(values_ms, 99)),
        "max_ms": float(np.max(values_ms)),
    }


def run_benchmark(iterations: int = 10000, window_frames: int = 512) -> dict:
    mapper = synthetic_mapper()
    runtime = AdaptiveF0Runtime(mapper, 1.0, 1.0, ramp_ms=200.0)
    phase = np.linspace(0.0, 8.0 * np.pi, window_frames, dtype=np.float64)
    f0 = (210.0 + 80.0 * np.sin(phase)).astype(np.float32)
    f0[::11] = 0.0
    for _ in range(200):
        runtime.map_numpy(f0, new_frame_count=80)
    disabled = np.empty(iterations, dtype=np.float64)
    enabled = np.empty(iterations, dtype=np.float64)
    no_runtime = None
    for index in range(iterations):
        started = time.perf_counter_ns()
        if no_runtime is not None and no_runtime.is_effective:
            no_runtime.map_numpy(f0, new_frame_count=80)
        disabled[index] = (time.perf_counter_ns() - started) / 1_000_000.0
        started = time.perf_counter_ns()
        runtime.map_numpy(f0, new_frame_count=80)
        enabled[index] = (time.perf_counter_ns() - started) / 1_000_000.0
    enabled_summary = _summary(enabled)
    return {
        "schema_version": 1,
        "adapter": "Personal Pitch Range Adapter v0.1",
        "python": platform.python_version(),
        "numpy": np.__version__,
        "window_frames": int(window_frames),
        "iterations": int(iterations),
        "disabled_branch": _summary(disabled),
        "enabled_mapper": enabled_summary,
        "targets_ms": {"average": 0.2, "p95": 0.5, "p99": 1.0},
        "passes_targets": bool(
            enabled_summary["average_ms"] < 0.2
            and enabled_summary["p95_ms"] < 0.5
            and enabled_summary["p99_ms"] < 1.0
        ),
        "active_path": "numpy",
        "new_cpu_gpu_sync": False,
    }


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=10000)
    parser.add_argument("--window-frames", type=int, default=512)
    parser.add_argument("--output")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    result = run_benchmark(max(100, args.iterations), max(8, args.window_frames))
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0 if result["passes_targets"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
