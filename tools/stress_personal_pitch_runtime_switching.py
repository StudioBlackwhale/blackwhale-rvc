"""Stress atomic Personal Pitch Runtime swaps without opening an audio device."""

from __future__ import annotations

import argparse
import copy
import gc
import json
import logging
import sys
import tempfile
import threading
import time
import tracemalloc
import weakref
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

import numpy as np


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from infer.prosody.profile import (
    F0Profile,
    PITCH_FORMULA,
    PITCH_UNIT,
    RmvpeSignature,
    TargetBinding,
    save_f0_profile,
    sha256_file,
)
from rvc_ui_layout_prototype import realtime_backend


QUANTILES = (38.0, 40.0, 43.0, 47.0, 51.0, 55.0, 58.0, 60.0, 62.0)


class _RvcOwner:
    def __init__(self):
        self.adaptive_f0_runtime = None
        self.adaptive_f0_last_error = None
        self.runtime_change_count = 0
        self.runtime_references = weakref.WeakSet()

    def change_adaptive_f0_runtime(self, runtime, residual_pitch):
        del residual_pitch
        self.adaptive_f0_runtime = runtime
        self.runtime_change_count += 1
        if runtime is not None:
            self.runtime_references.add(runtime)

    def change_adaptive_residual_pitch(self, residual_pitch):
        del residual_pitch

    def change_key(self, value):
        del value

    def change_formant(self, value):
        del value

    def change_index_rate(self, value):
        del value


def _signature(checkpoint: Path, *, precision: str = "float32") -> RmvpeSignature:
    return RmvpeSignature(
        name="rmvpe",
        implementation="newrvcv2.infer.lib.rmvpe.RMVPE",
        checkpoint_sha256=sha256_file(checkpoint),
        threshold=0.03,
        sample_rate=16000,
        hop_length=160,
        f0_min=50.0,
        f0_max=1100.0,
        precision=precision,
    )


def _write_pair(
    root: Path,
    name: str,
    model: Path,
    signature: RmvpeSignature,
    offset: float,
):
    user = F0Profile(
        schema_version=1,
        profile_type="user",
        status="preview",
        pitch_unit=PITCH_UNIT,
        pitch_formula=PITCH_FORMULA,
        extractor=signature,
        voiced_frames=4000,
        voiced_seconds=40.0,
        quantiles=tuple(value + offset for value in QUANTILES),
    )
    target = F0Profile(
        schema_version=1,
        profile_type="target",
        status="preview",
        pitch_unit=PITCH_UNIT,
        pitch_formula=PITCH_FORMULA,
        extractor=signature,
        voiced_frames=4000,
        voiced_seconds=40.0,
        quantiles=tuple(value + offset + 6.0 for value in QUANTILES),
        target_binding=TargetBinding(
            model_id=model.stem,
            model_sha256=sha256_file(model),
            profile_revision="stress-fixture",
        ),
    )
    user_path = root / "profiles" / f"{name}_user.json"
    target_path = root / "profiles" / f"{name}_target.json"
    save_f0_profile(user_path, user)
    save_f0_profile(target_path, target)
    return user_path, target_path


def _state(model: Path, **overrides):
    state = {
        "model_path": str(model),
        "index_path": "",
        "audio_host": "phase1.1 stress host",
        "audio_input": "phase1.1 stress input",
        "audio_output": "phase1.1 stress output",
        "sample_rate": 48000,
        "algorithm": "rmvpe",
        "parameters": {
            "ノイズゲート": -60,
            "ピッチ": 0,
            "音色": 0.0,
            "Index使用率": 0.0,
            "音量バランス": 1.0,
            "サンプリング長さ": 0.8,
            "プロセス数": 4,
            "フェードイン/アウト": 0.12,
            "追加推論時間": 2.5,
        },
        "adaptive_f0_enabled": False,
        "adaptive_f0_user_profile": "",
        "adaptive_f0_target_profile": "",
        "adaptive_f0_center_strength": 0.6,
        "adaptive_f0_range_strength": 0.6,
        "adaptive_f0_residual_pitch": 0.0,
    }
    state.update(overrides)
    return state


def run_stress(
    iterations: int = 1000,
    output_path: Optional[Path] = None,
) -> dict:
    """Run mapper calls concurrently with profile/control swaps."""

    iterations = max(1, int(iterations))
    exceptions = []
    partial_runtime_reads = 0
    mapper_calls = 0
    lock_contention = 0
    invalid_fallbacks = 0
    memory_samples = []
    created_runtimes = weakref.WeakSet()
    runtime_instances_created = 0
    audio_stream_factory_calls = 0

    with tempfile.TemporaryDirectory(prefix="newrvc_phase11_stress_") as folder:
        root = Path(folder)
        checkpoint = root / "assets" / "rmvpe" / "rmvpe.pt"
        checkpoint.parent.mkdir(parents=True)
        checkpoint.write_bytes(b"phase 1.1 rmvpe stress fixture")
        model_a = root / "voice_a.pth"
        model_b = root / "voice_b.pth"
        model_a.write_bytes(b"voice model a fixture")
        model_b.write_bytes(b"voice model b fixture")
        valid_signature = _signature(checkpoint)
        mismatch_signature = _signature(checkpoint, precision="float16")
        user_a, target_a = _write_pair(
            root, "a", model_a, valid_signature, offset=0.0
        )
        user_b, target_b = _write_pair(
            root, "b", model_b, valid_signature, offset=2.0
        )
        mismatch_user, _ = _write_pair(
            root, "mismatch", model_a, mismatch_signature, offset=1.0
        )
        corrupt_profile = root / "profiles" / "corrupt.json"
        corrupt_profile.write_text("{not valid json", encoding="utf-8")

        engine = realtime_backend.HeadlessRealtimeEngine()
        engine.config = SimpleNamespace(is_half=False)
        engine._running = True
        stream_sentinel = object()
        engine.stream = stream_sentinel
        engine.settings = realtime_backend.RealtimeSettings.from_state(
            _state(model_a)
        )
        engine.rvc = _RvcOwner()

        original_project_root = realtime_backend.PROJECT_ROOT
        original_build = engine._build_adaptive_f0_runtime
        original_sounddevice = realtime_backend.sd
        original_log_level = realtime_backend._logger.level

        def forbidden_stream_factory(*args, **kwargs):
            nonlocal audio_stream_factory_calls
            audio_stream_factory_calls += 1
            raise AssertionError("runtime controls must not open an audio stream")

        def tracked_build(settings):
            nonlocal runtime_instances_created
            runtime = original_build(settings)
            if runtime is not None:
                runtime_instances_created += 1
                created_runtimes.add(runtime)
            return runtime

        realtime_backend.PROJECT_ROOT = root
        realtime_backend.sd = SimpleNamespace(Stream=forbidden_stream_factory)
        realtime_backend._logger.setLevel(logging.CRITICAL)
        engine._build_adaptive_f0_runtime = tracked_build

        stop_event = threading.Event()
        source = 440.0 * np.exp2(
            (np.linspace(42.0, 62.0, 96, dtype=np.float64) - 69.0) / 12.0
        )
        source[::13] = 0.0

        def process_loop():
            nonlocal mapper_calls, partial_runtime_reads, lock_contention
            while not stop_event.is_set():
                if not engine.processing_lock.acquire(blocking=False):
                    lock_contention += 1
                    time.sleep(0)
                    continue
                try:
                    runtime = engine.rvc.adaptive_f0_runtime
                    if runtime is not None:
                        if not hasattr(runtime, "mapper") or not hasattr(
                            runtime, "map_numpy"
                        ):
                            partial_runtime_reads += 1
                        else:
                            mapped = runtime.map_numpy(source, new_frame_count=32)
                            if mapped.shape != source.shape or not np.all(
                                np.isfinite(mapped)
                            ):
                                partial_runtime_reads += 1
                            mapper_calls += 1
                except Exception as exc:
                    exceptions.append(f"processor: {type(exc).__name__}: {exc}")
                finally:
                    engine.processing_lock.release()
                time.sleep(0.001)

        def settings_for(index: int):
            mode = index % 10
            common = {
                "adaptive_f0_center_strength": (0.3, 0.6, 1.0)[index % 3],
                "adaptive_f0_range_strength": (1.0, 0.6, 0.3)[index % 3],
                "adaptive_f0_residual_pitch": (-2.0, 0.0, 2.0)[index % 3],
            }
            if mode == 0:
                return _state(model_a, **common)
            if mode in {1, 2, 3}:
                return _state(
                    model_a,
                    adaptive_f0_enabled=True,
                    adaptive_f0_user_profile=str(user_a),
                    adaptive_f0_target_profile=str(target_a),
                    **common,
                )
            if mode == 4:
                return _state(
                    model_b,
                    adaptive_f0_enabled=True,
                    adaptive_f0_user_profile=str(user_b),
                    adaptive_f0_target_profile=str(target_b),
                    **common,
                )
            if mode == 5:
                return _state(
                    model_a,
                    adaptive_f0_enabled=True,
                    adaptive_f0_user_profile=str(corrupt_profile),
                    adaptive_f0_target_profile=str(target_a),
                    **common,
                )
            if mode == 6:
                return _state(
                    model_a,
                    adaptive_f0_enabled=True,
                    adaptive_f0_user_profile=str(mismatch_user),
                    adaptive_f0_target_profile=str(target_a),
                    **common,
                )
            if mode == 7:
                return _state(
                    model_b,
                    adaptive_f0_enabled=True,
                    adaptive_f0_user_profile=str(user_a),
                    adaptive_f0_target_profile=str(target_a),
                    **common,
                )
            if mode == 8:
                return _state(
                    model_a,
                    adaptive_f0_enabled=True,
                    adaptive_f0_user_profile=str(user_a),
                    adaptive_f0_target_profile=str(target_a),
                    **common,
                )
            return _state(
                model_b,
                adaptive_f0_enabled=True,
                adaptive_f0_user_profile=str(user_b),
                adaptive_f0_target_profile=str(target_b),
                **common,
            )

        baseline_threads = len(threading.enumerate())
        processor = threading.Thread(
            target=process_loop,
            name="phase1.1-runtime-reader",
            daemon=True,
        )

        try:
            warmup = realtime_backend.RealtimeSettings.from_state(
                _state(
                    model_a,
                    adaptive_f0_enabled=True,
                    adaptive_f0_user_profile=str(user_a),
                    adaptive_f0_target_profile=str(target_a),
                )
            )
            engine.update_settings(warmup)
            engine.update_settings(
                realtime_backend.RealtimeSettings.from_state(_state(model_a))
            )
            gc.collect()
            tracemalloc.start()
            memory_start, _ = tracemalloc.get_traced_memory()
            processor.start()

            for index in range(iterations):
                settings = realtime_backend.RealtimeSettings.from_state(
                    settings_for(index)
                )
                requested_enabled = settings.adaptive_f0_enabled
                try:
                    engine.update_settings(settings)
                except Exception as exc:
                    exceptions.append(
                        f"control[{index}]: {type(exc).__name__}: {exc}"
                    )
                if requested_enabled and not settings.adaptive_f0_enabled:
                    invalid_fallbacks += 1
                    if engine.rvc.adaptive_f0_runtime is not None:
                        partial_runtime_reads += 1
                if (index + 1) % 100 == 0:
                    gc.collect()
                    current, peak = tracemalloc.get_traced_memory()
                    memory_samples.append(
                        {
                            "iteration": index + 1,
                            "current_bytes": int(current),
                            "peak_bytes": int(peak),
                        }
                    )

            disabled = realtime_backend.RealtimeSettings.from_state(_state(model_a))
            engine.update_settings(disabled)
        finally:
            stop_event.set()
            processor.join(timeout=10.0)
            if processor.is_alive():
                exceptions.append("processor thread did not stop within 10 seconds")
            engine.rvc.adaptive_f0_runtime = None
            gc.collect()
            memory_end, memory_peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            realtime_backend.PROJECT_ROOT = original_project_root
            realtime_backend.sd = original_sounddevice
            realtime_backend._logger.setLevel(original_log_level)

        threads_after = len(threading.enumerate())
        alive_refs = len(created_runtimes)
        memory_growth = int(memory_end - memory_start)
        memory_limit = 2 * 1024 * 1024
        passed = (
            not exceptions
            and partial_runtime_reads == 0
            and not processor.is_alive()
            and alive_refs == 0
            and threads_after == baseline_threads
            and audio_stream_factory_calls == 0
            and engine.stream is stream_sentinel
            and memory_growth < memory_limit
        )
        result = {
            "schema_version": 1,
            "test": "personal_pitch_runtime_switching",
            "iterations_requested": iterations,
            "iterations_completed": iterations,
            "passed": passed,
            "mapper_calls": mapper_calls,
            "lock_contention_count": lock_contention,
            "runtime_instances_created": runtime_instances_created,
            "runtime_references_alive_after_disable": alive_refs,
            "runtime_change_count": engine.rvc.runtime_change_count,
            "invalid_profile_fallbacks": invalid_fallbacks,
            "partial_runtime_reads": partial_runtime_reads,
            "audio_stream_factory_calls": audio_stream_factory_calls,
            "stream_identity_preserved": engine.stream is stream_sentinel,
            "threads_before": baseline_threads,
            "threads_after": threads_after,
            "threads_delta": threads_after - baseline_threads,
            "traced_memory_start_bytes": int(memory_start),
            "traced_memory_end_bytes": int(memory_end),
            "traced_memory_growth_bytes": memory_growth,
            "traced_memory_peak_bytes": int(memory_peak),
            "memory_samples": memory_samples,
            "exceptions": exceptions,
            "limitations": [
                "Uses temporary synthetic profile fixtures for concurrency only.",
                "Does not open a physical audio device or claim listening acceptance.",
                "Role-model changes exercise Runtime binding swaps, not full RVC model reloads.",
            ],
        }

    if output_path is not None:
        destination = Path(output_path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--iterations", type=int, default=1000)
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT
        / "docs"
        / "measurements"
        / "personal_pitch_phase1_1"
        / "runtime_switch_stress.json",
    )
    args = parser.parse_args()
    result = run_stress(args.iterations, args.output)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
