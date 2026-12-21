"""Device settings tests with a fake cache. Never touch installed files or convert audio."""
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'rvc_ui_layout_prototype')]

from PySide6.QtWidgets import QApplication, QDialog
import rvc_ui_layout_prototype
from configs import compute_backend as cb
from infer.modules.onnx import artifact_cache
from rvc_ui_layout_prototype import onnx_cache_control as control
from compute_dialog import ComputeDialog
import onnx_cache_ui as ui
import ui_i18n


class CacheBusy(RuntimeError):
    pass


class CachePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(ui_i18n.set_language, ui_i18n.language)
        ui_i18n.set_language('ko_KR')
        self.cache = SimpleNamespace(cache_size=Mock(return_value=3 * 1024**3),
                                     clear_cache=Mock(return_value=0), CacheBusy=CacheBusy)
        self.enterContext(patch.object(rvc_ui_layout_prototype, 'onnx_cache_control', self.cache, create=True))
        self.confirm = self.enterContext(patch.object(ui, 'AppMessageDialog'))
        self.confirm.return_value.exec.return_value = QDialog.Accepted
        self.owner = SimpleNamespace(is_converting=False, backend_controller=SimpleNamespace(),
                                     file_conversion=SimpleNamespace())
        self.parent = QDialog()
        self.parent.window = self.owner
        self.addCleanup(self.parent.deleteLater)

    def wait(self, condition):
        until = time.monotonic() + 5
        while not condition():
            self.app.processEvents()
            if time.monotonic() >= until:
                self.fail('Cache UI did not finish')
            time.sleep(.005)
        self.app.processEvents()

    def show(self, wait=True):
        root = Path(self.temp.name)
        dialog = ComputeDialog(root, root, self.parent, adapters=[])
        dialog.show()
        self.dialog, self.panel = dialog, dialog.cache_panel
        if wait:
            self.wait(lambda: self.panel._job is None)

    def test_confirm_cancel_clear_rescan_and_disable_when_empty(self):
        def used(*, cancel):
            self.assertNotEqual(threading.current_thread(), threading.main_thread())
            return 0 if self.cache.clear_cache.called else 3 * 1024**3

        self.cache.cache_size.side_effect = used
        self.cache.clear_cache.return_value = 3 * 1024**3
        self.show()
        p = self.panel
        self.assertEqual(p.size_label.text(), '3 GiB')
        self.assertIn('5 GiB', p.title.toolTip())
        self.assertTrue(p.isVisible())
        self.confirm.return_value.exec.return_value = QDialog.Rejected
        p.action.click()
        self.assertIn('3 GiB', self.confirm.call_args.args[1])
        self.cache.clear_cache.assert_not_called()
        self.confirm.return_value.exec.return_value = QDialog.Accepted
        p.action.click()
        p.action.click()
        self.assertTrue(p.clearing)
        self.assertFalse(self.dialog.save_button.isEnabled())
        self.dialog.reject()
        self.assertTrue(self.dialog.isVisible())
        self.wait(lambda: not p.clearing)
        self.cache.clear_cache.assert_called_once_with(cancel=p._jobs.stop.is_set)
        self.assertTrue(self.dialog.save_button.isEnabled())
        self.assertEqual(p.size_label.text(), '0 B')
        self.assertIn('3 GiB', p.notice.text())
        self.assertFalse(p.action.isEnabled())
        self.assertFalse((Path(self.temp.name) / cb.PREFERENCE_FILE).exists())

    def test_empty_cache_hidden_outside_amd_intel_and_policy_follows_language(self):
        self.cache.cache_size.return_value = 0
        self.show()
        p = self.panel
        self.assertFalse(p.isVisible())
        p.set_device_active(True)
        self.wait(lambda: p._job is None)
        self.assertTrue(p.isVisible())
        self.assertTrue(p.rect().contains(p.action.geometry()))
        self.assertFalse(p.action.isEnabled())
        for code in ui_i18n.SUPPORTED_LANGUAGES:
            ui_i18n.set_language(code)
            ui_i18n.retranslate_tree(self.dialog)
            expected = ui.tr(ui.LIMIT_HINT).format(limit='5 GiB')
            self.assertEqual(p.title.toolTip(), expected)
            self.assertEqual(p.size_label.toolTip(), expected)
        p.set_device_active(False)
        self.assertFalse(p.isVisible())

    def test_ui_blocks_active_conversion_or_preparation_and_rechecks_after_confirm(self):
        self.show()
        p = self.panel
        for control, flag in [(self.owner, 'is_converting'), (self.owner.file_conversion, 'is_running'),
                              (self.owner.backend_controller, 'is_running'),
                              (self.owner.backend_controller, 'is_starting'),
                              (self.owner.backend_controller, 'is_preloading')]:
            setattr(control, flag, True)
            p.action.click()
            self.assertEqual(p.notice.text(), ui.tr(ui.BUSY))
            setattr(control, flag, False)
        self.confirm.assert_not_called()

        def start():
            self.owner.is_converting = True
            return QDialog.Accepted

        self.confirm.return_value.exec.side_effect = start
        p.action.click()
        self.cache.clear_cache.assert_not_called()

    def test_errors_can_be_retried_without_issuing_unconfirmed_deletes(self):
        self.cache.cache_size.side_effect = [OSError('read'), 1024, 1024]
        with self.assertLogs(ui.__name__):
            self.show()
        p = self.panel
        self.assertEqual(p.notice.text(), ui.tr(ui.READ_ERROR))
        self.assertEqual(p.action.text(), ui.tr(ui.RETRY))
        p.action.click()
        self.wait(lambda: p._job is None)
        self.cache.clear_cache.assert_not_called()
        self.assertEqual(p.size_label.text(), '1 KiB')
        self.cache.clear_cache.side_effect = CacheBusy()
        p.action.click()
        self.wait(lambda: p._job is None)
        self.assertEqual(p.notice.text(), ui.tr(ui.BUSY))
        p.action.click()
        self.wait(lambda: p._job is None)
        self.cache.clear_cache.side_effect = PermissionError()
        with self.assertLogs(ui.__name__):
            p.action.click()
            self.wait(lambda: p._job is None)
        self.assertEqual(p.notice.text(), ui.tr(ui.CLEAR_ERROR))
        self.assertTrue(p.action.isEnabled())

    def test_cleanup_real_cache_retains_hubert_and_reports_remaining_usage(self):
        root = Path(self.temp.name) / 'isolated'
        for encoder in (True, False):
            files = ('encoder.onnx', 'encoder.onnx.data') if encoder else artifact_cache.FILES
            identity = dict(schema=2, graph='hubert-v1-v2' if encoder else 'synth-v2-f0-file')

            def build(work, folder):
                for name in files:
                    (folder / name).write_bytes(b'g' * 512)

            artifact_cache.prepare(root, identity, build, lambda *_: None, files=files)

        with patch.object(rvc_ui_layout_prototype, 'onnx_cache_control', control), \
                patch.object(control, 'cache_root', return_value=root):
            self.show()
            p = self.panel
            self.assertEqual(p.size_label.text(), '2 KiB')
            self.assertIn('HuBERT', p.size_label.toolTip())
            p.action.click()
            self.wait(lambda: not p.clearing)
            self.assertIn('HuBERT', self.confirm.call_args.args[1])
            self.assertIn('1 KiB', p.notice.text())
            self.assertEqual(p.size_label.text(), '1 KiB')
            self.assertEqual(len(list(root.rglob('encoder.onnx'))), 1)
            self.assertFalse(list(root.rglob('synth.onnx')))
            p.action.click()
            self.wait(lambda: not p.clearing)
            self.assertEqual(p.notice.text(), ui.tr(ui.NOTHING))

    def test_dialog_can_close_during_scan(self):
        ready, release = threading.Event(), threading.Event()

        def read(*, cancel):
            ready.set()
            release.wait(3)
            return 12

        self.cache.cache_size.side_effect = read
        self.show(wait=False)
        result = self.panel._job
        try:
            self.wait(ready.is_set)
            self.dialog.reject()
            self.assertFalse(self.dialog.isVisible())
            self.dialog.deleteLater()
        finally:
            release.set()
        self.wait(result.done)
        self.cache.clear_cache.assert_not_called()

    def test_change_language_after_read_error(self):
        self.cache.cache_size.side_effect = OSError('read')
        with self.assertLogs(ui.__name__):
            self.show()
        ui_i18n.set_language('en_US')
        ui_i18n.retranslate_tree(self.dialog)
        self.assertEqual(self.panel.action.toolTip(), ui.tr(ui.RETRY))
        self.assertEqual(self.panel.notice.text(), ui.tr(ui.READ_ERROR))
        self.dialog.reject()

    def test_shutdown_interrupts_active_scan_and_does_not_restart_it(self):
        from concurrent.futures import CancelledError
        started = threading.Event()

        def read(*, cancel):
            started.set()
            deadline = time.monotonic() + 3
            while not cancel() and time.monotonic() < deadline:
                time.sleep(.01)
            if cancel():
                raise CancelledError()
            raise AssertionError("Never cancelled")

        self.cache.cache_size.side_effect = read
        self.show(wait=False)
        self.wait(started.is_set)
        job = self.panel._job
        ui.shutdown_cache_jobs()
        ui.shutdown_cache_jobs()
        self.wait(job.done)
        self.panel._poll()
        self.panel._start(False)
        self.assertIsNone(self.panel._job)
        self.assertEqual(self.cache.cache_size.call_count, 1)
        self.dialog.reject()

    def test_cache_text_translated_in_all_five_languages(self):
        for lang in ui_i18n.SUPPORTED_LANGUAGES:
            ui_i18n.set_language(lang)
            for key in (ui.TITLE, ui.LIMIT_HINT, ui.READING, ui.CLEAR, ui.CONFIRM, ui.DETAIL,
                        ui.CLEARING, ui.CLEARED, ui.NOTHING, ui.BUSY, ui.READ_ERROR, ui.CLEAR_ERROR, ui.RETRY):
                with self.subTest(lang=lang, key=key):
                    message = ui.tr(key)
                    if lang != 'ja_JP':
                        self.assertNotEqual(message, key)
                    if '{limit}' in key:
                        self.assertIn('5 GiB', message.format(limit='5 GiB'))
                    if '{size}' in key:
                        self.assertIn('2 GiB', message.format(size='2 GiB'))
