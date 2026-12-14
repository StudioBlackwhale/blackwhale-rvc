import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from infer.prosody.profile import (
    F0Profile,
    PITCH_FORMULA,
    PITCH_UNIT,
    ProfileValidationError,
    RmvpeSignature,
    load_f0_profile,
    validate_profile_pair,
)


RMVPE_SHA = "6d62215f4306e3ca278246188607209f09af3dc77ed4232efdd069798c4ec193"
MODEL_SHA = "a" * 64


def profile_dict(profile_type="user", status="preview", **overrides):
    value = {
        "schema_version": 1,
        "profile_type": profile_type,
        "status": status,
        "pitch_unit": PITCH_UNIT,
        "pitch_formula": PITCH_FORMULA,
        "extractor": {
            "name": "rmvpe",
            "implementation": "newrvcv2.infer.lib.rmvpe.RMVPE",
            "checkpoint_sha256": RMVPE_SHA,
            "threshold": 0.03,
            "sample_rate": 16000,
            "hop_length": 160,
            "f0_min": 50.0,
            "f0_max": 1100.0,
            "precision": "float16",
        },
        "voiced_frames": 4000,
        "voiced_seconds": 40.0,
        "f0": {
            "p01": 40.0,
            "p05": 42.0,
            "p10": 44.0,
            "p25": 47.0,
            "p50": 50.0,
            "p75": 53.0,
            "p90": 56.0,
            "p95": 58.0,
            "p99": 60.0,
        },
    }
    if profile_type == "target":
        value["target_binding"] = {
            "model_id": "aria",
            "model_sha256": MODEL_SHA,
            "profile_revision": "1",
        }
    value.update(overrides)
    return value


class ProfileValidationTests(unittest.TestCase):
    def test_valid_user_and_target_profiles(self):
        user = F0Profile.from_mapping(profile_dict())
        target = F0Profile.from_mapping(profile_dict("target"))
        self.assertEqual(user.profile_type, "user")
        self.assertEqual(target.target_binding.model_id, "aria")
        self.assertEqual(user.pitch_unit, "midi_note_float")

    def test_file_missing_and_broken_json_are_path_rich(self):
        with tempfile.TemporaryDirectory() as folder:
            missing = Path(folder) / "missing.json"
            with self.assertRaisesRegex(ProfileValidationError, "missing.json"):
                load_f0_profile(missing)
            broken = Path(folder) / "broken.json"
            broken.write_text("{", encoding="utf-8")
            with self.assertRaisesRegex(ProfileValidationError, "broken.json"):
                load_f0_profile(broken)

    def test_schema_type_unit_and_finite_values_are_checked(self):
        for key, value in (
            ("schema_version", 99),
            ("profile_type", "speaker"),
            ("pitch_unit", "semitone"),
        ):
            payload = profile_dict()
            payload[key] = value
            with self.subTest(key=key), self.assertRaises(ProfileValidationError):
                F0Profile.from_mapping(payload)
        for invalid in (math.nan, math.inf, -math.inf):
            payload = profile_dict()
            payload["f0"]["p50"] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(ProfileValidationError):
                F0Profile.from_mapping(payload)

    def test_integer_fields_reject_fractional_values(self):
        for field in ("schema_version", "voiced_frames"):
            payload = profile_dict()
            payload[field] = 1.5
            with self.subTest(field=field), self.assertRaisesRegex(ProfileValidationError, "integer"):
                F0Profile.from_mapping(payload)
        payload = profile_dict()
        payload["extractor"]["hop_length"] = 160.5
        with self.assertRaisesRegex(ProfileValidationError, "integer"):
            F0Profile.from_mapping(payload)

    def test_quantiles_must_be_strictly_increasing(self):
        payload = profile_dict()
        payload["f0"]["p75"] = payload["f0"]["p50"]
        with self.assertRaisesRegex(ProfileValidationError, "strictly increasing"):
            F0Profile.from_mapping(payload)

    def test_preview_and_formal_duration_rules(self):
        for seconds in (29.99, 60.01):
            payload = profile_dict(voiced_frames=int(round(seconds * 100)), voiced_seconds=seconds)
            with self.subTest(seconds=seconds), self.assertRaises(ProfileValidationError):
                F0Profile.from_mapping(payload)
        payload = profile_dict(status="formal", voiced_frames=17999, voiced_seconds=179.99)
        with self.assertRaisesRegex(ProfileValidationError, "180 seconds"):
            F0Profile.from_mapping(payload)

    def test_target_requires_model_binding(self):
        payload = profile_dict("target")
        del payload["target_binding"]
        with self.assertRaisesRegex(ProfileValidationError, "target_binding"):
            F0Profile.from_mapping(payload)

    def test_profile_pair_requires_exact_extractor_and_model_match(self):
        user = F0Profile.from_mapping(profile_dict())
        target = F0Profile.from_mapping(profile_dict("target"))
        signature = RmvpeSignature.from_mapping(profile_dict()["extractor"])
        validate_profile_pair(user, target, signature, "aria", MODEL_SHA)
        mismatched = RmvpeSignature.from_mapping(
            {**profile_dict()["extractor"], "threshold": 0.04}
        )
        with self.assertRaisesRegex(ProfileValidationError, "active realtime"):
            validate_profile_pair(user, target, mismatched, "aria", MODEL_SHA)
        with self.assertRaisesRegex(ProfileValidationError, "fingerprint"):
            validate_profile_pair(user, target, signature, "aria", "b" * 64)

    def test_load_checks_expected_profile_type(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "profile.json"
            path.write_text(json.dumps(profile_dict()), encoding="utf-8")
            with self.assertRaisesRegex(ProfileValidationError, "expected target"):
                load_f0_profile(path, expected_type="target")


if __name__ == "__main__":
    unittest.main()
