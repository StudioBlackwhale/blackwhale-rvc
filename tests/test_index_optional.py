import tempfile
import unittest
from pathlib import Path
from realtime_backend import RealtimeSettings


class OptionalIndexTests(unittest.TestCase):
    def test_missing_index_ignores_nonzero_saved_rate(self):
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / 'model.pth'
            model.touch()
            for index in ('', str(Path(directory) / 'missing.index')):
                with self.subTest(index=index):
                    settings = RealtimeSettings.from_state({
                        'model_path': str(model), 'index_path': index,
                        'parameters': {'Index使用率': 0.7},
                        'audio_input': 'mic', 'audio_output': 'speaker',
                    })
                    self.assertEqual(settings.index_rate, 0.0)
                    self.assertEqual(settings.index_path, '')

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
