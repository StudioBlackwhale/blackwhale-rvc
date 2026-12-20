import tempfile
import unittest
from pathlib import Path
from realtime_backend import BackendError, RealtimeSettings


class OptionalIndexTests(unittest.TestCase):
    def test_unselected_or_disabled_index_is_optional(self):
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / 'model.pth'
            model.touch()
            for index, rate in (('', 0.7), (str(Path(directory) / 'missing.index'), 0.0)):
                with self.subTest(index=index, rate=rate):
                    settings = RealtimeSettings.from_state({
                        'model_path': str(model), 'index_path': index,
                        'parameters': {'Index使用率': rate},
                        'audio_input': 'mic', 'audio_output': 'speaker',
                    })
                    self.assertEqual(settings.index_rate, 0.0)
                    self.assertEqual(settings.index_path, '')

    def test_explicit_missing_index_with_nonzero_rate_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / 'model.pth'
            model.touch()
            with self.assertRaisesRegex(BackendError, "Indexファイル"):
                RealtimeSettings.from_state({
                    'model_path': str(model), 'index_path': str(model.with_suffix('.index')),
                    'parameters': {'Index使用率': 0.7},
                    'audio_input': 'mic', 'audio_output': 'speaker',
                })

    def test_present_index_preserves_rate(self):
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / 'model.pth'
            index = Path(directory) / 'model.index'
            model.touch()
            index.touch()
            settings = RealtimeSettings.from_state({
                'model_path': str(model), 'index_path': str(index),
                'parameters': {'Index使用率': 0.7},
                'audio_input': 'mic', 'audio_output': 'speaker',
            })
            self.assertEqual(settings.index_rate, 0.7)
            self.assertEqual(settings.index_path, str(index))
