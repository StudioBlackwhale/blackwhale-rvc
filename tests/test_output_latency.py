import math
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "rvc_ui_layout_prototype"))
import realtime_backend as backend
import test_model_settings as model_tests
from ui_i18n import set_language, retranslate_tree
from PySide6.QtGui import QFontDatabase


def timing(adc=100.0, current=100.85, dac=101.34):
    return SimpleNamespace(inputBufferAdcTime=adc, currentTime=current, outputBufferDacTime=dac)


class OutputLatencyTests(unittest.TestCase):
    def setUp(self):
        self.engine = backend.HeadlessRealtimeEngine()
        self.engine.settings = SimpleNamespace(output_enabled=True, monitor_enabled=False, block_time=0.85)
        self.engine._running = True
        self.engine.samplerate = 48000
        self.engine.context_tail_frame = 9600
        self.engine.sola_search_frame = 480
        self.engine._sola_offset = 0
        self.engine.input_enhancer = SimpleNamespace(latency_seconds=0.06)

    def measure(self, times=None, status=None):
        self.engine._update_delay_time(times or timing(), status)
        self.engine._emit_metrics(100, 3)
        return self.engine.take_latest_metrics()[-1]

    def test_uses_callback_timing_not_static_capacity_or_compute_duration(self):
        self.engine.stream = SimpleNamespace(latency=(90.0, 99.0))
        self.assertEqual(self.measure(), 1610)
        self.engine.settings.block_time = 2.0
        self.engine._emit_metrics(900, 200)
        self.assertEqual(self.engine.take_latest_metrics()[-1], 1610)

    def test_details_split_io_interval_from_total_without_adding_compute_time(self):
        self.assertEqual(self.measure(), 1610)
        self.assertEqual(self.engine._latest_latency_details, (1340, 1610))
        self.engine._emit_metrics(999, 888)
        self.assertEqual(self.engine._latest_latency_details, (1340, 1610))
        self.engine._update_delay_time()
        self.assertEqual(self.engine.take_latest_metrics()[-1], -1)
        self.assertEqual(self.engine._latest_latency_details, (-1, -1))

    def test_uses_actual_frame_alignment_and_subtracts_sola_offset(self):
        self.engine._sola_offset = 240
        self.assertEqual(self.measure(), 1605)
        self.engine.context_tail_frame = 1920
        self.assertEqual(self.measure(), 1445)

    def test_only_fixed_enhancer_delay_is_added(self):
        self.assertEqual(self.measure(), 1610)
        self.engine.input_enhancer = None
        self.assertEqual(self.measure(), 1550)

    def test_missing_invalid_and_inconsistent_timestamps_are_unknown(self):
        invalid = [None, object(), timing(adc=0), timing(dac=0),
                   timing(adc=101), timing(dac=100), timing(current=102)]
        for field in ("inputBufferAdcTime", "currentTime", "outputBufferDacTime"):
            for value in (math.nan, math.inf, -math.inf, "bad", None):
                item = timing()
                setattr(item, field, value)
                invalid.append(item)
        for value in invalid:
            with self.subTest(value=value):
                self.measure()
                self.engine._update_delay_time(value)
                self.assertIsNone(self.engine.delay_time)
                self.assertEqual(self.engine.take_latest_metrics()[-1], -1)

    def test_missing_alignment_is_unknown_instead_of_assuming_zero(self):
        for value in (None, -1, 481, math.nan):
            with self.subTest(value=value):
                self.engine._sola_offset = value
                self.assertEqual(self.measure(), -1)

    def test_stream_discontinuity_invalidates_until_next_good_block(self):
        self.assertEqual(self.measure(), 1610)
        self.assertEqual(self.measure(status=True), -1)
        self.assertEqual(self.measure(), 1610)

    def test_stale_value_expires_without_another_callback(self):
        with patch.object(backend.time, "perf_counter", return_value=10.0):
            self.assertEqual(self.measure(), 1610)
        with patch.object(backend.time, "perf_counter", return_value=11.71):
            self.assertEqual(self.engine.take_latest_metrics()[-1], -1)
            self.assertIsNone(self.engine.take_latest_metrics())

    def test_stop_reset_and_disabled_main_route_do_not_keep_last_value(self):
        self.measure()
        self.engine._running = False
        self.assertEqual(self.engine.take_latest_metrics()[-1], -1)
        self.engine._running = True
        self.measure()
        self.engine.settings.output_enabled = False
        self.engine.settings.monitor_enabled = True
        self.assertEqual(self.engine.take_latest_metrics()[-1], -1)
        self.assertEqual(self.measure(), -1)
        self.engine.settings.output_enabled = True
        self.engine._update_delay_time()
        self.assertEqual(self.engine.take_latest_metrics()[-1], -1)
        self.assertEqual(self.measure(), 1610)

    def test_callback_preserves_single_inference_and_identical_fanout_audio(self):
        self.engine.input_enhancer = None
        self.engine.settings.monitor_enabled = True
        self.engine.monitor_output = MagicMock()
        source = np.arange(16, dtype=np.float32).reshape(8, 2)
        converted = source + 42
        destination = np.empty_like(source)

        def process(audio, settings):
            self.engine._sola_offset = 240
            return converted

        self.engine._process_rvc_block = MagicMock(side_effect=process)
        with patch.object(backend, "np", np):
            self.engine.audio_callback(source, destination, 8, timing(), None)
        self.engine._process_rvc_block.assert_called_once()
        np.testing.assert_array_equal(destination, converted)
        np.testing.assert_array_equal(self.engine.monitor_output.feed.call_args.args[0], converted)
        self.assertEqual(self.engine.take_latest_metrics()[-1], 1545)

    def test_processing_failure_invalidates_previously_valid_latency(self):
        self.measure()
        self.engine._process_pre_rvc_audio = MagicMock(side_effect=RuntimeError("test failure"))
        destination = np.ones((8, 2), dtype=np.float32)
        with patch.object(backend, "np", np):
            self.engine.audio_callback(destination.copy(), destination, 8, timing(), None)
        np.testing.assert_array_equal(destination, 0)
        self.assertIn("test failure", self.engine.take_runtime_error())
        self.assertEqual(self.engine.take_latest_metrics()[-1], -1)

    def test_alignment_matches_actual_synthesis_crop_and_sola_slice(self):
        import torch
        import torch.nn.functional as functional

        engine = self.engine
        engine.zc = 480
        engine.block_frame = 4800
        engine.block_frame_16k = 1600
        engine.extra_frame = 24000
        engine.sola_buffer_frame = 1920
        engine.channels = 2
        engine.config = SimpleNamespace(device="cpu")
        total = engine.extra_frame + engine.context_tail_frame + engine.sola_search_frame + engine.block_frame
        engine.input_wav = torch.arange(-total, 0, dtype=torch.float32)
        engine.input_wav_res = torch.zeros(160 * (total // engine.zc))
        engine.sola_buffer = torch.zeros(engine.sola_buffer_frame)
        engine.sola_den_kernel = torch.ones(1, 1, engine.sola_buffer_frame)
        engine.fade_in_window = torch.ones(engine.sola_buffer_frame)
        engine.fade_out_window = torch.zeros(engine.sola_buffer_frame)
        engine.resampler = object()
        engine.resampler2 = None
        engine.output_denoiser = None
        engine.skip_head = engine.extra_frame // engine.zc
        engine.return_length = (engine.block_frame + engine.sola_buffer_frame + engine.sola_search_frame) // engine.zc
        engine.settings.threhold = -70
        engine.settings.rms_mix_rate = 1.0
        engine.settings.use_pv = False
        engine.settings.f0method = "rmvpe"
        engine.rvc = SimpleNamespace(infer=MagicMock(side_effect=lambda *args:
            engine.input_wav[engine.extra_frame:engine.extra_frame + engine.return_length * engine.zc].clone()))
        engine._run_resampler = lambda _, __, audio: torch.zeros(160 * (audio.shape[-1] // engine.zc))
        source = np.arange(engine.block_frame, dtype=np.float32)
        with patch.multiple(backend, torch=torch, F=functional, np=np), \
                patch.object(torch, "argmax", return_value=torch.tensor(240)), \
                patch.object(backend.sys, "platform", "win32"):
            output = engine._process_rvc_block(source, engine.settings)
        displacement = engine.context_tail_frame + engine.sola_search_frame - 240
        np.testing.assert_array_equal(output[:, 0], source - displacement)
        engine.rvc.infer.assert_called_once()
        self.assertEqual(engine._sola_offset, 240)

    def test_busy_callback_invalidates_without_waiting_or_changing_routing(self):
        self.measure()
        self.engine.processing_lock = MagicMock()
        self.engine.processing_lock.acquire.return_value = False
        destination = np.ones((8, 2), dtype=np.float32)
        self.engine.audio_callback(destination.copy(), destination, 8, timing(), None)
        self.engine.processing_lock.acquire.assert_called_once_with(blocking=False)
        np.testing.assert_array_equal(destination, 0)
        self.assertEqual(self.engine.take_latest_metrics()[-1], -1)


class OutputLatencyUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        model_tests.ModelSettingsUiTests.setUpClass()
        # Qt's offscreen plugin does not discover per-user Windows fonts.
        font_dir = Path.home() / "AppData/Local/Microsoft/Windows/Fonts"
        cls._font_ids = []
        for path in font_dir.glob("Pretendard-*.otf"):
            cls._font_ids.append(QFontDatabase.addApplicationFont(str(path)))

    @classmethod
    def tearDownClass(cls):
        for font_id in cls._font_ids:
            if font_id >= 0:
                QFontDatabase.removeApplicationFont(font_id)

    def setUp(self):
        self.fixture = model_tests.ModelSettingsUiTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.window = self.fixture.window
        self.addCleanup(set_language, "ja_JP")

    def test_language_switch_preserves_value_and_translates_tooltip(self):
        self.window._on_processing_status_changed("running", "", True)
        self.window._on_backend_metrics(100, 3, 60, 1610)
        for language, expected, tooltip in (
                ("ko_KR", "총 지연\n약 1610ms", "추정"),
                ("en_US", "Total delay\n~1610ms", "Estimated"),
                ("ja_JP", "総遅延\n約1610ms", "推定")):
            with self.subTest(language=language):
                set_language(language)
                retranslate_tree(self.window)
                self.assertEqual(self.window.footer_delay_label.text(), expected)
                self.assertIn(tooltip, self.window.footer_delay_label.toolTip())

    def test_idle_loading_starting_stalled_and_errors_clear_old_value(self):
        for state in ("idle", "loading", "starting", "stopping", "stalled", "error"):
            with self.subTest(state=state):
                self.window._on_processing_status_changed("running", "", True)
                self.window._on_backend_metrics(100, 0, 0, 1610)
                self.window._on_processing_status_changed(state, "", False)
                self.assertIn("--", self.window.footer_delay_label.text())
                self.window._on_backend_metrics(100, 0, 0, 1610)
                self.assertIn("--", self.window.footer_delay_label.text())

    def test_unknown_callback_value_is_not_rendered_as_zero(self):
        self.window._on_processing_status_changed("running", "", True)
        self.window._on_backend_metrics(100, 0, 0, -1)
        self.assertIn("--", self.window.footer_delay_label.text())

    def test_digits_do_not_shift_any_metric_column(self):
        self.window.show()
        self.fixture.app.processEvents()
        self.window.resize(1180, 850)
        self.window._on_processing_status_changed("running", "", True)
        labels = (self.window.footer_inference_label, self.window.footer_io_delay_label,
                  self.window.footer_delay_label)
        for language in ("ko_KR", "ja_JP", "en_US"):
            set_language(language)
            retranslate_tree(self.window)
            self.fixture.app.processEvents()
            positions = [label.geometry() for label in labels]
            for digits in (9, 99, 100, 999, 1000, 9999, 10000, -1):
                self.window._on_backend_metrics(max(0, digits), 0, 0, digits)
                self.window._on_latency_details(digits, digits)
                self.fixture.app.processEvents()
                self.assertEqual([label.geometry() for label in labels], positions)

    def test_detail_values_are_distinct_and_cleared_together(self):
        self.window._on_processing_status_changed("running", "", True)
        self.window._on_backend_metrics(100, 3, 60, 1610)
        self.window._on_latency_details(1340, 1610)
        self.assertIn("1340", self.window.footer_io_delay_label.text())
        self.assertIn("1610", self.window.footer_delay_label.text())
        self.window._on_processing_status_changed("stalled", "", True)
        for label in (self.window.footer_io_delay_label, self.window.footer_delay_label):
            self.assertIn("--", label.text())

    def test_latency_and_inference_fit_footer_at_supported_window_sizes(self):
        self.window.show()
        self.fixture.app.processEvents()
        self.window._on_processing_status_changed("running", "", True)
        self.window._on_backend_metrics(100, 3, 60, 12345)
        self.window._on_latency_details(12000, 12345)
        for language in ("ko_KR", "ja_JP", "en_US"):
            set_language(language)
            retranslate_tree(self.window)
            for width, height in ((980, 620), (1440, 1000)):
                with self.subTest(language=language, width=width):
                    self.window.resize(width, height)
                    self.fixture.app.processEvents()
                    for label in (self.window.footer_delay_label, self.window.footer_inference_label,
                                  self.window.footer_io_delay_label):
                        self.assertLessEqual(max(label.fontMetrics().horizontalAdvance(line) for line in label.text().splitlines()), label.width())
                        self.assertLessEqual(label.fontMetrics().height(), label.height())
                    self.assertFalse(self.window.footer_delay_label.geometry().intersects(
                        self.window.footer_inference_label.geometry()))
                    self.assertEqual(self.window.footer_delay_label.y(), self.window.footer_inference_label.y())
                    self.assertEqual(self.window.footer_delay_label.y(), self.window.footer_io_delay_label.y())
                    self.assertFalse(self.window.footer_metrics_group.geometry().intersects(
                        self.window.footer_control_group.geometry()))
                    self.assertTrue(self.window.footer_frame.rect().contains(
                        self.window.footer_metrics_group.geometry()))


if __name__ == "__main__":
    unittest.main()
