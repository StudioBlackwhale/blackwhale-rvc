"""Benchmark the real RMVPE F0 phase with the pitch adapter off and on."""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from pathlib import Path
from typing import Callable, Sequence

import numpy as np


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from infer.lib.rtrvc import RVC
from infer.lib.rmvpe import RMVPE
from infer.prosody import AdaptiveF0Runtime
from tools.benchmark_personal_pitch_adapter import synthetic_mapper


def _summary(values_ms: list[float]) -> dict:
    values = np.asarray(values_ms, dtype=np.float64)
    return {
        "calls": int(values.size),
        "average_ms": float(np.mean(values)),
        "p95_ms": float(np.percentile(values, 95)),
        "p99_ms": float(np.percentile(values, 99)),
        "max_ms": float(np.max(values)),
    }


def _synchronize(torch, device: str) -> None:
    if device.startswith("cuda"):
        torch.cuda.synchronize(device)


def _measure(
    torch,
    device: str,
    function: Callable[[], object],
) -> float:
    _synchronize(torch, device)
    started = time.perf_counter_ns()
    function()
    _synchronize(torch, device)
    return (time.perf_counter_ns() - started) / 1_000_000.0


def _legacy_equivalent(rvc: RVC, audio: np.ndarray, pitch_key: float):
    f0 = rvc.model_rmvpe.infer_from_audio(audio, thred=0.03)
    f0 *= pow(2, pitch_key / 12.0)
    return rvc.get_f0_post(f0)


def run_benchmark(iterations: int = 30, frame_samples: int = 15200) -> dict:
    import torch

    device = "cuda:0" if torch.cuda.is_available() else "cpu"
    is_half = device.startswith("cuda")
    checkpoint = PROJECT_ROOT / "assets" / "rmvpe" / "rmvpe.pt"
    if not checkpoint.is_file():
        raise FileNotFoundError(f"RMVPE checkpoint not found: {checkpoint}")

    phase = np.arange(frame_samples, dtype=np.float64) / 16000.0
    audio = (
        0.16 * np.sin(2.0 * np.pi * 185.0 * phase)
        + 0.05 * np.sin(2.0 * np.pi * 370.0 * phase)
    ).astype(np.float32)
    rvc = object.__new__(RVC)
    rvc.device = device
    rvc.f0_min = 50.0
    rvc.f0_max = 1100.0
    rvc.f0_mel_min = 1127.0 * np.log(1.0 + rvc.f0_min / 700.0)
    rvc.f0_mel_max = 1127.0 * np.log(1.0 + rvc.f0_max / 700.0)
    rvc.f0_up_key = 0.0
    rvc.formant_shift = 0.0
    rvc.adaptive_f0_last_error = None
    rvc.model_rmvpe = RMVPE(
        str(checkpoint),
        is_half=is_half,
        device=device,
        use_jit=False,
    )
    runtime = AdaptiveF0Runtime(
        synthetic_mapper(),
        center_strength=1.0,
        range_strength=1.0,
        ramp_ms=200.0,
    )

    rvc.adaptive_f0_runtime = None
    for _ in range(5):
        RVC.get_f0_rmvpe(rvc, audio, 0.0, new_frame_count=80)
    rvc.adaptive_f0_runtime = runtime
    for _ in range(5):
        RVC.get_f0_rmvpe(rvc, audio, 0.0, new_frame_count=80)
    _synchronize(torch, device)

    memory_before = None
    reserved_before = None
    if device.startswith("cuda"):
        memory_before = int(torch.cuda.memory_allocated(device))
        reserved_before = int(torch.cuda.memory_reserved(device))

    timings = {
        "pre_change_equivalent": [],
        "post_change_disabled": [],
        "post_change_enabled": [],
    }
    for _ in range(max(3, int(iterations))):
        rvc.adaptive_f0_runtime = None
        timings["pre_change_equivalent"].append(
            _measure(torch, device, lambda: _legacy_equivalent(rvc, audio, 0.0))
        )
        timings["post_change_disabled"].append(
            _measure(
                torch,
                device,
                lambda: RVC.get_f0_rmvpe(rvc, audio, 0.0, new_frame_count=80),
            )
        )
        rvc.adaptive_f0_runtime = runtime
        timings["post_change_enabled"].append(
            _measure(
                torch,
                device,
                lambda: RVC.get_f0_rmvpe(rvc, audio, 0.0, new_frame_count=80),
            )
        )

    memory_after = None
    reserved_after = None
    if device.startswith("cuda"):
        memory_after = int(torch.cuda.memory_allocated(device))
        reserved_after = int(torch.cuda.memory_reserved(device))
    summaries = {name: _summary(values) for name, values in timings.items()}
    return {
        "schema_version": 1,
        "measurement_type": "real RMVPE F0 phase A/B",
        "python": platform.python_version(),
        "numpy": np.__version__,
        "torch": torch.__version__,
        "device": device,
        "precision": "float16" if is_half else "float32",
        "rmvpe_checkpoint": str(checkpoint.resolve()),
        "frame_samples_16k": int(frame_samples),
        "frame_duration_ms": 1000.0 * frame_samples / 16000.0,
        "iterations_per_variant": max(3, int(iterations)),
        "timings": summaries,
        "enabled_minus_disabled_average_ms": (
            summaries["post_change_enabled"]["average_ms"]
            - summaries["post_change_disabled"]["average_ms"]
        ),
        "disabled_minus_pre_change_average_ms": (
            summaries["post_change_disabled"]["average_ms"]
            - summaries["pre_change_equivalent"]["average_ms"]
        ),
        "cuda_memory_allocated_before": memory_before,
        "cuda_memory_allocated_after": memory_after,
        "cuda_memory_allocated_delta": (
            memory_after - memory_before if memory_before is not None else None
        ),
        "cuda_memory_reserved_before": reserved_before,
        "cuda_memory_reserved_after": reserved_after,
        "cuda_memory_reserved_delta": (
            reserved_after - reserved_before if reserved_before is not None else None
        ),
        "benchmark_uses_cuda_synchronize": device.startswith("cuda"),
        "production_adds_cuda_synchronize": False,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=30)
    parser.add_argument("--frame-samples", type=int, default=15200)
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    result = run_benchmark(args.iterations, max(160, args.frame_samples))
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
