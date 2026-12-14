"""Review findings of Nov 7: stale delayed restart, audio carried across sessions,
index blending with zero distances, backup sections and harvest worker failures."""
import queue
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

import test_model_settings as fixtures
from PySide6.QtCore import QCoreApplication

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "rvc_ui_layout_prototype")]
import realtime_backend as b
from infer.lib.index_blend import blend_index_features


def settings(block=0.5, muted=False, dpdfnet=False):
    return SimpleNamespace(model_path="A", block_time=block, output_muted=muted, dpdfnet_enabled=dpdfnet)


class DelayedRestartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.c = b.RealtimeBackendController()
        self.c._metrics_timer.stop()
        self.addCleanup(self.c._restart_timer.stop)
        self.e = self.c.engine = MagicMock(is_running=True, dpdfnet_status="disabled")
        self.e.settings = settings()
        self.e.update_settings.side_effect = lambda value: setattr(self.e, "settings", value)
        self.statuses = []
        self.c.dpdfnet_status_changed.connect(self.statuses.append)
        for name, value in (("from_state", lambda state: state["s"]),):
            patcher = patch.object(b.RealtimeSettings, name, side_effect=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(b, "_settings_need_restart", lambda old, new: (
            old.block_time != new.block_time or old.dpdfnet_enabled != new.dpdfnet_enabled))
        patcher.start()
        self.addCleanup(patcher.stop)

    def update(self, value):
        self.c.update({"s": value})

    def test_changing_a_value_back_cancels_the_scheduled_restart(self):
        self.update(settings(block=0.6))
        self.assertTrue(self.c._restart_timer.isActive())
        latest = settings(block=0.5, muted=True)
        self.update(latest)
        self.assertIsNone(self.c._pending_restart_settings)
        self.assertFalse(self.c._restart_timer.isActive())
        self.assertIs(self.e.settings, latest)  # applied live, including the mute

    def test_a_still_needed_restart_uses_the_latest_request(self):
        self.update(settings(block=0.6))
        latest = settings(block=0.7, muted=True)
        self.update(latest)
        self.assertIs(self.c._pending_restart_settings, latest)
        self.assertTrue(self.c._restart_timer.isActive())

    def test_reverted_noise_removal_restores_its_status(self):
        self.update(settings(dpdfnet=True))
        self.assertEqual(self.statuses, ["restarting"])
        self.update(settings())
        self.assertEqual(self.statuses, ["restarting", "disabled"])
        self.assertFalse(self.c._restart_due_to_dpdfnet)
        self.assertFalse(self.c._restart_timer.isActive())


class AudioHistoryTests(unittest.TestCase):
    def test_a_new_stream_starts_from_silence(self):
        import torch
        engine = b.HeadlessRealtimeEngine()
        for name in ("input_wav", "input_wav_res", "sola_buffer", "output_buffer"):
            setattr(engine, name, torch.ones(8))
        engine.rms_buffer = np.ones(4, dtype="float32")
        engine.rvc = SimpleNamespace(cache_pitch=torch.ones(4, dtype=torch.long), cache_pitchf=torch.ones(4))
        engine._sola_offset = 12
        engine.settings = SimpleNamespace(dpdfnet_enabled=False, audio_host="MME", wasapi_exclusive=False)
        engine.input_enhancer = None
        engine.block_frame, engine.samplerate, engine.channels = 480, 48000, 1
        engine.input_device_index = engine.output_device_index = None
        stream_error = RuntimeError("no device in tests")
        with patch.object(b, "sd", MagicMock(Stream=MagicMock(side_effect=stream_error))), \
                patch.object(engine, "_is_asio_stream", return_value=False), \
                patch.object(engine, "_validate_stream_settings"), \
                patch.object(b, "audio_error_text", return_value="x"):
            with self.assertRaises(b.BackendError):
                engine._start_stream_once()
        for name in ("input_wav", "input_wav_res", "sola_buffer", "output_buffer"):
            self.assertEqual(float(getattr(engine, name).abs().sum()), 0.0, name)
        self.assertEqual(float(engine.rms_buffer.sum()), 0.0)
        self.assertEqual(int(engine.rvc.cache_pitch.sum()), 0)
        self.assertEqual(float(engine.rvc.cache_pitchf.sum()), 0.0)
        self.assertIsNone(engine._sola_offset)


class FakeIndex:
    def __init__(self, score, ix):
        self.score, self.ix = np.asarray(score, dtype="float32"), np.asarray(ix)

    def search(self, npy, k):
        return self.score, self.ix


class IndexBlendTests(unittest.TestCase):
    def setUp(self):
        self.big = np.arange(12, dtype="float32").reshape(4, 3)
        self.npy = np.full((3, 3), -1.0, dtype="float32")

    def test_zero_distance_and_missing_neighbours_stay_finite(self):
        index = FakeIndex([[0.0, 1.0], [2.0, 3.4e38], [3.4e38, 3.4e38]], [[1, 2], [3, -1], [-1, -1]])
        blended = blend_index_features(self.npy, index, self.big, k=2)
        self.assertTrue(np.isfinite(blended).all())
        np.testing.assert_allclose(blended[0], self.big[1], atol=1e-4)  # exact match dominates
        np.testing.assert_allclose(blended[1], self.big[3])            # -1 never picks the last vector
        np.testing.assert_allclose(blended[2], self.npy[2])            # no neighbour: own feature kept

    def test_positive_distances_keep_the_original_weighting(self):
        index = FakeIndex([[1.0, 2.0]], [[0, 1]])
        blended = blend_index_features(self.npy[:1], index, self.big, k=2)
        weight = np.array([1.0, 0.25]) / 1.25
        np.testing.assert_allclose(blended[0], weight[0] * self.big[0] + weight[1] * self.big[1], rtol=1e-6)


class HarvestWaitTests(unittest.TestCase):
    """infer.lib.rtrvc needs torch/fairseq; the wait loop is checked against its source contract."""

    def test_wait_is_bounded_and_failed_parts_raise(self):
        source = (ROOT / "infer" / "lib" / "rtrvc.py").read_text(encoding="utf-8-sig")
        self.assertIn("self.opt_q.get(timeout=min(remaining, 0.5))", source)
        self.assertIn("any(f0 is None for f0 in f0s)", source)
        self.assertNotIn("res_ts = self.opt_q.get()\n", source)

    def test_worker_reports_a_failed_part_instead_of_dying(self):
        inp, out = queue.Queue(), queue.Queue()
        results = {}
        worker = b.Harvest(inp, out)
        inp.put((0, np.zeros(1600), results, 1, 42.0))
        fake = SimpleNamespace(harvest=MagicMock(side_effect=[RuntimeError("bad"), KeyboardInterrupt]))
        inp.put((0, np.zeros(1600), {}, 1, 43.0))
        with patch.dict(sys.modules, {"pyworld": fake}), patch("traceback.print_exc"):
            with self.assertRaises(KeyboardInterrupt):
                worker.run()
        self.assertEqual(results, {0: None})
        self.assertEqual(out.get_nowait(), 42.0)


class BackupSectionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.window = self.fixture.window

    def test_backup_carries_the_same_sections_as_the_settings_file(self):
        from program_settings import decode_backup
        import file_conversion
        folder = str(Path(self.fixture.root) / "exports")
        sections = {"file_converter": {"export_dir": folder, "output_format": file_conversion.OUTPUT_FORMATS[1],
                                       "sample_rate": 48000},
                    "mini_window": {"position": [10, 20], "always_on_top": False}}
        self.window.ui_state.update(sections)
        document = self.window._backup_document()
        for key, value in sections.items():
            self.assertEqual(document["ui_state"][key], value)
        presets, state = decode_backup(document)
        self.window.enter_file_mode()
        self.window._set_file_export_dir("")
        self.window.file_format_combo.setCurrentIndex(0)
        self.window._apply_live_backup(presets, state)
        self.assertEqual(self.window._file_export_dir, folder)
        self.assertEqual(self.window._file_output_format(), file_conversion.OUTPUT_FORMATS[1])
        self.assertEqual(self.window._ui_state_sections(), sections)

    def test_malformed_sections_are_rejected(self):
        from program_settings import decode_backup
        document = self.window._backup_document()
        document["ui_state"]["file_converter"] = ["not", "a", "dict"]
        with self.assertRaises(ValueError):
            decode_backup(document)


if __name__ == "__main__":
    unittest.main()
