import json
from copy import deepcopy
from pathlib import Path
import os
import unittest
from unittest.mock import patch

import test_model_settings as fixtures
from test_global_hotkeys import FakeApi
from global_hotkeys import GlobalHotkeys
import main_window
from program_settings import preferences, ProgramSettingsDialog, encode_backup, decode_backup, restore_pair, recover_restore
from model_settings import encode_settings
from ui_i18n import set_language


class ProgramSettingsTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.window = self.fixture.window
        self.window.hotkeys.close()
        self.window.hotkeys = GlobalHotkeys(self.window, api=FakeApi())
        self.addCleanup(self.window.hotkeys.close)

    def test_preferences_have_safe_defaults(self):
        self.assertFalse(preferences(None)['auto_start'])
        self.assertFalse(preferences(dict(start_last=False, auto_start=True))['auto_start'])
        self.assertTrue(preferences(dict(preload='false'))['preload'])

    def test_apply_persists_without_touching_model_settings(self):
        before = deepcopy(self.window.presets)
        prefs = preferences(dict(preload=False, start_last=False, shortcuts={'output': 'Ctrl+Alt+9'}))
        self.window.apply_program_preferences(prefs, False, 'ko_KR', True)
        state = json.loads(main_window.UI_STATE_PATH.read_text(encoding='utf-8'))
        self.assertEqual(state['program'], self.window.program_preferences)
        self.assertFalse(state['close_to_tray'])
        self.assertTrue(state['wasapi_exclusive'])
        self.assertEqual(self.window.presets, before)
        self.assertEqual(self.window.language, 'ko_KR')
        restarted = self.fixture.create_window()
        self.assertIsNone(restarted.selected_preset_id)
        restarted.hotkeys.close()

    def test_monitor_delay_survives_restart_without_editing_presets(self):
        before = deepcopy(self.window.presets)
        dialog = ProgramSettingsDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        delay = dialog.monitor_delay_spin
        self.assertEqual((delay.minimum(), delay.maximum(), delay.singleStep()), (0, 300, 5))
        self.assertEqual((delay.value(), delay.suffix()), (50, ' ms'))
        self.assertTrue(dialog.tabs.widget(1).isAncestorOf(delay))
        delay.setValue(75)
        self.assertEqual(dialog.monitor_delay_slider.value(), 75)
        dialog.monitor_delay_slider.setValue(85)
        self.assertEqual(delay.value(), 85)
        dialog.low_latency_monitor_check.setChecked(True)
        self.assertFalse(dialog.monitor_delay_slider.isEnabled())
        self.assertFalse(delay.isEnabled())
        dialog.low_latency_monitor_check.setChecked(False)
        self.assertTrue(delay.isEnabled())
        self.assertTrue(dialog.monitor_delay_slider.isEnabled())
        dialog.accept()
        current = self.window._collect_runtime_state()
        disk = json.loads(main_window.UI_STATE_PATH.read_text(encoding='utf-8'))
        self.assertEqual(disk['program']['monitor_delay_ms'], 85)
        self.assertEqual(disk['monitor_delay_ms'], 85)
        self.assertEqual(current['monitor_delay_ms'], 85)
        self.assertEqual(self.window.presets, before)
        restored = self.fixture.create_window()
        self.addCleanup(restored.hotkeys.close)
        self.assertEqual(restored._collect_runtime_state()['monitor_delay_ms'], 85)

    def test_delay_cancel_and_invalid_preferences(self):
        dialog = ProgramSettingsDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        dialog.monitor_delay_spin.setValue(160)
        with patch.object(dialog, '_ask_save_changes', return_value=2) as prompt:
            dialog.reject()
            prompt.assert_called_once_with()
        self.assertEqual(self.window._collect_runtime_state()['monitor_delay_ms'], 50)
        for bad in (True, -1, '50', 3.3, float('inf'), None, 301):
            self.assertEqual(preferences(dict(monitor_delay_ms=bad))['monitor_delay_ms'], 50)
        for valid in (0, 35, 121, 300):
            self.assertEqual(preferences(dict(monitor_delay_ms=valid))['monitor_delay_ms'], valid)

    def test_conflict_rolls_back_disk_preferences_and_native_keys(self):
        self.window.set_model_hotkey('a', 'Ctrl+Alt+1')
        before = deepcopy(self.window.program_preferences)
        disk = main_window.UI_STATE_PATH.read_bytes()
        with self.assertRaises(ValueError):
            self.window.apply_program_preferences(preferences(dict(shortcuts={'output':'Ctrl+Alt+1'})), False, 'en_US', True)
        self.assertEqual(self.window.program_preferences, before)
        self.assertEqual(main_window.UI_STATE_PATH.read_bytes(), disk)
        self.assertEqual(len(self.window.hotkeys.api.active), 1)

    def test_failed_write_restores_native_shortcuts(self):
        self.window.set_model_hotkey('a', 'Ctrl+Alt+1')
        old = deepcopy(self.window.hotkeys.bindings)
        with patch.object(main_window, '_atomic_write_json', side_effect=OSError('denied')), self.assertRaises(OSError):
            self.window.apply_program_preferences(preferences(dict(shortcuts={'output':'Ctrl+Alt+2'})), False, 'en_US', True)
        self.assertEqual(self.window.hotkeys.bindings, old)
        self.assertEqual(len(self.window.hotkeys.api.active), 1)

    def test_global_shortcut_map_can_swap_and_pause(self):
        manager = self.window.hotkeys
        manager.replace_all({'app:output':'Ctrl+Alt+1', 'app:pause':'Ctrl+Alt+2'})
        manager.replace_all({'app:output':'Ctrl+Alt+2', 'app:pause':'Ctrl+Alt+1'})
        manager.set_paused(True)
        self.assertEqual(manager.registered, {manager.bindings['app:pause'][0]})
        manager.suspend()
        manager.resume()
        self.assertEqual(len(manager.registered), 1)
        manager.set_paused(False)
        self.assertEqual(len(manager.registered), 2)

    def test_global_output_and_monitor_toggles(self):
        self.window._on_program_shortcut('monitor')
        self.assertEqual(self.window.output_mode, 'both')
        self.window._on_program_shortcut('output')
        self.assertEqual(self.window.output_mode, 'monitor')

    def test_passthrough_shortcut_skips_confirmation_and_assignment_warns(self):
        from PySide6.QtGui import QKeySequence
        self.window.program_preferences['confirm_passthrough'] = True
        with patch('main_window.AppMessageDialog') as message:
            self.window._on_program_shortcut('passthrough')
            message.assert_not_called()
        self.assertTrue(self.window.passthrough_button.isChecked())
        self.assertTrue(self.window.runtime_state['passthrough'])
        self.window._on_program_shortcut('passthrough')
        self.assertFalse(self.window.passthrough_button.isChecked())

        dialog = ProgramSettingsDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        edit = dialog.shortcut_editors['passthrough']
        with patch('widgets.AppMessageDialog') as message:
            message.return_value.exec.return_value = True
            edit.setKeySequence(QKeySequence('Ctrl+Alt+F13'))
            self.assertEqual(message.call_count, 1)
            self.assertIn('確認なし', message.call_args.args[1])
            edit.clear()
            self.assertEqual(message.call_count, 1)

    def test_startup_policy_and_preload_opt_out(self):
        controller = self.window.backend_controller
        self.window.program_preferences['preload'] = False
        controller.reset_mock()
        self.window._startup_actions()
        controller.preload.assert_not_called()
        controller.start.assert_not_called()
        self.window.program_preferences['auto_start'] = True
        self.window._startup_actions()
        controller.start.assert_called_once()

    def test_disabled_preload_does_not_block_running_model_switch(self):
        self.window.program_preferences['preload'] = False
        controller = self.window.backend_controller
        controller.is_running = True
        controller.reset_mock()
        self.window.select_preset('b')
        self.assertEqual(controller.update.call_args.args[0]['model_path'], 'b.pth')

    def test_duplicate_shares_paths_clears_shortcut_and_does_not_switch(self):
        self.window.set_model_hotkey('a', 'Ctrl+Alt+1')
        self.fixture.general_row().set_value(8)
        controller = self.window.backend_controller
        controller.is_running = True
        controller.reset_mock()
        self.window.duplicate_model('a')
        duplicate = self.window.presets[1]
        self.assertEqual(duplicate['model_path'], 'a.pth')
        self.assertEqual(duplicate['hotkey'], '')
        self.assertNotEqual(duplicate['id'], 'a')
        self.assertEqual(duplicate['settings'], encode_settings(self.window._collect_runtime_state()))
        self.assertEqual(self.window.selected_preset_id, 'a')
        controller.update.assert_not_called()
        controller.preload.assert_not_called()

    def test_context_edit_other_model_does_not_switch(self):
        controller = self.window.backend_controller
        controller.is_running = True
        controller.reset_mock()
        with patch.object(main_window, 'ModelPresetDialog') as cls:
            cls.return_value.exec.return_value = 1
            cls.return_value.action = 'save'
            cls.return_value.data.return_value = dict(name='B edited', model_path='new.pth', index_path='', icon_path='')
            self.window.open_edit_model_dialog('b')
        self.assertEqual(self.window.selected_preset_id, 'a')
        self.assertEqual(self.window.presets[1]['model_path'], 'new.pth')
        controller.update.assert_not_called()
        controller.preload.assert_not_called()

    def test_delete_other_model_preserves_current_audio(self):
        controller = self.window.backend_controller
        controller.is_running = True
        controller.reset_mock()
        with patch.object(main_window.AppMessageDialog, 'exec', return_value=1):
            self.window.delete_selected_preset('b')
        self.assertEqual(self.window.selected_preset_id, 'a')
        controller.update.assert_not_called()

    def test_export_import_targets_clicked_not_selected_model(self):
        path = self.fixture.root / 'model.json'
        self.fixture.general_row().set_value(8)
        self.window.export_model_settings(path, 'a')
        controller = self.window.backend_controller
        controller.is_running = True
        controller.reset_mock()
        with patch.object(main_window.AppMessageDialog, 'exec', return_value=1):
            self.assertTrue(self.window.import_model_settings(path, 'b'))
        self.assertEqual(self.window.selected_preset_id, 'a')
        self.assertEqual(self.window.presets[1]['settings'], encode_settings(self.window._collect_runtime_state()))
        controller.update.assert_not_called()

    def test_backup_roundtrip_and_duplicate_validation(self):
        self.fixture.save()
        document = encode_backup(self.window.presets, self.window._collect_runtime_state())
        presets, state = decode_backup(document)
        self.assertEqual(presets, self.window.presets)
        self.assertEqual(state['program'], self.window.program_preferences)
        document['presets'].append(deepcopy(document['presets'][0]))
        with self.assertRaises(ValueError):
            decode_backup(document)

    def test_export_history_and_restore_keep_selected_snapshot_separate_from_live_controls(self):
        from model_management import SnapshotEditor
        row = self.fixture.general_row()
        row.value_box.setValue(17)
        dialog = ProgramSettingsDialog(self.window)
        self.addCleanup(dialog.deleteLater)

        def edit(editor):
            editor.rows['ピッチ'].value_box.setValue(9)
            return 1

        with patch.object(SnapshotEditor, 'exec', edit):
            dialog.model_panel.edit_snapshot()
        dialog.accept()
        saved = json.loads(main_window.PRESETS_PATH.read_text(encoding='utf-8'))[0]['settings']
        self.assertEqual(saved['values']['parameters']['ピッチ'], 9)
        self.assertEqual(row.value_box.value(), 17)
        path = self.fixture.root / 'export.json'
        with patch('program_actions.QFileDialog.getSaveFileName', return_value=(str(path), '')):
            self.window.backup_all_settings()
        history = self.window.create_history_backup('test')
        for document_path in (path, self.window._history_directory() / history):
            with self.subTest(path=document_path):
                presets, state = decode_backup(json.loads(document_path.read_text(encoding='utf-8')))
                self.assertEqual(presets[0]['settings'], saved)
                self.assertEqual(state['parameters']['ピッチ'], 17)

        row.value_box.setValue(-3)
        self.fixture.save()
        with patch('program_actions.AppMessageDialog.exec', return_value=1):
            self.assertTrue(self.window.restore_all_settings(path))
        self.assertEqual(row.value_box.value(), 17)
        self.assertEqual(json.loads(main_window.UI_STATE_PATH.read_text(encoding='utf-8'))['parameters']['ピッチ'], 17)
        self.assertEqual(json.loads(main_window.PRESETS_PATH.read_text(encoding='utf-8'))[0]['settings'], saved)
        self.window.select_preset('b')
        self.window.select_preset('a')
        self.assertEqual(row.value_box.value(), 9)

    def test_export_does_not_create_a_snapshot_for_an_unsaved_model(self):
        self.assertNotIn('settings', self.window.presets[0])
        presets, _ = decode_backup(self.window._backup_document())
        self.assertNotIn('settings', presets[0])

    def test_restore_pair_rolls_back_when_second_write_fails(self):
        paths = (main_window.PRESETS_PATH, main_window.UI_STATE_PATH)
        original = [p.read_bytes() for p in paths]
        def writer(path, data):
            if path == paths[1]:
                raise OSError('denied')
            main_window._atomic_write_json(path, data)
        with self.assertRaises(OSError):
            restore_pair(*paths, [], {}, writer)
        self.assertEqual([p.read_bytes() for p in paths], original)

    def test_backup_rejects_values_that_could_break_next_startup(self):
        for key, value in (('algorithm', {}), ('sample_rate', 'bad'), ('parameters', {'ピッチ': []}),
                           ('audio_monitor_host', []), ('adaptive_f0_center_strength', [])):
            state = self.window._collect_runtime_state()
            state[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                decode_backup(encode_backup(self.window.presets, state))

    def test_restore_applies_live_and_exit_preserves_restored_state(self):
        path = self.fixture.root / 'backup.json'
        state = self.window._collect_runtime_state()
        state['program']['auto_start'] = True
        path.write_text(json.dumps(encode_backup([], state)), encoding='utf-8')
        with patch('program_actions.QFileDialog.getOpenFileName', return_value=(str(path), '')), patch.object(main_window.AppMessageDialog, 'exec', return_value=1):
            self.assertTrue(self.window.restore_all_settings())
        self.assertFalse(self.window._settings_restart_required)
        self.assertTrue(self.window._save_ui_state())
        self.assertEqual(self.window.presets, [])
        self.assertIsNone(self.window.selected_preset_id)
        self.assertEqual(json.loads(main_window.PRESETS_PATH.read_text()), [])
        self.assertTrue(json.loads(main_window.UI_STATE_PATH.read_text())['program']['auto_start'])

    def test_dialog_renders_three_languages_and_all_tabs(self):
        self.window.show()
        output = Path(os.environ['TEMP']).parent / 'ui-preview'
        output.mkdir(exist_ok=True)
        for language in (0, 1, 2):
            self.window.language_combo.setCurrentIndex(language)
            self.window.resize(1000, 810)
            self.fixture.app.processEvents()
            self.assertTrue(self.window.grab().save(str(output / f'main-{language}.png')))
            dialog = ProgramSettingsDialog(self.window)
            self.addCleanup(dialog.deleteLater)
            dialog.show()
            self.fixture.app.processEvents()
            for index in range(dialog.tabs.count()):
                dialog.tabs.setCurrentIndex(index)
                self.fixture.app.processEvents()
                self.assertTrue(dialog.grab().save(str(output / f'settings-{language}-{index}.png')))
            dialog.reject()
