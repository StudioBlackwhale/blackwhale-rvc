import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt, QPoint, QCoreApplication, QEvent
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QLabel
import test_model_settings as fixtures
import main_window, ui_i18n
from program_settings import ProgramSettingsDialog
from backup_history import update_title, read_document, snapshot_path
from theme_manager import set_dark, is_dark
from widgets import LinkedSliderRow


class SettingsRevisionTests(unittest.TestCase):
    def setUp(self):
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_dark, False)
        self.window, self.app = self.fixture.window, self.fixture.app
        self.window.language_combo.setCurrentIndex(1)
        self.dialog = ProgramSettingsDialog(self.window)
        self.addCleanup(self.dialog.deleteLater)

    def test_model_control_maximum_and_legacy_value_clamp(self):
        row = next(r for r in self.window.general_card_frame.findChildren(LinkedSliderRow) if r.title == '音量バランス')
        self.assertEqual(row.value_box.maximum(), 1.0)
        row.set_value(1.8)
        self.assertEqual(row.value_box.value(), 1.0)

    def test_language_preview_does_not_save_or_restart_audio(self):
        before = main_window.UI_STATE_PATH.read_bytes()
        controller = self.window.backend_controller
        controller.reset_mock()
        self.dialog.language_combo.setCurrentIndex(2)
        self.assertEqual(ui_i18n.language, 'en_US')
        self.assertEqual(self.window.language, 'ko_KR')
        self.assertEqual(self.dialog.tabs.tabText(5), 'About')
        self.assertEqual(self.dialog.history_table.horizontalHeaderItem(0).text(), 'Title')
        self.assertEqual(main_window.UI_STATE_PATH.read_bytes(), before)
        controller.start.assert_not_called()
        controller.update.assert_not_called()
        self.window._save_ui_state()
        self.assertEqual(read_document(main_window.UI_STATE_PATH)['language'], 'ko_KR')
        with patch.object(self.dialog, '_ask_save_changes', return_value=2):
            self.dialog.reject()
        self.assertEqual(ui_i18n.language, 'ko_KR')

    def test_discard_and_cancel_keep_original_preferences(self):
        self.dialog.show()
        before = main_window.UI_STATE_PATH.read_bytes()
        self.dialog.dark_radio.setChecked(True)
        self.assertTrue(is_dark())
        with patch.object(self.dialog, '_ask_save_changes', return_value=0):
            self.dialog.reject()
        self.assertTrue(self.dialog.isVisible())
        self.assertTrue(is_dark())
        with patch.object(self.dialog, '_ask_save_changes', return_value=2):
            self.dialog.reject()
        self.assertFalse(self.dialog.isVisible())
        self.assertFalse(is_dark())
        self.assertEqual(main_window.UI_STATE_PATH.read_bytes(), before)

    def test_close_save_persists_language_and_theme(self):
        self.dialog.dark_radio.setChecked(True)
        self.dialog.language_combo.setCurrentIndex(2)
        with patch.object(self.dialog, '_ask_save_changes', return_value=1):
            self.dialog.closeEvent(QCloseEvent())
        saved = read_document(main_window.UI_STATE_PATH)
        self.assertEqual(saved['language'], 'en_US')
        self.assertTrue(saved['program']['dark_mode'])
        self.assertEqual(self.dialog.result(), 1)

    def test_failed_save_keeps_dialog_open_and_preview(self):
        self.dialog.show()
        self.dialog.dark_radio.setChecked(True)
        with patch.object(self.window, 'apply_program_preferences', side_effect=OSError('test failure')):
            with patch.object(self.dialog, '_ask_save_changes', return_value=1):
                self.dialog.reject()
        self.assertTrue(self.dialog.isVisible())
        self.assertEqual(self.dialog.error_label.text(), 'test failure')

    def test_unchanged_or_reverted_settings_close_without_prompt(self):
        self.dialog.dark_radio.setChecked(True)
        self.dialog.light_radio.setChecked(True)
        self.dialog.language_combo.setCurrentIndex(2)
        self.dialog.language_combo.setCurrentIndex(1)
        with patch.object(self.dialog, '_ask_save_changes') as prompt:
            self.dialog.reject()
            prompt.assert_not_called()

    def test_general_controls_align_and_theme_is_exclusive(self):
        self.dialog.show()
        for language in (0, 1, 2):
            self.dialog.language_combo.setCurrentIndex(language)
            self.app.processEvents()
            x = lambda widget: widget.mapTo(self.dialog, QPoint(0, 0)).x()
            checks = (self.dialog.last_check, self.dialog.preload_check, self.dialog.auto_check)
            self.assertEqual(len({x(w) for w in checks}), 1)
            self.assertEqual(x(self.dialog.light_radio), x(self.dialog.close_exit_radio))
            self.assertEqual(x(self.dialog.dark_radio), x(self.dialog.close_tray_radio))
            self.assertEqual(x(checks[0]), x(self.dialog.light_radio))
        self.dialog.dark_radio.setChecked(True)
        self.assertFalse(self.dialog.light_radio.isChecked())
        self.dialog.light_radio.setChecked(True)
        self.assertFalse(self.dialog.dark_radio.isChecked())

    def test_shortcut_hint_tracks_disabled_checkbox(self):
        self.dialog.tabs.setCurrentIndex(3)
        self.dialog.show()
        self.dialog.enabled_check.setChecked(False)
        self.assertTrue(self.dialog.shortcuts_disabled_hint.isVisible())
        self.dialog.enabled_check.setChecked(True)
        self.assertFalse(self.dialog.shortcuts_disabled_hint.isVisible())

    def test_backup_title_changes_no_settings_and_preserves_legacy_memo(self):
        identifier = self.window.create_history_backup()
        path = snapshot_path(self.window._history_directory(), identifier)
        before = read_document(path)
        update_title(self.window._history_directory(), identifier, '  테스트 제목  ', main_window._atomic_write_json)
        after = read_document(path)
        expected = dict(before)
        expected['history'] = dict(before['history'], title='테스트 제목')
        self.assertEqual(after, expected)
        self.dialog._refresh_history()
        self.assertEqual(self.dialog.history_table.item(0, 0).text(), '테스트 제목')
        self.assertEqual(self.dialog.history_table.item(0, 0).data(Qt.UserRole), identifier)
        self.assertFalse(hasattr(self.dialog, 'memo_label'))
        for title in ('', ' ', 'x'*121, 'a\nb'):
            with self.assertRaises(ValueError):
                update_title(self.window._history_directory(), identifier, title, main_window._atomic_write_json)
        self.assertEqual(read_document(path), after)
        with self.assertRaises(ValueError):
            update_title(self.window._history_directory(), '../state.json', 'test', main_window._atomic_write_json)

    def test_footer_metrics_have_equal_outer_spacing(self):
        for width in (1020, 1200, 1800):
            self.window._layout_footer(width, 0)
            control = self.window.footer_control_group
            group = self.window.footer_metrics_group
            left = group.x() - (control.x() + control.width())
            right = width - (group.x() + group.width())
            self.assertLessEqual(abs(left-right), 1)
            self.assertGreaterEqual(left, 0)

    def test_info_contacts_no_links_and_logo_has_room(self):
        self.dialog.tabs.setCurrentIndex(5)
        self.dialog.show()
        self.app.processEvents()
        labels = self.dialog.findChildren(QLabel)
        self.assertTrue(any(label.text() == 'Contact' for label in labels))
        contact = next(label for label in labels if 'studiokokugei@gmail.com' in label.text())
        self.assertNotIn('<a ', contact.text())
        self.assertFalse(contact.openExternalLinks())
        self.assertLessEqual(abs(self.dialog.brand_logo_column.width()-self.dialog.brand_identity_column.width()), 1)
        self.assertGreaterEqual(self.dialog.licenses_browser.height(), 200)
        self.assertLessEqual(self.dialog.licenses_browser.height(), 220)


if __name__ == '__main__':
    unittest.main()
