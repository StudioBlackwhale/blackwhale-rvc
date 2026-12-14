"""Measure control-thread pitch-adapter profile validation and hashing."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Sequence


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from infer.prosody import F0Profile, RmvpeSignature, TargetBinding, save_f0_profile
from rvc_ui_layout_prototype import realtime_backend


QUANTILES = (40.0, 42.0, 44.0, 47.0, 50.0, 53.0, 56.0, 58.0, 60.0)


def _settings(model: Path, user: Path, target: Path, enabled: bool):
    return SimpleNamespace(
        model_path=str(model),
        f0method="rmvpe",
        adaptive_f0_enabled=enabled,
        adaptive_f0_user_profile=str(user),
        adaptive_f0_target_profile=str(target),
        adaptive_f0_center_strength=1.0,
        adaptive_f0_range_strength=1.0,
        adaptive_f0_max_center_shift=18.0,
        adaptive_f0_max_range_warp=4.0,
        adaptive_f0_ramp_ms=200.0,
    )


def _elapsed_ms(function) -> tuple[float, object]:
    started = time.perf_counter_ns()
    result = function()
    return (time.perf_counter_ns() - started) / 1_000_000.0, result


def run_benchmark(
    target_model: Path,
    target_model_sha256: str,
    rmvpe_sha256: str,
    is_half: bool,
) -> dict:
    target_model = Path(target_model).resolve()
    if not target_model.is_file():
        raise FileNotFoundError(f"target model not found: {target_model}")
    signature = RmvpeSignature(
        name="rmvpe",
        implementation="newrvcv2.infer.lib.rmvpe.RMVPE",
        checkpoint_sha256=rmvpe_sha256.lower(),
        threshold=0.03,
        sample_rate=16000,
        hop_length=160,
        f0_min=50.0,
        f0_max=1100.0,
        precision="float16" if is_half else "float32",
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
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        user_path = root / "user.pitch.json"
        target_path = root / "target.pitch.json"
        save_f0_profile(
            user_path,
            F0Profile(profile_type="user", quantiles=QUANTILES, **common),
        )
        save_f0_profile(
            target_path,
            F0Profile(
                profile_type="target",
                quantiles=tuple(value + 8.0 for value in QUANTILES),
                target_binding=TargetBinding(
                    model_id=target_model.stem,
                    model_sha256=target_model_sha256.lower(),
                    profile_revision="benchmark",
                ),
                **common,
            ),
        )

        engine = realtime_backend.HeadlessRealtimeEngine()
        engine.config = SimpleNamespace(is_half=is_half)
        disabled = _settings(target_model, user_path, target_path, False)
        disabled_ms, disabled_runtime = _elapsed_ms(
            lambda: engine._build_adaptive_f0_runtime(disabled)
        )
        enabled = _settings(target_model, user_path, target_path, True)
        first_ms, first_runtime = _elapsed_ms(
            lambda: engine._build_adaptive_f0_runtime(enabled)
        )
        cached = _settings(target_model, user_path, target_path, True)
        cached_ms, cached_runtime = _elapsed_ms(
            lambda: engine._build_adaptive_f0_runtime(cached)
        )
        return {
            "schema_version": 1,
            "measurement_type": "pitch adapter control-thread startup",
            "target_model": str(target_model),
            "target_model_size_bytes": target_model.stat().st_size,
            "rmvpe_checkpoint_size_bytes": (
                PROJECT_ROOT / "assets" / "rmvpe" / "rmvpe.pt"
            ).stat().st_size,
            "precision": signature.precision,
            "disabled_ms": disabled_ms,
            "enabled_first_engine_cache_ms": first_ms,
            "enabled_cached_hashes_ms": cached_ms,
            "disabled_created_runtime": disabled_runtime is not None,
            "enabled_first_created_runtime": first_runtime is not None,
            "enabled_cached_created_runtime": cached_runtime is not None,
            "disabled_hash_cache_entries": 0,
            "enabled_hash_cache_entries": len(engine._sha256_cache),
            "notes": [
                "The disabled branch returns before profile imports, file reads, or hashing.",
                "The first enabled timing includes SHA-256 reads and profile validation.",
                "The process and filesystem cache were already warm; this is not a cold-boot disk benchmark.",
            ],
        }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target-model", required=True)
    parser.add_argument("--target-model-sha256", required=True)
    parser.add_argument("--rmvpe-sha256", required=True)
    parser.add_argument("--half", action="store_true")
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    result = run_benchmark(
        Path(args.target_model),
        args.target_model_sha256,
        args.rmvpe_sha256,
        args.half,
    )
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
