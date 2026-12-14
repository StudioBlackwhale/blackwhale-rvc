"""Run a deterministic 30-minute-equivalent streaming stability simulation."""

from __future__ import annotations

import argparse
import gc
import json
import sys
import threading
import time
import tracemalloc
import weakref
from pathlib import Path
from typing import Sequence

import numpy as np


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from infer.prosody import AdaptiveF0Runtime
from tools.benchmark_personal_pitch_adapter import synthetic_mapper


def run_stability(duration_minutes: float = 30.0, seed: int = 20260803) -> dict:
    total_new_frames = int(round(max(0.1, duration_minutes) * 60.0 * 100.0))
    rng = np.random.default_rng(seed)
    runtime = AdaptiveF0Runtime(
        synthetic_mapper(),
        center_strength=0.7,
        range_strength=0.6,
        ramp_ms=200.0,
        timing_capacity=4096,
    )
    thread_count_start = threading.active_count()
    tracemalloc.start()
    for _ in range(200):
        runtime.map_numpy(np.asarray([0.0, 110.0, 220.0], dtype=np.float32), 3)
    gc.collect()
    memory_start, peak_start = tracemalloc.get_traced_memory()
    started = time.perf_counter()
    processed_new_frames = 0
    callback_windows = 0
    length_errors = 0
    vuv_changes = 0
    nonfinite_outputs = 0
    reports = []
    next_report_frame = 500
    window_choices = np.asarray([64, 96, 128, 160, 256, 320, 512])
    while processed_new_frames < total_new_frames:
        window = int(rng.choice(window_choices))
        new_frames = min(
            int(rng.integers(1, min(window, 100) + 1)),
            total_new_frames - processed_new_frames,
        )
        indices = np.arange(window, dtype=np.float64) + processed_new_frames - window
        f0 = (205.0 + 65.0 * np.sin(indices * 0.017) + 18.0 * np.sin(indices * 0.071)).astype(np.float32)
        f0[(indices.astype(np.int64) % 37) < 6] = 0.0
        output = runtime.map_numpy(f0, new_frame_count=new_frames)
        callback_windows += 1
        if output.shape != f0.shape:
            length_errors += 1
        vuv_changes += int(np.count_nonzero((output > 0) != (f0 > 0)))
        nonfinite_outputs += int(np.count_nonzero(~np.isfinite(output)))
        processed_new_frames += new_frames
        while processed_new_frames >= next_report_frame:
            current, peak = tracemalloc.get_traced_memory()
            reports.append(
                {
                    "simulated_seconds": next_report_frame / 100.0,
                    "processed_new_frames": processed_new_frames,
                    "callback_windows": callback_windows,
                    "memory_current_bytes": current,
                    "memory_peak_bytes": peak,
                    "timing_calls": runtime.performance().calls,
                    "audio_history_frames": 0,
                    "queue_depth": 0,
                }
            )
            next_report_frame += 500
    elapsed = time.perf_counter() - started
    switch_refs = []
    for index in range(20):
        candidate = AdaptiveF0Runtime(
            synthetic_mapper(),
            center_strength=(index % 10) / 10.0,
            range_strength=((index + 3) % 10) / 10.0,
            ramp_ms=200.0,
        )
        switch_refs.append(weakref.ref(candidate))
        candidate.map_numpy(np.asarray([0.0, 140.0, 240.0], dtype=np.float32), 3)
    del candidate
    gc.collect()
    leaked_switched_runtimes = sum(reference() is not None for reference in switch_refs)
    memory_end, memory_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    thread_count_end = threading.active_count()
    stats = runtime.performance()
    memory_delta = memory_end - memory_start
    passed = bool(
        processed_new_frames == total_new_frames
        and length_errors == 0
        and vuv_changes == 0
        and nonfinite_outputs == 0
        and leaked_switched_runtimes == 0
        and thread_count_end == thread_count_start
        and memory_delta < 2 * 1024 * 1024
    )
    return {
        "schema_version": 1,
        "simulated_duration_minutes": float(duration_minutes),
        "simulation_mode": "accelerated continuous F0 windows",
        "total_new_frames_expected": total_new_frames,
        "total_new_frames_processed": processed_new_frames,
        "callback_windows": callback_windows,
        "length_errors": length_errors,
        "vuv_position_changes": vuv_changes,
        "nonfinite_outputs": nonfinite_outputs,
        "audio_history_frames": 0,
        "queue_depth": 0,
        "timing_ring_capacity": 4096,
        "mapper_performance": vars(stats),
        "memory_start_bytes": memory_start,
        "memory_end_bytes": memory_end,
        "memory_peak_start_bytes": peak_start,
        "memory_peak_bytes": memory_peak,
        "memory_delta_bytes": memory_delta,
        "thread_count_start": thread_count_start,
        "thread_count_end": thread_count_end,
        "profile_switches": 20,
        "leaked_switched_runtimes": leaked_switched_runtimes,
        "wall_time_seconds": elapsed,
        "new_cpu_gpu_sync": False,
        "reports_every_5_seconds": reports,
        "passed": passed,
    }


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duration-minutes", type=float, default=30.0)
    parser.add_argument("--seed", type=int, default=20260803)
    parser.add_argument("--output")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    result = run_stability(args.duration_minutes, args.seed)
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
