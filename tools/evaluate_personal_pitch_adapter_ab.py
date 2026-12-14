"""Generate deterministic objective A/B/C/D pitch-mapping measurements."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

import numpy as np


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from infer.prosody import F0Mapper, F0Profile, RmvpeSignature, TargetBinding
from infer.prosody.profile import PITCH_FORMULA, PITCH_UNIT


SCENARIOS = (
    ("low_male_to_high_female", (35, 38, 40, 43, 46, 49, 52, 54, 57), (55, 58, 60, 64, 68, 72, 76, 78, 81), 12.0),
    ("high_male_to_female", (43, 46, 48, 51, 54, 57, 60, 62, 65), (57, 60, 62, 65, 67, 69, 72, 74, 77), 9.0),
    ("female_to_female", (55, 58, 60, 63, 66, 69, 72, 74, 77), (57, 60, 62, 65, 69, 73, 76, 78, 81), 3.0),
    ("male_to_mid_low", (39, 42, 44, 47, 50, 53, 56, 58, 61), (43, 46, 48, 51, 53, 55, 58, 60, 63), 3.0),
)


def _profile(values, profile_type):
    signature = RmvpeSignature(
        "rmvpe",
        "newrvcv2.infer.lib.rmvpe.RMVPE",
        "a" * 64,
        0.03,
        16000,
        160,
        50.0,
        1100.0,
        "float32",
    )
    return F0Profile(
        schema_version=1,
        profile_type=profile_type,
        status="preview",
        pitch_unit=PITCH_UNIT,
        pitch_formula=PITCH_FORMULA,
        extractor=signature,
        voiced_frames=4000,
        voiced_seconds=40.0,
        quantiles=tuple(float(value) for value in values),
        target_binding=TargetBinding("synthetic", "b" * 64, "1") if profile_type == "target" else None,
    )


def _hz(midi):
    midi = np.asarray(midi, dtype=np.float64)
    output = np.zeros(midi.shape, dtype=np.float64)
    voiced = midi > 0
    output[voiced] = 440.0 * np.exp2((midi[voiced] - 69.0) / 12.0)
    return output


def _midi(hz):
    hz = np.asarray(hz, dtype=np.float64)
    output = np.zeros(hz.shape, dtype=np.float64)
    voiced = hz > 0
    output[voiced] = 69.0 + 12.0 * np.log2(hz[voiced] / 440.0)
    return output


def _coarse(hz):
    hz = np.asarray(hz, dtype=np.float64)
    mel_min = 1127.0 * np.log(1.0 + 50.0 / 700.0)
    mel_max = 1127.0 * np.log(1.0 + 1100.0 / 700.0)
    mel = 1127.0 * np.log(1.0 + hz / 700.0)
    voiced = mel > 0
    mel[voiced] = (mel[voiced] - mel_min) * 254.0 / (mel_max - mel_min) + 1.0
    return np.rint(np.clip(mel, 1.0, 255.0)).astype(np.int64)


def _correlation(left, right):
    if left.size < 2 or np.std(left) == 0 or np.std(right) == 0:
        return 1.0
    return float(np.corrcoef(left, right)[0, 1])


def _metrics(source_hz, output_hz, target_quantiles):
    source_midi = _midi(source_hz)
    output_midi = _midi(output_hz)
    voiced = source_hz > 0
    output_voiced = output_hz > 0
    valid_pairs = voiced[:-1] & voiced[1:] & output_voiced[:-1] & output_voiced[1:]
    source_delta = np.diff(source_midi)[valid_pairs]
    output_delta = np.diff(output_midi)[valid_pairs]
    source_jumps = int(np.count_nonzero(np.abs(source_delta) >= 12.0))
    output_jumps = int(np.count_nonzero(np.abs(output_delta) >= 12.0))
    output_quantiles = np.percentile(output_midi[output_voiced], [10, 50, 90])
    target = np.asarray([target_quantiles[2], target_quantiles[4], target_quantiles[6]])
    coarse_delta = np.diff(_coarse(output_hz))[valid_pairs]
    return {
        "p10_midi": float(output_quantiles[0]),
        "p50_midi": float(output_quantiles[1]),
        "p90_midi": float(output_quantiles[2]),
        "p10_target_abs_error": float(abs(output_quantiles[0] - target[0])),
        "p50_target_abs_error": float(abs(output_quantiles[1] - target[1])),
        "p90_target_abs_error": float(abs(output_quantiles[2] - target[2])),
        "contour_correlation": _correlation(source_midi[voiced], output_midi[output_voiced]),
        "delta_f0_correlation": _correlation(source_delta, output_delta),
        "input_octave_jumps": source_jumps,
        "output_octave_jumps": output_jumps,
        "new_octave_jumps": max(0, output_jumps - source_jumps),
        "vuv_position_changes": int(np.count_nonzero(voiced != output_voiced)),
        "coarse_large_step_frames": int(np.count_nonzero(np.abs(coarse_delta) >= 48)),
        "output_length": int(output_hz.size),
    }


def evaluate() -> dict:
    results = []
    for scenario_index, (name, source_values, target_values, legacy_pitch) in enumerate(SCENARIOS):
        source_profile = _profile(source_values, "user")
        target_profile = _profile(target_values, "target")
        mapper = F0Mapper(source_profile, target_profile)
        frame = np.arange(12000, dtype=np.float64)
        source_midi = (
            source_profile.quantile("p50")
            + 4.2 * np.sin(frame * 0.013 + scenario_index)
            + 1.3 * np.sin(frame * 0.047)
        )
        source_midi[(frame.astype(np.int64) % 113) < 17] = 0.0
        source_hz = _hz(source_midi)
        voiced = source_hz > 0
        fixed_best = target_profile.quantile("p50") - source_profile.quantile("p50")
        a = source_hz.copy()
        a[voiced] *= np.exp2(legacy_pitch / 12.0)
        b = source_hz.copy()
        b[voiced] *= np.exp2(fixed_best / 12.0)
        c = mapper.map_numpy(source_hz, center_strength=1.0, range_strength=1.0)
        d = c.copy()
        d[d > 0] *= np.exp2(1.0 / 12.0)
        variants = {
            "A_legacy_default_pitch": _metrics(source_hz, a, target_values),
            "B_best_fixed_pitch": _metrics(source_hz, b, target_values),
            "C_adaptive_residual_0": _metrics(source_hz, c, target_values),
            "D_adaptive_residual_1": _metrics(source_hz, d, target_values),
        }
        c_metrics = variants["C_adaptive_residual_0"]
        results.append(
            {
                "scenario": name,
                "source_profile_midi": dict(zip(("p01", "p05", "p10", "p25", "p50", "p75", "p90", "p95", "p99"), source_values)),
                "target_profile_midi": dict(zip(("p01", "p05", "p10", "p25", "p50", "p75", "p90", "p95", "p99"), target_values)),
                "legacy_pitch_semitones": legacy_pitch,
                "best_fixed_pitch_semitones": fixed_best,
                "variants": variants,
                "passes": bool(
                    c_metrics["vuv_position_changes"] == 0
                    and c_metrics["new_octave_jumps"] == 0
                    and c_metrics["contour_correlation"] > 0.95
                    and c_metrics["delta_f0_correlation"] > 0.90
                    and c_metrics["output_length"] == source_hz.size
                ),
            }
        )
    return {
        "schema_version": 1,
        "measurement_type": "synthetic objective A/B/C/D",
        "listening_test_performed": False,
        "scenarios": results,
        "passed": all(result["passes"] for result in results),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    result = evaluate()
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
