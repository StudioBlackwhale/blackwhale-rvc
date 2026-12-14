import argparse
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tools.build_f0_profile import (
    AudioRecord,
    calculate_quantiles,
    discover_audio_files,
    filter_f0,
    build_profile,
)


class _FakeRmvpe:
    def infer_from_audio(self, audio, thred=0.03):
        frames = max(1, len(audio) // 160)
        return np.linspace(110.0, 330.0, frames, dtype=np.float32)


def _args(folder: Path, checkpoint: Path) -> argparse.Namespace:
    return argparse.Namespace(
        input=str(folder),
        output=str(folder / "user.json"),
        profile_type="user",
        status="preview",
        extractor="rmvpe",
        checkpoint=str(checkpoint),
        threshold=0.03,
        device="cpu",
        half=False,
        chunk_seconds=30.0,
        ffmpeg=None,
        target_model=None,
        model_id=None,
        profile_revision="1",
        report=None,
    )


class ProfileBuilderTests(unittest.TestCase):
    def test_recursive_discovery_is_filtered_and_sorted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "b.wav").touch()
            (root / "a.flac").touch()
            (root / "ignore.txt").touch()
            nested = root / "nested"
            nested.mkdir()
            (nested / "c.mp3").touch()
            self.assertEqual(
                [path.name for path in discover_audio_files(root)],
                ["a.flac", "b.wav", "c.mp3"],
            )

    def test_filter_removes_invalid_range_and_isolated_octave_spike(self):
        raw = np.asarray([0.0, np.nan, -1.0, 40.0, 110.0, 220.0, 112.0, 1200.0])
        result = filter_f0(raw)
        np.testing.assert_allclose(result.values_hz, [110.0, 112.0])
        self.assertEqual(result.invalid_frames, 2)
        self.assertEqual(result.out_of_range_frames, 2)
        self.assertEqual(result.octave_error_frames, 1)

    def test_quantiles_use_float_midi_formula(self):
        midi = np.linspace(40.0, 70.0, 1001)
        hz = 440.0 * np.exp2((midi - 69.0) / 12.0)
        quantiles = calculate_quantiles(hz)
        np.testing.assert_allclose(quantiles, np.percentile(midi, [1, 5, 10, 25, 50, 75, 90, 95, 99]))

    def test_build_uses_one_extractor_and_emits_valid_preview(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            audio_path = root / "voice.wav"
            checkpoint = root / "rmvpe.pt"
            audio_path.touch()
            checkpoint.write_bytes(b"checkpoint")
            record = AudioRecord(
                path=audio_path,
                samples=np.zeros(31 * 16000, dtype=np.float32),
                duration_seconds=31.0,
                decoder="test",
            )
            with mock.patch(
                "tools.build_f0_profile._create_rmvpe", return_value=_FakeRmvpe()
            ) as create, mock.patch(
                "tools.build_f0_profile.decode_audio", return_value=record
            ):
                profile, report = build_profile(_args(root, checkpoint))
            create.assert_called_once()
            self.assertEqual(profile.profile_type, "user")
            self.assertEqual(profile.status, "preview")
            self.assertGreaterEqual(profile.voiced_seconds, 30.0)
            self.assertEqual(report["audio_files_decoded"], 1)
            self.assertEqual(report["audio_files_failed"], 0)


if __name__ == "__main__":
    unittest.main()
