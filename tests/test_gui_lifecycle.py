"""Shutdown and device handoff checks. No microphone, driver or real tray is used."""
import os
import sys
from pathlib import Path
from threading import Event
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "rvc_ui_layout_prototype")]

from PySide6.QtWidgets import QApplication, QWidget
import block_recommend_dialog as recommend
import brand_background
import compute_dialog
import desktop_integration as desktop
import icon_assets
import onnx_cache_ui
from reference_ui import AudioJob
from test_development_restart import entry


class GuiLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.parent = QWidget()
        self.addCleanup(self.parent.deleteLater)

    def wait_for(self, condition):
        deadline = time.monotonic() + 4
        while not condition():
            self.app.processEvents()
            if time.monotonic() >= deadline:
                self.fail('timed out waiting for GUI worker')
            time.sleep(.005)

    def test_release_qt_caches_with_live_application(self):
        caches = (brand_background.curve_pixmap, icon_assets.application_icon,
                  icon_assets.caption_source, icon_assets.placeholder_pixmap)
        for cached, args in zip(caches, ((True,), (True,), (True,), (26, 1, True))):
            cached(*args)
            self.assertGreater(cached.cache_info().currsize, 0)
        with patch.object(onnx_cache_ui, 'shutdown_cache_jobs') as stop:
            entry._release_gui_resources()
        stop.assert_called_once()
        for cached in caches:
            self.assertEqual(cached.cache_info().currsize, 0)

    def test_early_result_cannot_finish_while_thread_is_active_or_override_quit(self):
        release = Event()
        job = MagicMock()
        job.run.return_value = SimpleNamespace(found=False, reason='no_passing_block')
        dialog = recommend.BlockRecommendDialog('test', SimpleNamespace(block_time=.5),
                                                lambda *_: job, self.parent)
        self.addCleanup(dialog.deleteLater)
        self.parent._recommendation_dialog = dialog
        tray = SimpleNamespace(
            window=self.parent, _exiting=False, quit_action=MagicMock(),
            app=MagicMock(), shutdown=MagicMock(), _confirm_quit=lambda: True)
        tray._finish_quit = lambda: desktop.TrayController._finish_quit(tray)
        tray._defer_measurement_exit = lambda: desktop.TrayController._defer_measurement_exit(tray)
        original = recommend.RecommendationWorker.run

        def slow_teardown(worker):
            original(worker)
            release.wait(3)

        with patch.object(recommend.RecommendationWorker, 'run', slow_teardown):
            dialog._start()
            worker = dialog.worker
            try:
                self.wait_for(lambda: dialog._outcome is not None)
                self.assertTrue(worker.isRunning())
                self.assertEqual(dialog._state, 'measuring')
                desktop.TrayController.quit(tray)
                dialog.done(1)  # A second close cannot bypass the outstanding worker.
                desktop.TrayController.quit(tray)
                job.cancel.assert_called_once()
                tray.app.quit.assert_not_called()
                self.assertIs(dialog.worker, worker)
            finally:
                release.set()
                self.assertTrue(worker.wait(3000))
            self.wait_for(lambda: dialog.worker is None)
            self.assertEqual(dialog._state, 'closed')
            tray.shutdown.assert_called_once()
            tray.app.quit.assert_called_once()

    def test_late_audio_release_serializes_replacement_across_dialogs(self):
        first = AudioJob(self.parent)
        next_job = AudioJob(self.parent)
        started, release = Event(), Event()
        completed = MagicMock()
        stale = MagicMock()
        replacement = MagicMock(return_value='latest')

        def slow(stop):
            started.set()
            release.wait(3)
            return 'late'

        try:
            first.start(slow, stale)
            self.assertTrue(started.wait(1))
            first.cancel()
            self.assertTrue(first.thread.is_alive())
            next_job.start(stale, stale)
            next_job.start(replacement, completed)
            next_job._tick()
            self.assertFalse(next_job.thread.is_alive())
            replacement.assert_not_called()
            release.set()
            self.wait_for(lambda: completed.called)
            replacement.assert_called_once()
            completed.assert_called_once_with('latest', '')
            stale.assert_not_called()
        finally:
            release.set()
            first.cancel()
            next_job.cancel()
            first.thread.join(1)

    def test_recovery_waits_once_and_drops_callbacks_after_shutdown(self):
        with patch.object(compute_dialog.QApplication, 'activeModalWidget', return_value=self.parent), \
                patch.object(compute_dialog, '_show_cpu_recovery') as prompt:
            compute_dialog.offer_cpu_recovery(self.parent, 'first')
            timer = self.parent._cpu_recovery_timer
            compute_dialog.offer_cpu_recovery(self.parent, 'second')
            self.assertIs(self.parent._cpu_recovery_timer, timer)
            self.assertIs(timer.parent(), self.parent)
            self.assertTrue(timer.isActive())
            prompt.assert_not_called()
            with patch.object(compute_dialog.QApplication, 'activeModalWidget', return_value=None):
                timer.timeout.emit()
                self.assertFalse(timer.isActive())
                prompt.assert_called_once_with(self.parent, 'second')
                self.parent._shutting_down = True
                compute_dialog.schedule_cpu_recovery(self.parent, 'third')
                timer.timeout.emit()
                prompt.assert_called_once()
                self.assertFalse(timer.isActive())
