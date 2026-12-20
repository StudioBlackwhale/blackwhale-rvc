"""Independent per-model file-noise controls, including the settings editor."""
from copy import deepcopy
import unittest
from PySide6.QtCore import QPoint
import test_model_settings as fixtures
from model_management import SnapshotPage, initial_snapshot
from file_denoise import NOISE_CONTROLS
from ui_i18n import set_language, retranslate_tree


class FileNoiseUiTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.w, self.app = self.fixture.window, self.fixture.app
        self.w.show()
        self.w.enter_file_mode()
        self.addCleanup(self.w.shutdown_file_conversion)
        self.app.processEvents()

    def test_default_off_save_restore_switch_and_settings_editor(self):
        w=self.w
        original=deepcopy(w.presets[0].get('settings'))
        for item in w.file_noise_checks.values():
            self.assertFalse(item.isChecked())
            item.setChecked(True)
        settings=w._file_settings()
        self.assertTrue(settings.dpdfnet_enabled and settings.output_noise_cancel)
        w.on_save_preset_clicked()
        self.assertEqual(w.presets[0].get('settings'),original)
        for key,_,_ in NOISE_CONTROLS:
            self.assertTrue(w.presets[0]['file_settings']['values'][key])
        page=SnapshotPage(w.presets[0],'file_settings',w)
        self.addCleanup(page.deleteLater)
        self.assertTrue(all(item.isChecked() for item in page.flags.values()))
        self.assertEqual(set(page.flags), {'dpdfnet_enabled','output_noise_cancel'})
        page.flags['dpdfnet_enabled'].setChecked(False)
        self.assertFalse(page.result_snapshot()['values']['dpdfnet_enabled'])
        # Restoration uses saved file values, not realtime checkbox values.
        for item in w.file_noise_checks.values():
            item.setChecked(False)
        w._sync_file_settings_from_model()
        self.assertTrue(all(item.isChecked() for item in w.file_noise_checks.values()))
        w.select_preset('b')
        self.assertTrue(all(not item.isChecked() for item in w.file_noise_checks.values()))
        w.select_preset('a')
        self.assertTrue(all(item.isChecked() for item in w.file_noise_checks.values()))

    def test_cpu_fallback_survives_a_long_batch_and_shows_with_result(self):
        w = self.w
        w._file_results = dict(done=3, total=3, failed=0)
        w._file_failure = ""
        w.file_conversion.engine.dpdfnet_cpu_fallback = True
        w._on_file_conversion_finished(False)
        message = w.statusBar().currentMessage()
        self.assertIn("CUDA", message)
        self.assertIn("CPU", message)
        self.assertIn("3", message)
        w.file_conversion.engine.dpdfnet_cpu_fallback = False
        w._on_file_conversion_finished(False)
        self.assertNotIn("CUDA", w.statusBar().currentMessage())

    def test_old_and_corrupt_snapshots_preserve_off(self):
        for value in ('false',1,None):
            preset={'file_settings':{'version':1,'values':{'dpdfnet_enabled':value}}}
            self.assertFalse(initial_snapshot(preset,'file_settings')['values']['dpdfnet_enabled'])

    def test_controls_fit_all_languages_and_lock_during_conversion(self):
        w=self.w
        for language in ('ko_KR','ja_JP','en_US','zh_CN','zh_TW'):
            set_language(language)
            retranslate_tree(w.file_card_frame)
            self.app.processEvents()
            previous=None
            for control in w.file_noise_checks.values():
                rect=control.geometry()
                self.assertTrue(w.file_card_frame.rect().contains(rect), (language,rect))
                self.assertGreaterEqual(control.width(),control.sizeHint().width())
                if previous is not None:
                    self.assertFalse(previous.intersects(rect))
                previous=rect
        w.file_conversion._thread=object()
        try:
            w._sync_file_controls()
            self.assertTrue(all(not item.isEnabled() for item in w.file_noise_checks.values()))
        finally:
            w.file_conversion._thread=None
            w._sync_file_controls()
