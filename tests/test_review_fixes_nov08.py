"""Fixes from the Nov 8 reviews (Grok / GPT) other than the harvest pool (test_harvest_pool)."""
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

import realtime_backend as backend
import block_benchmark as bench_mod
from model_settings import encode_settings, factory_settings, restore_settings
from realtime_timing import RealtimeTiming
from test_block_benchmark import BenchmarkHarness, fake_settings

ROOT = Path(__file__).resolve().parents[1]
PROTECT = "子音・息の保護"


class FadeLongerThanBlockRunsAtBlockLength(unittest.TestCase):
    def test_fade_is_clamped_to_the_block_in_10ms_steps(self):
        s = SimpleNamespace(fade_time=0.15, block_time=0.10)
        self.assertEqual(backend.effective_fade_time(s), 0.10)
        self.assertEqual(backend.effective_fade_time(SimpleNamespace(fade_time=0.04, block_time=0.1)), 0.04)
        self.assertEqual(backend.effective_fade_time(SimpleNamespace(fade_time=0.15, block_time=0.125)), 0.12)
        for rate in (40000, 44100, 48000):
            timing = RealtimeTiming.from_seconds(rate, 0.10, 2.5, backend.effective_fade_time(s), 0.0)
            self.assertEqual(timing.overlap, timing.block)

    def test_engine_uses_the_clamped_value(self):
        source = Path(backend.__file__).read_text(encoding="utf-8-sig")
        start = source.index("timing = RealtimeTiming.from_seconds(")
        self.assertIn("effective_fade_time(settings)", source[start:start + 200])


class UnsupportedSampleRate(unittest.TestCase):
    def test_rates_without_exact_10ms_steps_are_rejected_clearly(self):
        for rate in (22050, 11025):
            with self.assertRaises(backend.BackendError) as raised:
                backend.check_stream_samplerate(rate)
            self.assertIn(str(rate), str(raised.exception))
        for rate in (16000, 32000, 40000, 44100, 48000, 88200, 96000):
            backend.check_stream_samplerate(rate)
        source = Path(backend.__file__).read_text(encoding="utf-8-sig")
        self.assertIn("check_stream_samplerate(self.samplerate)", source)

    def test_message_is_translated(self):
        from ui_i18n import set_language, tr
        self.addCleanup(set_language, "ja_JP")
        set_language("en_US")
        text = tr(backend.UNSUPPORTED_RATE_MESSAGE.format(rate=22050))
        self.assertIn("22050", text)
        self.assertNotEqual(text, backend.UNSUPPORTED_RATE_MESSAGE.format(rate=22050))


class OldSavesWithoutProtect(unittest.TestCase):
    def test_restores_off_even_when_the_screen_defaults_hold_another_value(self):
        defaults = factory_settings()
        defaults["parameters"][PROTECT] = 100
        old = factory_settings()
        del old["parameters"][PROTECT]
        restored = restore_settings(encode_settings(old), defaults)
        self.assertEqual(restored["parameters"][PROTECT], 0)
        saved = factory_settings()
        saved["parameters"][PROTECT] = 40
        self.assertEqual(restore_settings(encode_settings(saved), defaults)["parameters"][PROTECT], 40)
        # No saved settings at all: a new model still starts from the screen values.
        self.assertEqual(restore_settings(None, defaults)["parameters"][PROTECT], 100)


class BenchmarkRefusesAMissingDpdfnet(BenchmarkHarness):
    def test_load_fails_when_dpdfnet_was_asked_but_did_not_start(self):
        settings, temp = fake_settings(dpdfnet_enabled=True)
        self.addCleanup(temp.cleanup)
        bench = bench_mod.BlockBenchmark(settings)
        bench.engine.input_enhancer = None
        with self.assertRaises(backend.BackendError) as raised:
            bench.load()
        self.assertEqual(str(raised.exception), bench_mod.DPDFNET_UNAVAILABLE)

    def test_rebuild_checks_again(self):
        settings, temp = fake_settings(dpdfnet_enabled=True)
        self.addCleanup(temp.cleanup)
        bench = bench_mod.BlockBenchmark(settings)
        bench.engine.input_enhancer = object()
        self.assertTrue(bench.load())
        bench.engine.input_enhancer = None
        with self.assertRaises(backend.BackendError):
            bench.measure(0.2, 3)

    def test_off_means_no_check(self):
        bench = bench_mod.BlockBenchmark(self.settings)
        bench.engine.input_enhancer = None
        self.assertTrue(bench.load())


class ReleaseModelWaitsForTheLoad(unittest.TestCase):
    def controller(self):
        c = backend.RealtimeBackendController.__new__(backend.RealtimeBackendController)
        c.engine = SimpleNamespace(is_running=False, _closing_stream=False)
        c._starting = False
        c._preloading = True
        c._model_worker_active = False
        c._preload_thread = None
        c.stop = MagicMock(side_effect=lambda: setattr(c, "_preloading", False))
        c.reset_for_settings_restore = MagicMock()
        return c

    def test_cancels_then_waits_for_the_worker_before_releasing(self):
        c = self.controller()
        order = []
        worker = threading.Thread(target=lambda: (time.sleep(0.3), order.append("load ended")))
        worker.start()
        c._thread = worker
        c.reset_for_settings_restore.side_effect = lambda: order.append("released")
        self.assertTrue(c.release_model(timeout=5))
        c.stop.assert_called_once()
        self.assertEqual(order, ["load ended", "released"])

    def test_gives_up_without_releasing_while_the_load_is_still_alive(self):
        c = self.controller()
        gate = threading.Event()
        worker = threading.Thread(target=gate.wait)
        worker.start()
        self.addCleanup(lambda: (gate.set(), worker.join()))
        c._thread = worker
        self.assertFalse(c.release_model(timeout=0.2))
        c.reset_for_settings_restore.assert_not_called()

    def test_never_while_converting(self):
        c = self.controller()
        c._thread = None
        c.engine.is_running = True
        self.assertFalse(c.release_model(timeout=0.1))
        c.reset_for_settings_restore.assert_not_called()


class FileModeEntryFreesTheRealtimeModel(unittest.TestCase):
    def setUp(self):
        import test_model_settings as fixtures
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.w = self.fixture.window
        import main_window
        self.messages = []
        p = patch.object(main_window.AppMessageDialog, "exec", lambda d: self.messages.append(d.windowTitle()) or 1)
        p.start()
        self.addCleanup(p.stop)

    def test_entry_releases_first(self):
        with patch.object(self.w.backend_controller, "release_model", return_value=True) as release:
            self.assertTrue(self.w.enter_file_mode())
        release.assert_called_once()
        self.assertTrue(self.w._file_mode_active())

    def test_entry_is_refused_while_a_load_cannot_be_stopped(self):
        with patch.object(self.w.backend_controller, "release_model", return_value=False):
            self.assertFalse(self.w.enter_file_mode())
        self.assertFalse(self.w._file_mode_active())
        self.assertEqual(self.messages, ["ファイル変換モード"])



class RealControllerReleaseModel(unittest.TestCase):
    def test_idle_controller_frees_the_model_and_forgets_the_preload(self):
        from PySide6.QtCore import QCoreApplication
        QCoreApplication.instance() or QCoreApplication([])
        c = self.c = backend.RealtimeBackendController()
        c._metrics_timer.stop()
        self.addCleanup(c._restart_timer.stop)
        c.engine.rvc = object()
        c._preload_signature = ("model",)
        with patch.object(backend, "_harvest_pool", MagicMock()):
            self.assertTrue(c.release_model(timeout=2))
        self.assertIsNone(c.engine.rvc)
        self.assertIsNone(c._preload_signature)


class DecodeAudioSeesTheQuitSignal(unittest.TestCase):
    def test_soundfile_path_raises_media_cancelled(self):
        import soundfile as sf
        import file_conversion as conversion
        from file_media import MediaCancelled
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "long.wav"
            sf.write(str(path), np.zeros(16000 * 25, dtype=np.float32), 16000)
            quit_event = threading.Event()
            quit_event.set()
            with self.assertRaises(MediaCancelled):
                conversion.decode_audio(str(path), 16000, cancel=quit_event)
            audio = conversion.decode_audio(str(path), 16000, cancel=threading.Event())
            self.assertEqual(len(audio), 16000 * 25)

    def test_pyav_fallback_gets_the_signal_and_is_not_wrapped(self):
        import file_conversion as conversion
        from file_media import MediaCancelled
        seen = {}

        def fake_decode(path, rate=16000, cancel=None, **_):
            seen["cancel"] = cancel
            raise MediaCancelled()

        quit_event = threading.Event()
        with patch.object(conversion, "_read_soundfile", side_effect=RuntimeError("not soundfile")), \
                patch.object(conversion, "decode", fake_decode), self.assertRaises(MediaCancelled):
            conversion.decode_audio("x.mp3", 16000, cancel=quit_event)
        self.assertIs(seen["cancel"], quit_event)


class FileOutputKeepsFloatPrecision(unittest.TestCase):
    def test_pipeline_float_output_keeps_values_below_one_pcm16_step(self):
        try:
            from infer.modules.vc.pipeline import Pipeline
        except ImportError as exc:  # faiss/librosa/parselmouth live in the app runtime
            self.skipTest(str(exc))
        config = SimpleNamespace(x_pad=1, x_query=6, x_center=38, x_max=41, is_half=False, device="cpu")
        p = Pipeline(32000, config)
        p.vc = lambda *args: np.full(32000 * 3, 1e-6, dtype=np.float32)
        audio = (np.sin(np.arange(16000) * .1) * .1).astype(np.float32)
        args = (None, None, 0, audio, "probe", [0, 0, 0], 0, "rmvpe", "", 0, 0, 3, 32000, 0, 1., "v2", .5, None)
        floats = p.pipeline(*args, float_output=True)
        self.assertEqual(floats.dtype, np.float32)
        self.assertTrue(np.allclose(floats, 1e-6))
        self.assertEqual(p.pipeline(*args).dtype, np.int16)  # the WebUI path is unchanged

    def test_file_conversion_asks_for_float_output(self):
        source = (ROOT / "rvc_ui_layout_prototype" / "file_conversion.py").read_text(encoding="utf-8")
        self.assertIn("float_output=True", source)
        pipeline = (ROOT / "infer" / "modules" / "vc" / "pipeline.py").read_text(encoding="utf-8-sig")
        self.assertIn("float_output=False", pipeline)


class RecommendBlockToolCommandLine(unittest.TestCase):
    def test_config_does_not_see_the_tool_options(self):
        sys.path.insert(0, str(ROOT / "tools"))
        self.addCleanup(sys.path.remove, str(ROOT / "tools"))
        import recommend_block as tool
        seen = {}

        def stop(state):
            seen["argv"] = list(sys.argv)
            raise SystemExit(0)

        argv = ["recommend_block.py", "--data-root", "x", "--model", "m"]
        with patch.object(sys, "argv", list(argv)), patch.object(tool, "load_state", return_value={}), \
                patch.object(tool.RealtimeSettings, "from_state", side_effect=stop), self.assertRaises(SystemExit):
            tool.main(argv[1:])
        self.assertEqual(seen["argv"], argv[:1])


if __name__ == "__main__":
    unittest.main()
