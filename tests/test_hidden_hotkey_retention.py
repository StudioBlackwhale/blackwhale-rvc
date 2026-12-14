from copy import deepcopy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch, PropertyMock
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QDialog
from global_hotkeys import GlobalHotkeys
from test_global_hotkeys import FakeApi
import test_model_settings as fixtures
from program_settings import ProgramSettingsDialog, encode_backup, decode_backup
from ui_i18n import SUPPORTED_LANGUAGES, set_language, tr


class HiddenHotkeyRetentionTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ModelSettingsUiTests()
        self.f.setUpClass()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.w, self.app = self.f.window, self.f.app
        self.w.hotkeys.close()
        self.w.hotkeys = GlobalHotkeys(self.w, api=FakeApi())
        self.addCleanup(self.w.hotkeys.close)
        self.w.set_model_hotkey('b', 'Ctrl+Alt+1')

    def dialog(self):
        dialog = ProgramSettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def hide_b(self):
        with patch.object(fixtures.main_window.AppMessageDialog, 'exec', return_value=1):
            self.w.hide_model('b')

    def test_menu_hide_unregisters_without_erasing_and_show_reregisters(self):
        self.hide_b()
        self.assertEqual(self.w.presets[1]['hotkey'], 'Ctrl+Alt+1')
        self.assertNotIn('b', self.w.hotkeys.bindings)
        self.assertFalse(self.w.hotkeys.api.active)
        dialog = self.dialog()
        dialog.model_panel.visibility['b'].setChecked(True)
        dialog.accept()
        self.assertEqual(self.w.hotkeys.bindings['b'][1], 'Ctrl+Alt+1')
        self.assertEqual(len(self.w.hotkeys.api.active), 1)

    def test_restart_keeps_assignment_without_registering_hidden_model(self):
        self.hide_b()
        with patch('main_window.GlobalHotkeys', side_effect=lambda parent, **kw: GlobalHotkeys(parent, api=FakeApi())):
            restarted = self.f.create_window()
        self.addCleanup(restarted.hotkeys.close)
        self.assertEqual(restarted.presets[1]['hotkey'], 'Ctrl+Alt+1')
        self.assertNotIn('b', restarted.hotkeys.bindings)

    def test_bulk_visibility_is_staged_then_preserves_shortcuts_and_settings(self):
        self.w.save_settings_button.click()
        before = deepcopy(self.w.presets)
        parameters = deepcopy(self.w._collect_runtime_state()['parameters'])
        dialog = self.dialog()
        dialog.model_panel.hide_all_button.click()
        self.assertTrue(all(p.get('hidden') for p in dialog.model_panel.drafts))
        self.assertEqual(self.w.presets, before)
        dialog.accept()
        self.assertTrue(all(p.get('hidden') for p in self.w.presets))
        self.assertNotIn('b', self.w.hotkeys.bindings)
        self.assertEqual(self.w.presets[1]['hotkey'], 'Ctrl+Alt+1')
        reveal = self.dialog()
        reveal.model_panel.show_all_button.click()
        reveal.accept()
        self.assertTrue(all(not p.get('hidden') for p in self.w.presets))
        self.assertIn('b', self.w.hotkeys.bindings)
        self.assertEqual(self.w.presets[0]['settings'], before[0]['settings'])
        self.w.select_preset('a')
        self.assertEqual(self.w._collect_runtime_state()['parameters'], parameters)

    def test_bulk_hide_skips_live_and_file_conversion_models(self):
        for file_mode in (False, True):
            if file_mode:
                self.w.backend_controller.is_running = False
                self.w.enter_file_mode()
                scope = patch.object(type(self.w.file_conversion), 'is_running', new_callable=PropertyMock, return_value=True)
            else:
                self.w.backend_controller.is_running = True
                from contextlib import nullcontext
                scope = nullcontext()
            with scope:
                dialog = self.dialog()
                dialog.model_panel.hide_all_button.click()
                self.assertTrue(dialog.model_panel.visibility['a'].isChecked())
                self.assertFalse(dialog.model_panel.visibility['b'].isChecked())
            if file_mode:
                self.w.leave_file_mode()
        self.w.backend_controller.is_running = False

    def test_cancel_bulk_edit_changes_nothing(self):
        before = deepcopy(self.w.presets)
        disk = fixtures.main_window.PRESETS_PATH.read_bytes()
        dialog = self.dialog()
        dialog.model_panel.hide_all_button.click()
        with patch.object(dialog, '_ask_save_changes', return_value=2):
            dialog.reject()
        self.assertEqual(self.w.presets, before)
        self.assertEqual(fixtures.main_window.PRESETS_PATH.read_bytes(), disk)
        self.assertIn('b', self.w.hotkeys.bindings)

    def test_conflict_on_reveal_preserves_saved_key_and_hidden_state(self):
        self.hide_b()
        self.w.set_model_hotkey('a', 'Ctrl+Alt+1')
        before = fixtures.main_window.PRESETS_PATH.read_bytes()
        dialog = self.dialog()
        dialog.model_panel.show_all_button.click()
        dialog.accept()
        self.assertTrue(dialog.error_label.text())
        self.assertTrue(self.w.presets[1]['hidden'])
        self.assertEqual(self.w.presets[1]['hotkey'], 'Ctrl+Alt+1')
        self.assertEqual(fixtures.main_window.PRESETS_PATH.read_bytes(), before)
        self.assertIn('a', self.w.hotkeys.bindings)
        self.assertNotIn('b', self.w.hotkeys.bindings)

    def test_failed_settings_save_keeps_active_registration_and_disk(self):
        before = fixtures.main_window.PRESETS_PATH.read_bytes()
        dialog = self.dialog()
        dialog.model_panel.visibility['b'].setChecked(False)
        with patch.object(fixtures.main_window, '_atomic_write_json', side_effect=OSError('denied')):
            dialog.accept()
        self.assertIn('b', self.w.hotkeys.bindings)
        self.assertEqual(fixtures.main_window.PRESETS_PATH.read_bytes(), before)
        self.assertFalse(self.w.presets[1].get('hidden'))

    def test_edit_and_hide_validates_before_touching_disk_or_native_bindings(self):
        paths = (fixtures.main_window.PRESETS_PATH, fixtures.main_window.UI_STATE_PATH)
        before = [path.read_bytes() for path in paths]
        active = dict(self.w.hotkeys.api.active)
        dialog = self.dialog()
        dialog.model_shortcut_editors['b'].setKeySequence(QKeySequence('F7'))
        dialog.model_panel.visibility['b'].setChecked(False)
        dialog.accept()
        self.assertTrue(dialog.error_label.text())
        self.assertEqual([path.read_bytes() for path in paths], before)
        self.assertEqual(self.w.hotkeys.api.active, active)
        self.assertFalse(self.w.presets[1].get('hidden'))

        dialog.model_shortcut_editors['b'].setKeySequence(QKeySequence('Ctrl+F7'))
        dialog.shortcut_editors['output'].setKeySequence(QKeySequence('Ctrl+F7'))
        dialog.accept()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        presets, _ = decode_backup(self.w._backup_document())
        self.assertEqual(presets[1]['hotkey'], 'Ctrl+F7')
        self.assertNotIn('b', self.w.hotkeys.bindings)
        self.assertEqual(self.w.hotkeys.bindings['app:output'][1], 'Ctrl+F7')

    def test_legacy_invalid_hidden_chord_round_trips_and_can_be_repaired(self):
        backup = self.w._backup_document()
        backup['presets'][1].update(hotkey='F7', hidden=True)
        path = self.f.root / 'legacy.json'
        path.write_text(json.dumps(backup), encoding='utf-8')
        with patch('program_actions.AppMessageDialog.exec', return_value=1):
            self.assertTrue(self.w.restore_all_settings(path))
        self.assertNotIn('b', self.w.hotkeys.bindings)
        self.assertFalse(self.w.hotkeys.api.active)
        dialog = self.dialog()
        self.assertEqual(dialog.model_shortcut_editors['b'].keySequence().toString(), 'F7')
        dialog.accept()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(decode_backup(self.w._backup_document())[0][1]['hotkey'], 'F7')
        repair = self.dialog()
        repair.model_panel.visibility['b'].setChecked(True)
        repair.accept()
        self.assertTrue(repair.error_label.text())
        self.assertTrue(self.w.presets[1]['hidden'])
        repair.model_shortcut_editors['b'].setKeySequence(QKeySequence('Alt+F7'))
        repair.accept()
        self.assertEqual(repair.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(self.w.hotkeys.bindings['b'][1], 'Alt+F7')

    def test_backup_allows_dormant_duplicate_but_restore_does_not_register_it(self):
        self.hide_b()
        self.w.set_model_hotkey('a', 'Ctrl+Alt+1')
        state = self.w._collect_runtime_state()
        backup = encode_backup(self.w.presets, state)
        presets, restored = decode_backup(backup)
        self.assertEqual(presets[1]['hotkey'], 'Ctrl+Alt+1')
        path = self.f.root / 'hidden-backup.json'
        path.write_text(json.dumps(backup), encoding='utf-8')
        with patch.object(fixtures.main_window.AppMessageDialog, 'exec', return_value=1):
            self.assertTrue(self.w.restore_all_settings(path))
        self.assertEqual(self.w.presets[1]['hotkey'], 'Ctrl+Alt+1')
        self.assertNotIn('b', self.w.hotkeys.bindings)
        self.assertIn('a', self.w.hotkeys.bindings)

    def test_bulk_buttons_and_hints_fit_all_languages(self):
        for index, language in enumerate(SUPPORTED_LANGUAGES):
            self.w.on_language_changed(index, persist=False)
            dialog = self.dialog()
            dialog.tabs.setCurrentIndex(2)
            dialog.show()
            self.app.processEvents()
            panel = dialog.model_panel
            self.assertEqual(panel.hide_all_button.text(), tr('すべて非表示'))
            self.assertEqual(panel.show_all_button.text(), tr('すべて再表示'))
            self.assertFalse(panel.hide_all_button.geometry().intersects(panel.show_all_button.geometry()))
            for button in (panel.hide_all_button, panel.show_all_button):
                self.assertLessEqual(button.fontMetrics().horizontalAdvance(button.text()) + 28, button.width(), language)
            panel.grab().save(str(Path(os.environ['RVC_TEST_PREVIEW_DIR']) / ('bulk-' + language + '.png')))
            dialog.hide()


if __name__ == '__main__':
    unittest.main()
