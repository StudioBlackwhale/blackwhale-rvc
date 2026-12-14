import json
from copy import deepcopy
from unittest.mock import patch
import unittest
from PySide6.QtCore import QPoint, Qt, QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication
import test_model_settings as fixtures
import main_window
from program_settings import ProgramSettingsDialog, preferences, decode_backup
from backup_history import update_memo, delete_snapshot, snapshot_path, read_document
from theme_manager import set_dark, is_dark, LIGHT, DARK
from window_chrome import CORNER_RADIUS


class ThemeBackupTests(unittest.TestCase):
    def setUp(self):
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_dark, False)
        self.window, self.app = self.fixture.window, self.fixture.app

    def dialog(self):
        dialog = ProgramSettingsDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_dark_flag_validation_and_default(self):
        self.assertFalse(preferences(None)['dark_mode'])
        self.assertFalse(preferences({'dark_mode':'yes'})['dark_mode'])
        self.assertFalse(preferences({'dark_mode':False})['dark_mode'])
        self.assertTrue(preferences({'dark_mode':True})['dark_mode'])

    def test_contacts_are_plain_selectable_text(self):
        from PySide6.QtWidgets import QLabel
        dialog = self.dialog()
        contacts = next(label for label in dialog.findChildren(QLabel) if 'studiokokugei@gmail.com' in label.text())
        self.assertEqual(contacts.textFormat(), Qt.PlainText)
        self.assertFalse(contacts.openExternalLinks())

    def test_dark_preview_cancel_does_not_touch_audio_or_settings(self):
        before = self.window._collect_runtime_state()
        self.window.backend_controller.reset_mock()
        dialog = self.dialog()
        dialog.dark_check.setChecked(True)
        self.assertTrue(is_dark())
        self.assertEqual(before, self.window._collect_runtime_state())
        self.window.backend_controller.update.assert_not_called()
        self.window.backend_controller.start.assert_not_called()
        with patch.object(dialog, '_ask_save_changes', return_value=2):
            dialog.reject()
        self.assertFalse(is_dark())

    def test_theme_roundtrip_preserves_styles_and_new_dialog_is_dark(self):
        original = self.window.styleSheet()
        for _ in range(4):
            set_dark(True)
            self.assertIn(DARK['BG'], self.window.styleSheet())
            dialog = self.dialog()
            dialog.show()
            self.app.processEvents()
            self.assertIn(DARK['BG'], dialog.styleSheet())
            dialog.hide()
            set_dark(False)
            self.assertEqual(self.window.styleSheet(), original)

    def test_dark_saved_and_restored_after_restart(self):
        prefs = deepcopy(self.window.program_preferences)
        prefs['dark_mode'] = True
        self.window.apply_program_preferences(prefs, self.window.close_to_tray, self.window.language, False)
        state = read_document(main_window.UI_STATE_PATH)
        self.assertTrue(state['program']['dark_mode'])
        restarted = self.fixture.create_window()
        self.assertTrue(restarted.program_preferences['dark_mode'])
        self.assertTrue(is_dark())

    def test_corner_grips_are_18_dip_and_edges_8_dip(self):
        w = self.window
        w.show()
        self.app.processEvents()
        self.assertEqual(CORNER_RADIUS, 8)
        for point, hit in ((QPoint(16,16),13), (QPoint(w.width()-17,16),14),
                           (QPoint(16,w.height()-17),16), (QPoint(w.width()-17,w.height()-17),17),
                           (QPoint(7,w.height()//2),10), (QPoint(w.width()-8,w.height()//2),11)):
            self.assertEqual(w.caption_hit_test(point),hit)
        self.assertEqual(w.caption_hit_test(QPoint(w.width()//2,20)),2)

    def test_memo_changes_metadata_only_and_still_decodes(self):
        identifier = self.window.create_history_backup()
        path = snapshot_path(self.window._history_directory(), identifier)
        before = read_document(path)
        update_memo(self.window._history_directory(), identifier, '한글 日本語 🙂\nline two', main_window._atomic_write_json)
        after = read_document(path)
        self.assertEqual(before['presets'],after['presets'])
        self.assertEqual(before['ui_state'],after['ui_state'])
        self.assertEqual(before['history']['created_at'],after['history']['created_at'])
        self.assertEqual(self.window.history_backups()[0]['memo'],'한글 日本語 🙂\nline two')
        decode_backup(after)
        update_memo(self.window._history_directory(), identifier, '', main_window._atomic_write_json)
        self.assertEqual(self.window.history_backups()[0]['memo'],'')

    def test_memo_limits_and_path_escape_leave_backup_untouched(self):
        identifier = self.window.create_history_backup()
        path = snapshot_path(self.window._history_directory(), identifier)
        before = path.read_bytes()
        with self.assertRaises(ValueError):
            update_memo(self.window._history_directory(), identifier, 'x'*2001, main_window._atomic_write_json)
        with self.assertRaises(ValueError):
            delete_snapshot(self.window._history_directory(), '../ui_state.json')
        self.assertEqual(path.read_bytes(),before)

    def test_delete_is_recoverable_and_leaves_current_settings(self):
        identifier = self.window.create_history_backup()
        before = main_window.UI_STATE_PATH.read_bytes()
        original = snapshot_path(self.window._history_directory(),identifier).read_bytes()
        removed = delete_snapshot(self.window._history_directory(),identifier)
        self.assertEqual(removed.read_bytes(),original)
        self.assertEqual(self.window.history_backups(),[])
        self.assertEqual(main_window.UI_STATE_PATH.read_bytes(),before)

    def test_cancel_delete_and_confirm_delete(self):
        self.window.create_history_backup()
        dialog = self.dialog()
        with patch('program_settings.AppMessageDialog.exec',return_value=0):
            dialog._delete_history()
        self.assertEqual(len(self.window.history_backups()),1)
        with patch('program_settings.AppMessageDialog.exec',return_value=1):
            dialog._delete_history()
        self.assertEqual(len(self.window.history_backups()),0)
        self.assertFalse(dialog.delete_history_button.isEnabled())

    def test_legacy_memo_does_not_take_display_space(self):
        identifier = self.window.create_history_backup()
        dialog = self.dialog()
        dialog.tabs.setCurrentIndex(4)
        dialog.show()
        self.app.processEvents()
        self.assertFalse(hasattr(dialog, 'memo_label'))
        without = dialog.history_table.height()
        update_memo(self.window._history_directory(),identifier,'memo',main_window._atomic_write_json)
        dialog._refresh_history()
        self.app.processEvents()
        self.assertFalse(hasattr(dialog, 'memo_label'))
        self.assertEqual(dialog.history_table.height(), without)

    def test_tabs_brand_license_size_and_inset_tables(self):
        for language in (0,1,2):
            self.window.language_combo.setCurrentIndex(language)
            dialog = self.dialog()
            dialog.show()
            dialog.tabs.setCurrentIndex(5)
            self.app.processEvents()
            bar=dialog.tabs.tabBar()
            self.assertEqual(len({bar.tabRect(i).width() for i in range(4)}),1)
            self.assertGreaterEqual(dialog.licenses_browser.height(),200)
            self.assertLessEqual(dialog.licenses_browser.height(),220)
            self.assertTrue(all(not p.isNull() for p in dialog.studio_logo._logos.values()))
            self.assertGreater(dialog.history_table.parentWidget().layout().contentsMargins().bottom(),0)
            self.assertGreater(dialog.model_shortcut_table.parentWidget().layout().contentsMargins().bottom(),0)
            self.assertIn('::item:hover',dialog.styleSheet())
            dialog.hide()

    def test_dark_primary_text_contrast(self):
        def luminance(hex_value):
            components=[int(hex_value[i:i+2],16)/255 for i in (1,3,5)]
            linear=[v/12.92 if v<=0.04045 else ((v+0.055)/1.055)**2.4 for v in components]
            return sum(v*k for v,k in zip(linear,(.2126,.7152,.0722)))
        for background in ('PRIMARY','PRIMARY_LIGHT','PRIMARY_PRESSED'):
            self.assertGreater((luminance(DARK[background])+.05)/(luminance(DARK['WHITE'])+.05),4.5)
