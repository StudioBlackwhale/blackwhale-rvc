"""Measure first Personal Pitch profile enable while one real stream is active."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from rvc_ui_layout_prototype.app_environment import PROFILE

_original_argv = sys.argv[:]
try:
    # Legacy RVC modules parse argv while the backend is imported.
    sys.argv = [sys.argv[0]]
    from infer.prosody import (  # noqa: E402
        F0Profile,
        RmvpeSignature,
        TargetBinding,
        save_f0_profile,
    )
    from rvc_ui_layout_prototype.realtime_backend import (  # noqa: E402
        HeadlessRealtimeEngine,
        RealtimeSettings,
        _normalize_hostapi,
    )
finally:
    sys.argv = _original_argv


QUANTILES = (40.0, 42.0, 44.0, 47.0, 50.0, 53.0, 56.0, 58.0, 60.0)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_profiles(
    root: Path,
    model_path: Path,
    rmvpe_path: Path,
    precision: str,
) -> tuple[Path, Path, Path, Path]:
    signature = RmvpeSignature(
        name="rmvpe",
        implementation="newrvcv2.infer.lib.rmvpe.RMVPE",
        checkpoint_sha256=_sha256_file(rmvpe_path),
        threshold=0.03,
        sample_rate=16000,
        hop_length=160,
        f0_min=50.0,
        f0_max=1100.0,
        precision=precision,
    )
    common = dict(
        schema_version=1,
        status="formal",
        pitch_unit="midi_note_float",
        pitch_formula="69 + 12 * log2(f0_hz / 440)",
        extractor=signature,
        voiced_frames=18000,
        voiced_seconds=180.0,
    )
    model_sha256 = _sha256_file(model_path)
    paths = []
    for name, offset in (("a", 0.0), ("b", 1.0)):
        user_path = root / f"{name}_user.pitch.json"
        target_path = root / f"{name}_target.pitch.json"
        save_f0_profile(
            user_path,
            F0Profile(
                profile_type="user",
                quantiles=tuple(value + offset for value in QUANTILES),
                **common,
            ),
        )
        save_f0_profile(
            target_path,
            F0Profile(
                profile_type="target",
                quantiles=tuple(value + offset + 6.0 for value in QUANTILES),
                target_binding=TargetBinding(
                    model_id=model_path.stem,
                    model_sha256=model_sha256,
                    profile_revision=f"live-enable-{name}",
                ),
                **common,
            ),
        )
        paths.extend((user_path, target_path))
    return tuple(paths)


def _wait_for_callbacks(
    engine: HeadlessRealtimeEngine,
    target_count: int,
    timeout_seconds: float,
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        pending_error = engine.take_runtime_error()
        if pending_error:
            raise RuntimeError(pending_error)
        if engine.performance_snapshot()["callback"]["callbacks"] >= target_count:
            return
        time.sleep(0.01)
    raise TimeoutError(f"callback count did not reach {target_count}")


def _quiesce(engine: HeadlessRealtimeEngine) -> dict:
    engine._running = False
    with engine.processing_lock:
        engine._close_stream_now()
        return engine.performance_snapshot()


def _accounting_is_continuous(accounting: dict) -> bool:
    return (
        accounting["microphone_input_total_samples"]
        == accounting["rvc_input_total_samples"]
        == accounting["final_output_total_samples"]
    )


def run_live_enable(
    state_file: Path,
    host_api: str,
    output_path: Path,
) -> dict:
    state = json.loads(Path(state_file).read_text(encoding="utf-8"))
    if _normalize_hostapi(state.get("audio_host", "")) != _normalize_hostapi(
        host_api
    ):
        raise RuntimeError(
            f"saved devices use {state.get('audio_host')!r}, not {host_api!r}"
        )
    state["dpdfnet_enabled"] = False
    state["adaptive_f0_enabled"] = False
    state["adaptive_f0_user_profile"] = ""
    state["adaptive_f0_target_profile"] = ""

    disabled = RealtimeSettings.from_state(state)
    model_path = Path(disabled.model_path).resolve()
    rmvpe_path = PROJECT_ROOT / "assets" / "rmvpe" / "rmvpe.pt"
    engine = HeadlessRealtimeEngine()
    engine.begin_operation()
    result = {
        "schema_version": 1,
        "test": "personal_pitch_live_first_enable",
        "completed": False,
        "runtime_error": None,
        "host_api": host_api,
        "dpdfnet_enabled": False,
        "profiles_are_synthetic_fixtures": True,
    }

    try:
        runtime_argv = sys.argv[:]
        try:
            sys.argv = [sys.argv[0]]
            prepared = engine.prepare(disabled, warmup=True)
        finally:
            sys.argv = runtime_argv
        if not prepared:
            raise RuntimeError("RVC preparation failed")
        precision = "float16" if engine.config.is_half else "float32"
        with tempfile.TemporaryDirectory(prefix="newrvc_phase11_live_") as folder:
            user_a, target_a, user_b, target_b = _write_profiles(
                Path(folder), model_path, rmvpe_path, precision
            )
            if engine._sha256_cache:
                raise AssertionError("engine hash cache was populated before enable")
            if not engine.start_stream():
                raise RuntimeError("audio stream did not start")

            _wait_for_callbacks(engine, 3, timeout_seconds=15.0)
            callback_seconds = engine.block_frame / float(engine.samplerate)
            latest_callback_ms = float(engine._callback_timings._values[-1])
            time.sleep(
                max(0.0, callback_seconds - latest_callback_ms / 1000.0 - 0.10)
            )

            before = engine.performance_snapshot()
            before_count = before["callback"]["callbacks"]
            before_value_count = len(engine._callback_timings._values)
            hash_records = []
            original_cached_sha256 = engine._cached_sha256

            def observed_cached_sha256(path, sha256_file):
                record = {
                    "path": str(Path(path).resolve()),
                    "processing_lock_owned_by_hash_thread": bool(
                        getattr(engine.processing_lock, "_is_owned", lambda: False)()
                    ),
                    "callback_count_before": engine.performance_snapshot()[
                        "callback"
                    ]["callbacks"],
                }
                started_at = time.perf_counter()
                digest = original_cached_sha256(path, sha256_file)
                record["elapsed_ms"] = (
                    time.perf_counter() - started_at
                ) * 1000.0
                record["callback_count_after"] = engine.performance_snapshot()[
                    "callback"
                ]["callbacks"]
                hash_records.append(record)
                return digest

            engine._cached_sha256 = observed_cached_sha256
            enabled_state = copy.deepcopy(state)
            enabled_state.update(
                {
                    "adaptive_f0_enabled": True,
                    "adaptive_f0_user_profile": str(user_a),
                    "adaptive_f0_target_profile": str(target_a),
                    "adaptive_f0_center_strength": 0.6,
                    "adaptive_f0_range_strength": 0.6,
                    "adaptive_f0_residual_pitch": 0.0,
                }
            )
            enabled = RealtimeSettings.from_state(enabled_state)
            update_started_at = time.perf_counter()
            engine.update_settings(enabled)
            update_ms = (time.perf_counter() - update_started_at) * 1000.0
            after_update = engine.performance_snapshot()
            after_update_count = after_update["callback"]["callbacks"]
            engine._cached_sha256 = original_cached_sha256

            _wait_for_callbacks(engine, after_update_count + 3, timeout_seconds=10.0)

            strength_state = copy.deepcopy(enabled_state)
            strength_state["adaptive_f0_center_strength"] = 1.0
            strength_state["adaptive_f0_range_strength"] = 0.3
            engine.update_settings(RealtimeSettings.from_state(strength_state))
            strength_count = engine.performance_snapshot()["callback"]["callbacks"]
            _wait_for_callbacks(engine, strength_count + 1, timeout_seconds=5.0)

            switched_state = copy.deepcopy(strength_state)
            switched_state["adaptive_f0_user_profile"] = str(user_b)
            switched_state["adaptive_f0_target_profile"] = str(target_b)
            engine.update_settings(RealtimeSettings.from_state(switched_state))
            switch_count = engine.performance_snapshot()["callback"]["callbacks"]
            _wait_for_callbacks(engine, switch_count + 1, timeout_seconds=5.0)

            disabled_count = engine.performance_snapshot()["callback"]["callbacks"]
            engine.update_settings(disabled)
            _wait_for_callbacks(engine, disabled_count + 1, timeout_seconds=5.0)
            final_pipeline = _quiesce(engine)
            stream_status_counts = engine.take_stream_status_counts()
            callback_values = list(engine._callback_timings._values)
            update_callback_values = callback_values[
                before_value_count:after_update_count
            ]
            accounting = final_pipeline["sample_accounting"]
            callbacks_during_hash = sum(
                max(
                    0,
                    record["callback_count_after"]
                    - record["callback_count_before"],
                )
                for record in hash_records
            )
            result.update(
                {
                    "completed": True,
                    "sample_rate": engine.samplerate,
                    "rvc_block_samples": engine.block_frame,
                    "first_enable_ms": update_ms,
                    "hash_cache_entries_after_enable": len(engine._sha256_cache),
                    "hash_records": hash_records,
                    "callbacks_completed_during_enable": (
                        after_update_count - before_count
                    ),
                    "callbacks_completed_during_hash": callbacks_during_hash,
                    "callback_durations_during_enable_ms": update_callback_values,
                    "adaptive_status_after_enable": after_update["adaptive_f0"][
                        "status"
                    ],
                    "final_adaptive_status": final_pipeline["adaptive_f0"][
                        "status"
                    ],
                    "final_sample_accounting": accounting,
                    "sample_accounting_continuous": _accounting_is_continuous(
                        accounting
                    ),
                    "callback": final_pipeline["callback"],
                    "stream_status_counts": stream_status_counts,
                    "processing_lock_owned_during_hash": any(
                        record["processing_lock_owned_by_hash_thread"]
                        for record in hash_records
                    ),
                    "controls_exercised": [
                        "first_enable",
                        "strength_change",
                        "profile_pair_switch",
                        "disable",
                    ],
                    "limitations": [
                        "Profiles contain synthetic quantiles and do not satisfy real-profile acceptance.",
                        "No loopback capture was made, so audible click and end-to-end latency are not assessed.",
                        "The selected voice model and RMVPE checkpoint were hashed and validated.",
                    ],
                }
            )
            result["passed"] = bool(
                result["adaptive_status_after_enable"] in {"initialized", "running"}
                and result["final_adaptive_status"] == "disabled"
                and result["sample_accounting_continuous"]
                and result["callback"]["deadline_misses"] == 0
                and not stream_status_counts
                and not result["processing_lock_owned_during_hash"]
                and result["hash_cache_entries_after_enable"] == 2
                and result["callbacks_completed_during_hash"] >= 1
            )
    except Exception as exc:
        result["runtime_error"] = f"{type(exc).__name__}: {exc}"
        result["passed"] = False
    finally:
        engine.stop()
        engine.release()

    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host-api", default="MME")
    parser.add_argument(
        "--state-file",
        type=Path,
        default=PROFILE.data_directory(PROJECT_ROOT) / "ui_state.json",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT
        / "docs"
        / "measurements"
        / "personal_pitch_phase1_1"
        / "live_profile_enable_latest.json",
    )
    args = parser.parse_args()
    result = run_live_enable(args.state_file, args.host_api, args.output)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
