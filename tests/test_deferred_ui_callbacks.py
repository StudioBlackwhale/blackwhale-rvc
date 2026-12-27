"""Deferred UI work must not outlive its Qt owner or silently fail the test runner."""
import importlib.util
import io
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest

from PySide6.QtCore import QCoreApplication, QEvent, QTimer
from PySide6.QtWidgets import QApplication, QFileDialog

from file_dialog_style import prepare_file_dialog
from widgets import FooterGainSlider
from window_chrome import ChromeWindow


def retire(widget):
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(widget, QEvent.DeferredDelete)


class CallbackLifetimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_toggle_and_gain_are_delivered_only_while_the_owner_exists(self):
        for factory, method, slot in (
            (ChromeWindow, "request_toggle_maximized", "_toggle_maximized_once"),
            (FooterGainSlider, "schedule_close", "_close_if_idle"),
        ):
            for dispose in (False, True):
                with self.subTest(widget=factory.__name__, deleted=dispose):
                    window = factory()
                    called = []
                    setattr(window, slot, lambda: called.append(True))
                    getattr(window, method)()
                    getattr(window, method)()
                    self.assertFalse(called)
                    if dispose:
                        retire(window)
                    self.app.processEvents()
                    if not dispose:
                        retire(window)
                    self.assertEqual(len(called), 0 if dispose else 1)

    def test_file_dialog_keeps_immediate_sync_and_cancels_only_the_deferred_call(self):
        for dispose in (False, True):
            with self.subTest(deleted=dispose):
                dialog = QFileDialog()
                dialog.setOption(QFileDialog.DontUseNativeDialog)
                prepare_file_dialog(dialog)
                policy = dialog._file_dialog_style
                called = []
                policy.sync_view = lambda: called.append(True)
                policy.queue_sync_view()
                self.assertEqual(called, [True])
                if dispose:
                    retire(dialog)
                self.app.processEvents()
                if not dispose:
                    retire(dialog)
                self.assertEqual(len(called), 1 if dispose else 2)

    def test_runner_accounts_for_delayed_callback_worker_and_finalizer(self):
        path = Path(__file__).resolve().parents[1] / "tools" / "run_isolated_tests.py"
        spec = importlib.util.spec_from_file_location("test_callback_runner", path)
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        result = runner._CallbackResult(io.StringIO(), True, 0)

        def fail():
            raise RuntimeError("callback failure sentinel")

        hooks = sys.excepthook, threading.excepthook, sys.unraisablehook
        result.startTestRun()
        try:
            QTimer.singleShot(0, self.app, fail)
            self.app.processEvents()
            thread = threading.Thread(target=fail)
            thread.start()
            thread.join(5)
            self.assertFalse(thread.is_alive())
            sys.unraisablehook(SimpleNamespace(exc_type=RuntimeError, exc_value=RuntimeError(
                "callback failure sentinel"), exc_traceback=None))
        finally:
            result.stopTestRun()
        self.assertEqual(hooks, (sys.excepthook, threading.excepthook, sys.unraisablehook))
        self.assertFalse(result.wasSuccessful())
        self.assertEqual(len(result.errors), 3)
        for _, detail in result.errors:
            self.assertIn("callback failure sentinel", detail)
