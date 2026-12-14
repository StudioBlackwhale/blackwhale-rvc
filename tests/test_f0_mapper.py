import sys
import unittest
from pathlib import Path

import numpy as np
import torch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from infer.prosody.f0_mapper import F0Mapper
from infer.prosody.profile import F0Profile, PITCH_FORMULA, PITCH_UNIT
from infer.prosody.runtime import AdaptiveF0Runtime


def make_profile(quantiles, profile_type="user"):
    payload = {
        "schema_version": 1,
        "profile_type": profile_type,
        "status": "preview",
        "pitch_unit": PITCH_UNIT,
        "pitch_formula": PITCH_FORMULA,
        "extractor": {
            "name": "rmvpe",
            "implementation": "newrvcv2.infer.lib.rmvpe.RMVPE",
            "checkpoint_sha256": "a" * 64,
            "threshold": 0.03,
            "sample_rate": 16000,
            "hop_length": 160,
            "f0_min": 50.0,
            "f0_max": 1100.0,
            "precision": "float32",
        },
        "voiced_frames": 4000,
        "voiced_seconds": 40.0,
        "f0": dict(zip(("p01", "p05", "p10", "p25", "p50", "p75", "p90", "p95", "p99"), quantiles)),
    }
    if profile_type == "target":
        payload["target_binding"] = {
            "model_id": "target",
            "model_sha256": "b" * 64,
            "profile_revision": "1",
        }
    return F0Profile.from_mapping(payload)


SOURCE = (38.0, 40.0, 42.0, 45.0, 48.0, 51.0, 54.0, 56.0, 58.0)
TARGET = (50.0, 52.0, 54.0, 58.0, 62.0, 66.0, 70.0, 72.0, 74.0)


class F0MapperTests(unittest.TestCase):
    def setUp(self):
        self.mapper = F0Mapper(make_profile(SOURCE), make_profile(TARGET, "target"))

    @staticmethod
    def midi_to_hz(value):
        return 440.0 * np.exp2((np.asarray(value) - 69.0) / 12.0)

    @staticmethod
    def hz_to_midi(value):
        return 69.0 + 12.0 * np.log2(np.asarray(value) / 440.0)

    def test_zero_strength_is_numerically_identical_for_valid_f0(self):
        original = np.asarray([0.0, 80.0, 110.0, 220.0, 440.0], dtype=np.float64)
        mapped = self.mapper.map_numpy(original, 0.0, 0.0)
        np.testing.assert_array_equal(mapped, original)

    def test_full_strength_maps_center_and_range(self):
        source_midi = np.asarray([40.0, 42.0, 45.0, 48.0, 51.0, 54.0, 56.0])
        mapped = self.mapper.map_numpy(self.midi_to_hz(source_midi), 1.0, 1.0)
        mapped_midi = self.hz_to_midi(mapped)
        np.testing.assert_allclose(mapped_midi, np.asarray(TARGET)[1:-1], atol=1e-9)

    def test_unvoiced_invalid_and_input_immutability(self):
        original = np.asarray([0.0, -1.0, np.nan, np.inf, 220.0], dtype=np.float32)
        before = original.copy()
        mapped = self.mapper.map_numpy(original)
        np.testing.assert_array_equal(original[:2], before[:2])
        self.assertTrue(np.isnan(original[2]))
        self.assertTrue(np.isinf(original[3]))
        np.testing.assert_array_equal(mapped[:4], np.zeros(4, dtype=np.float32))
        self.assertTrue(np.all(np.isfinite(mapped)))
        self.assertEqual(mapped.shape, original.shape)
        self.assertEqual(mapped.dtype, original.dtype)

    def test_all_zero_and_single_voiced_frame(self):
        zeros = np.zeros(128, dtype=np.float32)
        np.testing.assert_array_equal(self.mapper.map_numpy(zeros), zeros)
        single = np.asarray([0.0, 220.0, 0.0], dtype=np.float32)
        mapped = self.mapper.map_numpy(single)
        self.assertEqual(np.flatnonzero(mapped).tolist(), [1])

    def test_extremes_use_finite_slope_instead_of_endpoint_pinning(self):
        midi = np.asarray([20.0, 25.0, 75.0, 80.0])
        mapped = self.hz_to_midi(self.mapper.map_numpy(self.midi_to_hz(midi)))
        self.assertTrue(np.all(np.diff(mapped[:2]) > 0))
        self.assertTrue(np.all(np.diff(mapped[2:]) > 0))
        self.assertNotEqual(mapped[0], mapped[1])
        self.assertNotEqual(mapped[2], mapped[3])

    def test_empty_runtime_input_and_nonfinite_strengths_are_safe(self):
        runtime = AdaptiveF0Runtime(self.mapper)
        empty = runtime.map_numpy(np.asarray([], dtype=np.float32), new_frame_count=0)
        self.assertEqual(empty.shape, (0,))
        mapped = self.mapper.map_numpy(np.asarray([220.0]), np.nan, np.inf)
        self.assertTrue(np.all(np.isfinite(mapped)))

    def test_center_and_local_warp_have_separate_limits(self):
        extreme_target = make_profile(tuple(value + 30 for value in TARGET), "target")
        mapper = F0Mapper(
            make_profile(SOURCE),
            extreme_target,
            max_center_shift_semitones=18.0,
            max_range_warp_semitones=4.0,
        )
        center = np.asarray([self.midi_to_hz(48.0)])
        mapped_midi = self.hz_to_midi(mapper.map_numpy(center))[0]
        self.assertAlmostEqual(mapped_midi - 48.0, 18.0, places=9)
        self.assertAlmostEqual(mapper.center_shift_semitones, 18.0)

    def test_numpy_output_dtype_can_be_selected(self):
        mapped = self.mapper.map_numpy(np.asarray([220.0]), output_dtype=np.float32)
        self.assertEqual(mapped.dtype, np.float32)

    def test_torch_mapper_preserves_device_dtype_shape_and_mask(self):
        prepared = self.mapper.prepare_torch("cpu", dtype=torch.float32)
        source = torch.tensor([0.0, 110.0, 220.0], dtype=torch.float32)
        before = source.clone()
        mapped = prepared.map(source)
        self.assertTrue(torch.equal(source, before))
        self.assertEqual(mapped.device, source.device)
        self.assertEqual(mapped.dtype, source.dtype)
        self.assertEqual(mapped.shape, source.shape)
        self.assertEqual(mapped[0].item(), 0.0)

        zeros = torch.zeros(16, dtype=torch.float32)
        np.testing.assert_array_equal(prepared.map(zeros).numpy(), zeros.numpy())
    def test_runtime_ramps_without_audio_history_and_stats_are_bounded(self):
        runtime = AdaptiveF0Runtime(
            self.mapper,
            center_strength=1.0,
            range_strength=1.0,
            ramp_ms=200.0,
            frame_rate=100.0,
            timing_capacity=32,
        )
        source = self.midi_to_hz(np.full(40, 48.0)).astype(np.float32)
        first = runtime.map_numpy(source, new_frame_count=10)
        second = runtime.map_numpy(source, new_frame_count=10)
        self.assertLess(first[-1], second[-1])
        self.assertEqual(runtime.performance().calls, 2)
        for _ in range(100):
            runtime.map_numpy(source, new_frame_count=10)
        stats = runtime.performance()
        self.assertEqual(stats.calls, 102)
        self.assertGreaterEqual(stats.max_ms, stats.p99_ms)


if __name__ == "__main__":
    unittest.main()
