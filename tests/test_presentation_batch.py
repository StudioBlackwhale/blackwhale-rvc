import unittest
from unittest.mock import patch
from pathlib import Path
import test_model_settings as fixtures
from PySide6.QtCore import Qt, QEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox
from program_settings import ProgramSettingsDialog, preferences
from theme_manager import set_dark
from icon_assets import application_icon, placeholder_pixmap
from device_selection import match_device
from window_presentation import DialogPresentationPolicy


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.window, self.app = self.fixture.window, self.fixture.app

    def test_light_new_default_existing_values_preserved(self):
        self.assertFalse(preferences(None)['dark_mode'])
        self.assertFalse(preferences({'dark_mode': False})['dark_mode'])
        self.assertTrue(preferences({'dark_mode': True})['dark_mode'])
        self.assertFalse(self.window.program_preferences['dark_mode'])

    def test_short_alias_matches_only_unambiguous_role_and_host(self):
        devices = [dict(name='Blackwhale 16ch (VB-Audio Virtual Cable)', index=7, hostapi_name='Windows WASAPI')]
        self.assertEqual(match_device(devices, 'Blackwhale RVCv2 Client 16ch', 1, 'Windows WASAPI'), devices[0])
        self.assertEqual(match_device(devices, 'Blackwhale 16ch', None, 'Windows WASAPI'), devices[0])
        self.assertIsNone(match_device(devices*2, 'Blackwhale RVCv2 Client 16ch', 7, 'Windows WASAPI'))
        self.assertIsNone(match_device(devices, 'Blackwhale 16ch', None, 'MME'))
        self.assertIsNone(match_device(devices, 'Blackwhale Output', None, 'Windows WASAPI'))

    def test_installer_language_only_gets_new_defaults_on_real_construction(self):
        fixtures.main_window.UI_STATE_PATH.write_text('{"language":"ko_KR"}', encoding='utf-8')
        window = self.fixture.create_window()
        self.assertFalse(window.program_preferences['dark_mode'])
        self.assertEqual(window.language, 'ko_KR')
        self.assertEqual(window.audio_host_combo.currentText(), 'Windows WASAPI')
        self.assertTrue(window.audio_output_combo.currentData()['missing'])

    def test_invalid_old_program_section_keeps_safe_legacy_appearance(self):
        fixtures.main_window.UI_STATE_PATH.write_text('{"program":true,"audio_host":"MME"}', encoding='utf-8')
        window = self.fixture.create_window()
        self.assertFalse(window.program_preferences['dark_mode'])

    def test_missing_default_does_not_choose_other_output(self):
        self.window._apply_ui_state({})
        self.assertEqual(self.window.audio_host_combo.currentText(), 'Windows WASAPI')
        self.assertTrue(self.window.audio_output_combo.currentData()['missing'])
        self.assertIsNone(self.window.audio_output_combo.currentData()['index'])

    def test_silhouettes_differ_and_are_cached(self):
        a, b = placeholder_pixmap(76, 1., False), placeholder_pixmap(76, 1., True)
        self.assertFalse(a.isNull())
        self.assertNotEqual(a.toImage(), b.toImage())
        self.assertIs(a, placeholder_pixmap(76, 1., False))
        self.assertFalse(application_icon(True).isNull())

    def test_six_right_clicks_and_six_percent_boundary(self):
        dialog = ProgramSettingsDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        dialog.tabs.setCurrentIndex(5)
        dialog.show()
        self.app.processEvents()
        for roll, glasses in ((5, True), (6, False), (99, False), (0, True)):
            with patch('easter_overlay.random.randrange', return_value=roll) as draw:
                for _ in range(5):
                    QTest.mouseClick(dialog.studio_logo, Qt.RightButton)
                self.assertFalse(dialog.easter_overlay.isVisible())
                QTest.mouseClick(dialog.studio_logo, Qt.RightButton)
                self.assertTrue(dialog.easter_overlay.isVisible())
                self.assertEqual(dialog.easter_overlay.glasses, glasses)
                draw.assert_called_once_with(100)
                QTest.keyClick(dialog.easter_overlay, Qt.Key_Escape)
                self.assertFalse(dialog.easter_overlay.isVisible())
                self.assertTrue(dialog.isVisible())

    def test_right_click_gap_resets_counter_and_left_link_unchanged(self):
        from settings_widgets import StudioLogo
        logo = StudioLogo()
        self.addCleanup(logo.deleteLater)
        calls=[]
        logo.easter_requested.connect(lambda: calls.append(True))
        with patch('settings_widgets.time.monotonic', side_effect=[1,1.2,1.4,1.6,1.8,5]):
            for _ in range(6): QTest.mouseClick(logo, Qt.RightButton)
        self.assertEqual(calls, [])
        self.assertEqual(logo._right_clicks, 1)
        with patch('settings_widgets.QDesktopServices.openUrl') as link:
            logo.click()
            link.assert_called_once()

    def test_policy_covers_standard_dialogs_and_releases_on_hide(self):
        policy=DialogPresentationPolicy()
        for cls in (QDialog, QFileDialog, QMessageBox):
            dialog=cls()
            self.addCleanup(dialog.deleteLater)
            with patch('window_presentation._dwm_attribute', return_value=0) as api:
                policy.eventFilter(dialog, QEvent(QEvent.Show))
                self.assertTrue(dialog._presentation_pending)
                generation=dialog._presentation_generation
                policy.eventFilter(dialog, QEvent(QEvent.Hide))
                self.assertFalse(dialog._presentation_pending)
                policy._reveal(dialog, generation)
                self.assertIn((dialog,13,False), [call.args for call in api.call_args_list])

    def test_watchdog_and_failed_cloak_never_leave_hidden_modal(self):
        policy=DialogPresentationPolicy()
        dialog=QDialog()
        self.addCleanup(dialog.deleteLater)
        with patch('window_presentation._dwm_attribute', return_value=0):
            policy.eventFilter(dialog,QEvent(QEvent.Show))
            policy._reveal(dialog,dialog._presentation_generation,watchdog=True)
            self.assertFalse(dialog._presentation_pending)
            self.assertEqual(dialog._presentation_outcome,'watchdog')
        with patch('window_presentation._dwm_attribute',return_value=-1):
            policy.eventFilter(dialog,QEvent(QEvent.Show))
            self.assertFalse(dialog._presentation_pending)
