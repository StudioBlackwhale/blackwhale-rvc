import os
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "rvc_ui_layout_prototype")]

import numpy as np
from PySide6.QtGui import QAccessible, QAccessibleActionInterface
from PySide6.QtWidgets import QApplication
import main_window
import realtime_backend as backend
import test_model_settings as model_tests
from test_output_fanout import FakeStream
from rvc_ui_layout_prototype.processing_status import ProcessingStatusTracker


class ProcessingStatusTests(unittest.TestCase):
    def setUp(self):
        self.tracker = ProcessingStatusTracker()
        self.stream = object()

    def observe(self, now=0.0, **values):
        args = dict(phase="streaming", stream=self.stream, active=True,
                    output_samples=0, input_samples=0, block_seconds=0.65)
        args.update(values)
        return self.tracker.observe(now=now, **args)

    def test_idle_loading_and_prepared_stream_start_are_distinct(self):
        for phase in ("idle", "loading", "starting"):
            self.assertEqual(self.observe(phase=phase), (phase, ""))

    def test_active_stream_without_completed_block_is_only_starting(self):
        self.assertEqual(self.observe()[0], "starting")
        self.assertEqual(self.observe(9, input_samples=0)[0], "starting")

    def test_zero_volume_or_zero_ms_does_not_affect_progress(self):
        self.assertEqual(self.observe(output_samples=32, input_samples=32), ("running", ""))
        self.assertEqual(self.observe(4, output_samples=64, input_samples=64), ("running", ""))

    def test_missing_first_callback_reports_input_stall(self):
        self.observe()
        status, reason = self.observe(10)
        self.assertEqual(status, "stalled")
        self.assertIn("入力音声の受信", reason)

    def test_input_advances_but_inference_does_not_complete(self):
        self.observe(output_samples=32, input_samples=32)
        status, reason = self.observe(5, output_samples=32, input_samples=64)
        self.assertEqual(status, "stalled")
        self.assertIn("変換済み音声", reason)

    def test_single_hung_callback_retains_pending_input_diagnosis(self):
        self.observe(output_samples=32, input_samples=64)
        status, reason = self.observe(6, output_samples=32, input_samples=64)
        self.assertEqual(status, "stalled")
        self.assertIn("前処理・推論", reason)

    def test_no_further_callbacks_after_success_report_stall(self):
        self.observe(output_samples=32, input_samples=32)
        self.assertEqual(self.observe(5, output_samples=32, input_samples=32)[0], "stalled")

    def test_large_blocks_have_proportionate_timeout(self):
        self.observe(block_seconds=4, output_samples=32, input_samples=32)
        self.assertEqual(self.observe(15, block_seconds=4, output_samples=32, input_samples=32)[0], "running")
        self.assertEqual(self.observe(16, block_seconds=4, output_samples=32, input_samples=32)[0], "stalled")

    def test_large_first_block_has_longer_startup_grace(self):
        self.observe(block_seconds=4)
        self.assertEqual(self.observe(23, block_seconds=4)[0], "starting")
        self.assertEqual(self.observe(24, block_seconds=4)[0], "stalled")

    def test_progress_resuming_clears_stall_without_restart(self):
        self.observe(output_samples=32, input_samples=32)
        self.assertEqual(self.observe(6, output_samples=32, input_samples=32)[0], "stalled")
        self.assertEqual(self.observe(7, output_samples=64, input_samples=64), ("running", ""))

    def test_replaced_stream_does_not_inherit_old_running_state(self):
        self.observe(output_samples=32, input_samples=32)
        self.stream = object()
        self.assertEqual(self.observe(20)[0], "starting")

    def test_disconnection_latches_error_until_explicit_reset(self):
        self.observe(output_samples=32, input_samples=32)
        status, reason = self.observe(1, active=False)
        self.assertEqual(status, "error")
        self.assertTrue(reason)
        self.assertEqual(self.observe(2, phase="idle"), (status, reason))
        self.tracker.reset()
        self.assertEqual(self.observe(3, phase="idle"), ("idle", ""))

    def test_unexpected_stream_loss_is_not_idle(self):
        self.observe(output_samples=32, input_samples=32)
        self.assertEqual(self.observe(1, phase="idle")[0], "error")

    def test_loading_timeout_does_not_claim_success_or_stop_loading(self):
        self.observe(phase="loading")
        self.assertEqual(self.observe(119, phase="loading")[0], "loading")
        self.assertEqual(self.observe(120, phase="loading")[0], "stalled")
        self.assertEqual(self.observe(121, phase="starting"), ("starting", ""))

    def test_device_start_timeout(self):
        self.observe(phase="starting")
        self.assertEqual(self.observe(15, phase="starting")[0], "stalled")

    def test_failure_cannot_be_overwritten_by_late_loading_or_idle(self):
        self.tracker.fail("model missing")
        for phase in ("idle", "loading", "starting", "streaming"):
            self.assertEqual(self.observe(phase=phase), ("error", "model missing"))


class ControllerStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.controller = backend.RealtimeBackendController()
        self.controller._metrics_timer.stop()
        self.controller._restart_timer.stop()
        self.engine = self.controller.engine
        self.events = []
        self.controller.processing_status_changed.connect(lambda *args: self.events.append(args))
        self.addCleanup(self.engine.stop)
        self.addCleanup(self.controller.deleteLater)

    def refresh(self, now=0):
        with patch.object(backend.time, "monotonic", return_value=now):
            self.controller.refresh_processing_status()
        return self.events[-1]

    def streaming(self):
        self.engine.stream = FakeStream()
        self.engine.stream.start()
        self.engine._running = True
        self.engine._stream_started = True
        self.engine.samplerate = 48000
        self.engine.block_frame = 32

    def test_preloading_then_starting_uses_real_prepared_signature(self):
        self.controller._preloading = True
        self.assertEqual(self.refresh()[0], "loading")
        self.controller._starting = True
        self.controller._status_target_signature = ("test",)
        self.assertEqual(self.refresh()[0], "loading")
        self.controller._preloading = False
        self.assertEqual(self.refresh()[0], "loading")
        self.engine._prepared_signature = ("test",)
        self.assertEqual(self.refresh()[0], "starting")

    def test_started_signal_is_not_proof_of_processed_audio(self):
        self.streaming()
        self.controller.started.emit()
        self.assertEqual(self.refresh(), ("starting", "", True))
        self.engine._final_output_total_samples = 32
        self.engine._microphone_input_total_samples = 32
        self.assertEqual(self.refresh(1), ("running", "", True))

    def test_observation_does_not_change_engine_or_trigger_restart(self):
        self.streaming()
        self.engine._final_output_total_samples = 32
        self.engine._microphone_input_total_samples = 32
        with patch.object(self.engine, "start") as start, \
                patch.object(self.engine, "stop") as stop, \
                patch.object(self.engine, "update_settings") as update:
            self.refresh()
            self.assertEqual(self.refresh(6)[0], "stalled")
            start.assert_not_called()
            stop.assert_not_called()
            update.assert_not_called()

    def test_error_persists_after_stopped_signal(self):
        self.controller.error.emit("device missing")
        self.controller.stopped.emit()
        self.assertEqual(self.refresh()[:2], ("error", "device missing"))
        self.controller.stop()
        self.assertEqual(self.refresh()[0], "idle")

    def test_preload_failure_is_visible(self):
        self.controller.preload({"model_path": "missing-status-test.pth"})
        self.assertEqual(self.refresh()[0], "error")
        self.assertIn("missing-status-test.pth", self.events[-1][1])

    def test_no_model_at_startup_stays_idle(self):
        self.controller.preload({})
        self.assertEqual(self.refresh(), ("idle", "", False))

    def test_start_validation_failure_is_visible(self):
        self.controller.start({})
        self.assertEqual(self.refresh()[0], "error")

    def test_stopping_loading_cannot_be_reported_as_running(self):
        self.controller._preloading = True
        self.controller._starting = True
        self.controller._model_worker_active = True
        self.controller.stop()
        self.assertEqual(self.refresh()[0], "stopping")
        self.assertFalse(self.controller._preloading)
        self.assertFalse(self.controller._starting)
        self.controller._model_worker_active = False
        self.assertEqual(self.refresh()[0], "idle")

    def test_monitor_failure_does_not_mark_main_conversion_failed(self):
        self.streaming()
        self.engine._final_output_total_samples = 32
        self.engine.monitor_error = "monitor disconnected"
        self.assertEqual(self.refresh()[0], "running")

    def test_active_property_exception_reports_actual_reason(self):
        class BrokenStream(FakeStream):
            @property
            def active(self):
                raise RuntimeError("unplugged")

            @active.setter
            def active(self, value):
                pass
        self.streaming()
        self.engine.stream = BrokenStream()
        self.assertEqual(self.refresh()[:2], ("error", "unplugged"))

    def test_status_emits_only_on_change_not_every_audio_block(self):
        self.streaming()
        self.engine._final_output_total_samples = 32
        self.refresh()
        for i in range(1, 30):
            self.engine._final_output_total_samples += 32
            self.refresh(i)
        self.assertEqual(len(self.events), 1)

    def test_silent_audio_callback_runs_once_and_reports_running(self):
        self.streaming()
        self.engine.settings = MagicMock(output_enabled=True, monitor_enabled=False,
                                         input_muted=False, output_muted=False,
                                         input_gain_db=0.0, output_gain_db=0.0)
        self.engine._process_rvc_block = MagicMock(return_value=np.zeros((32, 2), dtype=np.float32))
        # This unit bypasses prepare(), which normally loads NumPy for the callback.
        with patch.object(backend, "np", np), \
                patch.object(backend, "fast_to_mono", side_effect=lambda audio: audio[:, 0]):
            self.engine.audio_callback(np.zeros((32, 2), dtype=np.float32),
                                       np.empty((32, 2), dtype=np.float32), 32, None, None)
        self.assertIsNone(self.engine.take_runtime_error())
        self.engine._process_rvc_block.assert_called_once()
        self.assertEqual(self.refresh()[0], "running")

    def test_runtime_callback_error_is_published_with_original_reason(self):
        self.streaming()
        self.engine._queue_runtime_error("RuntimeError: GPU unavailable")
        with patch.object(self.engine, "performance_snapshot", return_value={}):
            self.controller._flush_metrics()
        self.assertEqual(self.events[-1][:2], ("error", "RuntimeError: GPU unavailable"))
        self.assertFalse(self.engine.is_running)

    def test_closed_stream_is_detected_by_existing_health_check(self):
        self.streaming()
        self.engine.stream.active = False
        with patch.object(self.engine, "performance_snapshot", return_value={}):
            self.controller._flush_metrics()
        self.assertEqual(self.events[-1][0], "error")
        self.assertIn("切断", self.events[-1][1])

    def test_retry_clears_previous_failure_but_still_requires_progress(self):
        self.controller.error.emit("previous error")
        self.controller._begin_processing_status()
        self.streaming()
        self.assertEqual(self.refresh(), ("starting", "", True))
        self.engine._final_output_total_samples = 32
        self.assertEqual(self.refresh(1), ("running", "", True))


class StatusUiTests(unittest.TestCase):
    setUpClass = classmethod(model_tests.ModelSettingsUiTests.setUpClass.__func__)
    setUp = model_tests.ModelSettingsUiTests.setUp
    create_window = model_tests.ModelSettingsUiTests.create_window
    destroy_windows = model_tests.ModelSettingsUiTests.destroy_windows

    def test_mouse_click_dispatches_start_once_without_claiming_running(self):
        controller = self.window.backend_controller
        controller.reset_mock()
        self.window.footer_action_button.click()
        controller.start.assert_called_once()
        self.assertFalse(self.window.is_converting)
        self.assertNotEqual(self.window.footer_status_label.text(), "変換中")

    def test_accessibility_toggle_dispatches_start_once(self):
        controller = self.window.backend_controller
        controller.reset_mock()
        action = QAccessible.queryAccessibleInterface(self.window.footer_action_button).actionInterface()
        action.doAction(QAccessibleActionInterface.toggleAction())
        controller.start.assert_called_once()
        self.assertFalse(self.window.is_converting)

    def test_backend_status_updates_never_dispatch_settings_or_commands(self):
        controller = self.window.backend_controller
        controller.reset_mock()
        for state, active in (("loading", True), ("starting", True), ("running", True),
                              ("stalled", True), ("error", False), ("idle", False)):
            self.window._on_processing_status_changed(state, "reason" if state in ("error", "stalled") else "", active)
            self.assertEqual(self.window.is_converting, state == "running")
        controller.start.assert_not_called()
        controller.stop.assert_not_called()
        controller.update.assert_not_called()

    def test_model_refresh_and_resize_do_not_overwrite_state(self):
        self.window._on_processing_status_changed("loading", "", True)
        self.window.update_current_model()
        self.window.update_responsive_layout(980, 620)
        self.assertEqual(self.window.footer_status_label.text(), "読込中")

    def test_error_survives_model_refresh_and_is_visible_without_dialog(self):
        self.window._on_processing_status_changed("error", "Traceback\ninput missing", False)
        self.window.update_current_model()
        self.assertEqual(self.window.footer_status_label.text(), "エラー")
        self.assertFalse(self.window.processing_detail_label.isHidden())
        expected = main_window.tr("音声処理に失敗しました。詳細はログを確認してください。")
        self.assertIn(expected, self.window.processing_detail_label._full_text)
        self.assertEqual(self.window.processing_detail_label.toolTip(), expected)

    def test_monitor_status_cannot_overwrite_processing_failure(self):
        self.window._on_processing_status_changed("error", "input missing", False)
        self.window._on_monitor_status("monitor missing")
        self.window._on_monitor_status("")
        self.assertIn("input missing", self.window.processing_detail_label._full_text)

    def test_monitor_only_failure_remains_visible_without_stopping_conversion(self):
        self.window._on_processing_status_changed("running", "", True)
        self.window._on_monitor_status("monitor disconnected")
        self.window.statusBar().showMessage("settings saved", 4000)
        self.assertTrue(self.window.is_converting)
        self.assertIn("monitor disconnected", self.window.processing_detail_label._full_text)
        self.assertFalse(self.window.processing_detail_label.isHidden())
        self.window._on_monitor_status("")
        self.assertTrue(self.window.processing_detail_label.isHidden())

    def test_japanese_and_korean_status_and_reason_retranslate(self):
        reason = "オーディオデバイスが切断されたか、ストリームが停止しました。"
        self.window._on_processing_status_changed("error", reason, False)
        self.window.on_language_changed(1)
        self.assertEqual(self.window.footer_status_label.text(), "오류")
        self.assertIn("연결이 끊겼거나", self.window.processing_detail_label._full_text)
        self.window.on_language_changed(0)
        self.assertEqual(self.window.footer_status_label.text(), "エラー")
        self.assertIn(reason, self.window.processing_detail_label._full_text)

    def test_failure_label_elides_and_keeps_plain_selectable_text(self):
        from PySide6.QtCore import Qt
        self.window._on_processing_status_changed("error", "<device> " * 50, False)
        label = self.window.processing_detail_label
        self.assertFalse(label.wordWrap())
        self.assertIn("<device> " * 50, label.toolTip())
        self.assertTrue(label.text().endswith("\u2026"))
        self.assertEqual(label.textFormat(), Qt.PlainText)
        self.assertTrue(label.textInteractionFlags() & Qt.TextSelectableByMouse)

    def test_loading_complete_signal_cannot_override_confirmed_conversion(self):
        self.window._on_processing_status_changed("running", "", True)
        self.window._on_backend_preloaded()
        self.assertTrue(self.window.is_converting)
        self.assertEqual(self.window.footer_status_label.text(), "変換中")

    def test_keyboard_space_dispatches_start_once(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        controller = self.window.backend_controller
        controller.reset_mock()
        QTest.keyClick(self.window.footer_action_button, Qt.Key_Space)
        controller.start.assert_called_once()
        self.assertFalse(self.window.is_converting)

    def test_stop_action_is_dispatched_once(self):
        self.window._on_processing_status_changed("running", "", True)
        controller = self.window.backend_controller
        controller.reset_mock()
        self.window.footer_action_button.click()
        controller.stop.assert_called_once()
        controller.start.assert_not_called()

    def test_error_detail_fits_minimum_and_wide_windows_in_both_languages(self):
        reason = "入力は受信していますが、変換済み音声が完成していません。前処理・推論または出力処理の応答を確認できません。"
        self.window.show()
        for language in (0, 1):
            self.window.language_combo.setCurrentIndex(language)
            for width, height in ((980, 620), (1440, 1000)):
                self.window.resize(width, height)
                self.window._on_processing_status_changed("stalled", reason, True)
                self.app.processEvents()
                detail = self.window.processing_detail_label
                self.assertEqual(self.window.width(), width)
                self.assertLessEqual(detail.geometry().bottom(), self.window.centralWidget().height())
                self.assertTrue(self.window.footer_track_widget.rect().contains(detail.geometry()))
                self.assertGreater(detail.y(), self.window.footer_status_label.geometry().bottom())
                self.assertIn(main_window.tr(reason), detail.toolTip())


if __name__ == "__main__":
    unittest.main()
