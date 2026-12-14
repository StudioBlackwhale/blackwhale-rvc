import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint
from PySide6.QtTest import QTest
import test_model_settings as fixtures
from program_settings import ProgramSettingsDialog, preferences
from theme_manager import set_dark
from ui_i18n import SUPPORTED_LANGUAGES, set_language


class CompactUiTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.addCleanup(set_dark, False)
        self.w, self.app = self.fixture.window, self.fixture.app

    def test_route_buttons_are_centered_without_footer_volume_tracks(self):
        # Output/monitor gains moved into the click-volume popups; the footer keeps only the routes.
        self.w.show()
        for width in (1020, 1440):
            self.w.resize(width, 820)
            self.app.processEvents()
            group = self.w.footer_route_group
            switch = self.w.footer_mode_switch
            footer = self.w.footer_frame
            self.assertAlmostEqual(group.y() + switch.y() + switch.height() / 2, footer.height() / 2, delta=1)
            for name in ('input', 'output', 'monitor'):
                self.assertFalse(getattr(self.w, 'footer_' + name + '_volume_slider').isVisible())

    def test_driver_noise_metrics_icon_and_settings_fit_all_languages(self):
        w = self.w
        w.show()
        w.resize(1020, 820)
        folder = Path(os.environ['TEMP']).parent / 'previews'
        folder.mkdir(exist_ok=True)
        for index, language in enumerate(SUPPORTED_LANGUAGES):
            w.language_combo.setCurrentIndex(index)
            w._on_dpdfnet_status_changed('running')
            w._on_backend_metrics(80, 12, 10, 100)
            self.app.processEvents()
            self.assertEqual(w.audio_host_combo.height(), 28)
            self.assertGreaterEqual(w.audio_host_combo.width(), 100)
            header = w.audio_header
            self.assertTrue(header.rect().contains(w.audio_host_combo.geometry()))
            self.assertLess(w.refresh_devices_button.geometry().right(), w.audio_host_combo.x())
            controls = w.audio_noise_controls
            self.assertFalse(w.dpdfnet_status_label.isVisible())
            self.assertTrue(w.dpdfnet_processing_label.isVisible())
            self.assertLess(w.dpdfnet_toggle.geometry().right(), w.dpdfnet_status_group.x())
            # Output noise reduction sits on its own line under AI input noise reduction.
            self.assertGreater(w.output_noise_check.y(), w.dpdfnet_toggle.geometry().bottom())
            self.assertEqual(w.output_noise_check.x(), w.dpdfnet_toggle.x())
            self.assertAlmostEqual(w.dpdfnet_status_group.x() + w.dpdfnet_status_group.width(), controls.width(), delta=1)
            self.assertEqual(w.dpdfnet_processing_label.y(), w.dpdfnet_delay_label.y())
            self.assertTrue(w.audio_card_frame.rect().contains(controls.mapTo(w.audio_card_frame, controls.rect().bottomRight())))
            mini = w.title_bar.mini_button
            self.assertEqual(mini.text(), '')
            self.assertFalse(mini.icon().isNull())
            self.assertTrue(mini.toolTip())
            dialog = ProgramSettingsDialog(w)
            dialog.show()
            self.app.processEvents()
            self.assertFalse(hasattr(dialog, 'sample_models_hint'))
            self.assertFalse(hasattr(dialog, 'sample_models_check'))
            for item in (dialog.startup_file_radio,):
                p = item.mapTo(dialog, item.rect().bottomRight())
                self.assertTrue(dialog.rect().contains(p))
            if language in ('ko_KR', 'en_US', 'ja_JP'):
                for dark in (False, True):
                    set_dark(dark)
                    self.app.processEvents()
                    suffix = '-dark' if dark else '-light'
                    w.grab().save(str(folder / (language + suffix + '.png')))
                    if not dark:
                        dialog.grab().save(str(folder / (language + '-settings.png')))
            dialog.hide()
            dialog.deleteLater()

    def test_noise_failure_reason_is_not_removed_with_running_caption(self):
        self.w.show()
        self.w._on_dpdfnet_status_changed('runtime_failed')
        self.app.processEvents()
        self.assertTrue(self.w.dpdfnet_status_label.isVisible())
        self.assertTrue(self.w.dpdfnet_status_label.toolTip())
        self.assertFalse(self.w.dpdfnet_processing_label.isVisible())

    def test_startup_mode_validation_defaults_and_preserves_realtime_preferences(self):
        for value in (None, {}, {'startup_mode': 'bad'}, {'startup_mode': []}):
            self.assertEqual(preferences(value)['startup_mode'], 'realtime')
        value = preferences(dict(startup_mode='file', auto_start=True, preload=True))
        self.assertEqual(value['startup_mode'], 'file')
        self.assertTrue(value['auto_start'])
        self.assertTrue(value['preload'])

    def test_file_startup_never_autostarts_or_preloads_even_without_a_model(self):
        w = self.w
        w.program_preferences.update(startup_mode='file', auto_start=True, preload=True)
        w.backend_controller.reset_mock()
        with patch.object(w, '_selected_preset', return_value=None):
            w._startup_actions()
        self.assertTrue(w._file_mode_active())
        w.backend_controller.start.assert_not_called()
        w.backend_controller.preload.assert_not_called()

    def test_startup_mode_saved_and_restored_without_switching_current_view(self):
        w = self.w
        dialog = ProgramSettingsDialog(w)
        self.addCleanup(dialog.deleteLater)
        dialog.startup_file_radio.setChecked(True)
        w.apply_program_preferences(*dialog._values())
        self.assertFalse(w._file_mode_active())
        saved = json.loads(fixtures.main_window.UI_STATE_PATH.read_text(encoding='utf-8'))
        self.assertEqual(saved['program']['startup_mode'], 'file')
        other = self.fixture.create_window()
        other._startup_actions()
        self.assertTrue(other._file_mode_active())
        self.assertEqual(other.selected_preset_id, w.selected_preset_id)

    def test_mini_icon_still_switches_and_file_mode_disables_it(self):
        self.w.show()
        self.w.title_bar.mini_button.click()
        self.assertTrue(self.w._mini_mode)
        self.w.leave_mini_mode()
        self.w.enter_file_mode()
        self.assertFalse(self.w.title_bar.mini_button.isEnabled())
