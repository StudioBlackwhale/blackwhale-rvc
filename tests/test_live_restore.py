import json
import unittest
from copy import deepcopy
from unittest.mock import patch, MagicMock
from PySide6.QtCore import Qt, QPoint, QEvent, QCoreApplication
from PySide6.QtWidgets import QLineEdit, QPushButton, QDialog, QFileDialog
import test_model_settings as fixtures
import main_window
from program_settings import ProgramSettingsDialog, encode_backup, restore_pair
from fade_modes import MODE_KEY
from realtime_timing import FADE_KEY, LOOKAHEAD_KEY
from ui_i18n import set_language
from theme_manager import set_dark


class LiveRestoreTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass(); self.fixture.setUp()
        self.window, self.app = self.fixture.window, self.fixture.app
        self.window.hotkeys.api = MagicMock()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.addCleanup(set_dark, False)

    def restore(self, document):
        path = self.fixture.root/'incoming.json'
        path.write_text(json.dumps(document), encoding='utf-8')
        with patch('program_actions.AppMessageDialog') as message:
            message.return_value.exec.return_value = 1
            result = self.window.restore_all_settings(path)
            self.messages = message.call_args_list
        return result

    def test_live_restore_all_owners_and_next_save(self):
        w = self.window
        state = w._collect_runtime_state()
        state.update(language='ko_KR', preset_id='new', close_to_tray=False,
                     audio_input='Absent mic', audio_input_index=99,
                     audio_monitor='Absent monitor', audio_monitor_host='WASAPI', audio_monitor_index=91,
                     monitor_volume=.37, algorithm='fcpe', output_mode='both',
                     output_enabled=True, monitor_enabled=True, wasapi_exclusive=True,
                     dpdfnet_enabled=True, vocoder=True, adaptive_f0_enabled=True)
        state['parameters']['ピッチ'] = 8
        state['program'].update(dark_mode=True, auto_start=True, start_last=True,
                                hotkeys_enabled=False, shortcuts={'convert':'Ctrl+Alt+F20'})
        presets = [dict(id='new', name='Restored', model_path='new.pth', hotkey='Ctrl+Alt+F21')]
        self.assertTrue(self.restore(encode_backup(presets, state)), self.messages)
        self.assertEqual(w.selected_preset_id, 'new')
        self.assertEqual(w.current_paths['model_path'], 'new.pth')
        self.assertEqual(w.runtime_state['audio_input'], 'Absent mic')
        self.assertTrue(w.audio_input_combo.currentData()['missing'])
        self.assertEqual(w.runtime_state['audio_monitor'], 'Absent monitor')
        self.assertEqual(w.runtime_state['audio_monitor_host'], 'WASAPI')
        # A legacy linear value is shown on the nearest whole-dB step (0.37 -> -9 dB).
        self.assertAlmostEqual(w.runtime_state['monitor_volume'], 10 ** (-9 / 20))
        self.assertEqual(w.runtime_state['algorithm'], 'fcpe')
        self.assertEqual(w.runtime_state['parameters']['ピッチ'], 8)
        self.assertTrue(w.runtime_state['adaptive_f0_enabled'])
        self.assertTrue(w.wasapi_exclusive_check.isChecked())
        self.assertEqual(w.output_mode, 'both')
        self.assertEqual(w.language, 'ko_KR')
        self.assertFalse(w.close_to_tray)
        self.assertTrue(w.program_preferences['auto_start'])
        self.assertTrue(w.hotkeys.paused)
        self.assertEqual(set(w.hotkeys.bindings), {'new', 'app:convert'})
        self.assertFalse(w.hotkeys.closed)
        self.assertTrue(w._save_ui_state())
        disk = json.loads(main_window.UI_STATE_PATH.read_text())
        self.assertEqual(disk['preset_id'], 'new')
        self.assertEqual(disk['language'], 'ko_KR')
        self.assertTrue(disk['program']['auto_start'])
        w._startup_actions()
        w.backend_controller.reset_for_settings_restore.assert_called_once()
        w.backend_controller.reset_audio_devices.assert_not_called()
        w.backend_controller.start.assert_not_called()
        self.assertEqual(len(w.history_backups()), 1)

    def test_empty_backup_clears_selection_and_old_parameters(self):
        self.fixture.general_row().set_value(-9)
        self.assertTrue(self.restore(encode_backup([], {})), self.messages)
        self.assertEqual(self.window.presets, [])
        self.assertIsNone(self.window.selected_preset_id)
        self.assertEqual(self.window.current_paths['model_path'], '')
        self.assertEqual(self.window.runtime_state['parameters']['ピッチ'], 17)
        self.assertFalse(self.window.runtime_state['adaptive_f0_enabled'])

    def test_backup_restores_actual_timing_in_both_fade_modes(self):
        for integrated, fade, lookahead in ((True, .04, .46), (False, .15, .30)):
            with self.subTest(integrated=integrated):
                state = self.window._collect_runtime_state()
                state['parameters'].update({FADE_KEY: fade, LOOKAHEAD_KEY: lookahead, 'サンプリング長さ': .10})
                state[MODE_KEY].update(integrated=integrated, combined=.50, separate_saved=True,
                                       fade=fade, lookahead=lookahead)
                self.assertTrue(self.restore(encode_backup(self.window.presets, state)), self.messages)
                restored = self.window._collect_runtime_state()
                self.assertEqual(restored[MODE_KEY]['integrated'], integrated)
                self.assertEqual(restored['parameters'][FADE_KEY], fade)
                self.assertEqual(restored['parameters'][LOOKAHEAD_KEY], lookahead)

    def test_auto_start_choice_survives_restore_and_is_used_at_next_launch(self):
        w = self.window
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                state = w._collect_runtime_state()
                state['program'].update(start_last=True, auto_start=enabled)
                self.assertTrue(self.restore(encode_backup(w.presets, state)))
                self.assertEqual(w.program_preferences['auto_start'], enabled)
                self.assertEqual(json.loads(main_window.UI_STATE_PATH.read_text())['program']['auto_start'], enabled)
                with patch.object(w, 'on_start_clicked') as start, patch.object(w, '_request_backend_preload') as preload:
                    w._startup_actions()
                    start.assert_not_called()
                    preload.assert_not_called()
                    # A fresh process has no one-time restore guard.
                    del w._skip_startup_actions
                    w._startup_actions()
                    self.assertEqual(start.call_count, int(enabled))
                    self.assertEqual(preload.call_count, int(not enabled))

    def test_auto_start_does_not_substitute_first_model_after_hiding_selected(self):
        w = self.window
        w.program_preferences.update(startup_mode='realtime', auto_start=True, start_last=True)
        w.hide_model('a')
        self.assertIsNone(w.selected_preset_id)
        self.assertTrue(w._save_ui_state())
        # Neither launch may implicitly remember a fallback selection.
        for _ in range(2):
            fresh = self.fixture.create_window()
            self.assertIsNone(fresh.selected_preset_id)
            fresh._startup_actions()
            fresh.backend_controller.start.assert_not_called()
            self.assertTrue(fresh._save_ui_state())

    def test_auto_start_checks_for_a_changed_selection_before_the_timer(self):
        w = self.window
        w.program_preferences.update(startup_mode='realtime', auto_start=True, start_last=True)
        self.assertEqual(w.ui_state['preset_id'], 'a')
        w.select_preset('b')
        w._startup_actions()
        w.backend_controller.start.assert_not_called()

    def test_failed_final_journal_delete_preserves_window_sections_on_next_save(self):
        from pathlib import Path
        w = self.window
        w.ui_state['mini_window'] = dict(x=120, y=95, width=540)
        w.ui_state['file_converter'] = dict(export_dir=str(self.fixture.root / 'audio'),
                                            text_export_dir=str(self.fixture.root / 'voice'),
                                            output_format='flac', sample_rate=44100)
        self.assertTrue(w._save_ui_state())
        before = w._ui_state_sections()
        original = main_window.UI_STATE_PATH.read_bytes()
        journal = main_window.UI_STATE_PATH.with_name('settings-restore-journal.json')
        unlink = Path.unlink
        failures = []

        def fail_once(path, *args, **kwargs):
            if path == journal and not failures:
                failures.append(path)
                raise PermissionError('journal temporarily busy')
            return unlink(path, *args, **kwargs)

        with patch.object(Path, 'unlink', fail_once):
            self.assertFalse(self.restore(encode_backup([], {})))
        self.assertEqual(failures, [journal])
        self.assertFalse(journal.exists())
        self.assertEqual(main_window.UI_STATE_PATH.read_bytes(), original)
        self.assertEqual(w._ui_state_sections(), before)
        self.assertTrue(w._save_ui_state())
        saved = json.loads(main_window.UI_STATE_PATH.read_text(encoding='utf-8'))
        self.assertEqual({key: saved.get(key) for key in before}, before)

    def test_open_file_widgets_refresh_legacy_protection_and_filter_defaults(self):
        w = self.window
        self.assertTrue(w.enter_file_mode())
        self.addCleanup(w.shutdown_file_conversion)
        state = w._collect_runtime_state()
        state['file_converter'] = dict(protect=.33, filter_radius=7, filter_version=2)
        presets = deepcopy(w.presets)
        params = {'子音・息の保護': 19, '音高の平滑化': 1}
        presets[1]['file_settings'] = dict(version=1, values=dict(parameters=params))
        self.assertTrue(self.restore(encode_backup(presets, state)))
        for identifier, expected in (('a', (34, 3)), ('b', (19, 1)), ('a', (34, 3))):
            w.select_preset(identifier)
            self.assertEqual(tuple(w._file_row(key).value_box.value() for key in params), expected)
        del state['file_converter']
        self.assertTrue(self.restore(encode_backup(presets, state)))
        self.assertEqual(tuple(w._file_row(key).value_box.value() for key in params), (0, 0))

    def test_restored_text_destination_replaces_or_clears_an_existing_panel(self):
        # The title bar discovers available modes at window construction.
        with patch('tts_bridge.bundled_chatterbox', return_value=True):
            self.window = self.fixture.create_window()
            w = self.window
            w.hotkeys.api = MagicMock()
            self.assertTrue(w.enter_text_mode())
        self.addCleanup(w.shutdown_file_conversion)
        panel = w.text_card_frame
        panel.set_folder(str(self.fixture.root / 'previous'))
        folder = str(self.fixture.root / 'restored')
        state = w._collect_runtime_state()
        state['file_converter'] = dict(text_export_dir=folder)
        self.assertTrue(self.restore(encode_backup(w.presets, state)))
        self.assertEqual(panel.folder, folder)
        del state['file_converter']
        self.assertTrue(self.restore(encode_backup(w.presets, state)))
        self.assertEqual(panel.folder, '')

    def test_offline_conversion_prevents_restore_before_opening_backup(self):
        w = self.window
        self.assertTrue(w.enter_file_mode())
        self.addCleanup(w.shutdown_file_conversion)
        with patch.object(type(w.file_conversion), 'is_running', property(lambda _: True)):
            self.assertFalse(self.restore(encode_backup([], {})))
        w.backend_controller.reset_for_settings_restore.assert_not_called()
        self.assertEqual(w.selected_preset_id, 'a')

    def test_runtime_failure_rolls_back_disk_memory_and_hotkeys(self):
        w = self.window
        w.hotkeys.assign('a', 'Ctrl+Alt+F22')
        before = {p: p.read_bytes() for p in (main_window.PRESETS_PATH, main_window.UI_STATE_PATH)}
        old_presets, old_state = deepcopy(w.presets), w._collect_runtime_state()
        original = w._apply_live_backup
        calls = []
        def fail_once(presets, state):
            calls.append(1)
            original(presets, state)
            if len(calls) == 1: raise RuntimeError('injected runtime failure')
        with patch.object(w, '_apply_live_backup', side_effect=fail_once):
            self.assertFalse(self.restore(encode_backup([], {})))
        self.assertEqual(len(calls), 2)
        self.assertEqual(w.presets, old_presets)
        self.assertEqual(w._collect_runtime_state(), old_state)
        self.assertIn('a', w.hotkeys.bindings)
        self.assertTrue(all(path.read_bytes()==content for path,content in before.items()))
        self.assertFalse(w._settings_restart_required)
        self.assertFalse(main_window.UI_STATE_PATH.with_name('settings-restore-journal.json').exists())

    def test_hotkey_conflict_never_changes_files(self):
        w = self.window
        before = main_window.PRESETS_PATH.read_bytes()
        state = w._collect_runtime_state()
        state['program']['shortcuts']={'convert':'Ctrl+Alt+F23'}
        w.hotkeys.api.register.side_effect = ValueError('occupied')
        self.assertFalse(self.restore(encode_backup([], state)))
        self.assertEqual(main_window.PRESETS_PATH.read_bytes(), before)
        self.assertEqual(len(w.presets),2)

    def test_busy_backend_prevents_restore(self):
        for key in ('is_running','is_starting','is_preloading'):
            setattr(self.window.backend_controller,key,True)
            self.assertFalse(self.restore(encode_backup([],{})))
            setattr(self.window.backend_controller,key,False)
        self.assertEqual(self.window.history_backups(),[])

    def test_dialog_restore_keeps_new_theme_language(self):
        state = self.window._collect_runtime_state()
        state['language']='zh_TW'
        state['program']['dark_mode']=True
        dialog = ProgramSettingsDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        from program_actions import ProgramActions
        def restore_from_dialog(*args):
            if args: return ProgramActions.restore_all_settings(self.window, *args)
            return self.restore(encode_backup([],state))
        with patch.object(self.window,'restore_all_settings',side_effect=restore_from_dialog):
            dialog._restore()
        self.assertEqual(dialog.result(),QDialog.Accepted)
        self.assertEqual(self.window.language,'zh_TW')
        from theme_manager import is_dark
        self.assertTrue(is_dark())

    def test_shortcut_field_geometry_and_painted_background(self):
        for dark in (False,True):
            set_dark(dark)
            dialog = ProgramSettingsDialog(self.window)
            dialog.tabs.setCurrentIndex(3); dialog.show(); self.app.processEvents()
            for edit in dialog.shortcut_editors.values():
                inner = edit.findChild(QLineEdit)
                self.assertGreaterEqual(edit.height(),38)
                self.assertGreaterEqual(inner.height(),26)
                self.assertLess(inner.geometry().bottom(),edit.height())
                img = edit.grab().toImage()
                self.assertNotEqual(img.pixelColor(img.width()//2,3),img.pixelColor(0,0))
            for button in dialog.findChildren(QPushButton):
                self.assertFalse(button.autoDefault())
                self.assertFalse(button.isDefault())
            dialog.hide(); dialog.deleteLater()

    def test_info_licenses_fill_bottom_and_are_expanded(self):
        dialog=ProgramSettingsDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        dialog.tabs.setCurrentIndex(5); dialog.show(); self.app.processEvents()
        pane=dialog.tabs.widget(5); browser=dialog.licenses_browser
        self.assertGreaterEqual(browser.height(),200)
        self.assertLessEqual(browser.height(),220)
        self.assertLessEqual(abs(dialog.brand_logo_column.width()-dialog.brand_identity_column.width()),1)
        self.assertLessEqual(pane.height()-browser.geometry().bottom(),20)

    def test_file_dialog_removes_defaults_without_changing_windows_preferences(self):
        dialog=QFileDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        dialog.setAcceptMode(QFileDialog.AcceptSave)
        dialog.show(); self.app.processEvents()
        controls=dialog.findChildren(QPushButton)
        self.assertTrue(controls)
        self.assertTrue(all(not b.isDefault() and not b.autoDefault() for b in controls))
        dialog.reject()

    def test_focused_button_keeps_enter_activation_without_default(self):
        from PySide6.QtTest import QTest
        dialog=QDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        button=QPushButton('Cancel',dialog)
        clicks=[]; button.clicked.connect(lambda:clicks.append(True))
        dialog.show(); button.setFocus(); self.app.processEvents()
        QTest.keyClick(button,Qt.Key_Return)
        self.assertEqual(clicks,[True])
        self.assertFalse(button.isDefault())
        dialog.reject()


class RestoreBackendTests(unittest.TestCase):
    def setUp(self):
        import test_latest_model
        self.fixture=test_latest_model.LatestModelTests()
        self.fixture.setUpClass(); self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.addCleanup(self.fixture.doCleanups)
        self.c,self.e=self.fixture.c,self.fixture.e
        self.e.release=MagicMock(return_value=True)
        self.e.take_stream_status_counts=MagicMock(return_value={})
        self.e.take_runtime_error=MagicMock(return_value=None)
        self.e.take_adaptive_f0_failure=MagicMock(return_value=None)

    def test_idle_cache_invalidated_and_stale_completion_ignored(self):
        old=self.c._model_generation
        self.c._pending_restart_settings=object()
        self.c.reset_for_settings_restore()
        self.assertGreater(self.c._model_generation,old)
        self.assertIsNone(self.c._pending_restart_settings)
        self.e.release.assert_called_once()
        self.assertEqual(self.e._latest_metrics, (0,0,0,-1))
        self.assertFalse(self.e._metrics_dirty)
        self.e.take_runtime_error.assert_called_once()
        self.c._finish_model_request(old,False,True,'')
        self.assertEqual(self.fixture.events,[])

    def test_retiring_worker_is_not_released(self):
        self.c._thread=MagicMock()
        self.c._thread.is_alive.return_value=True
        with self.assertRaises(Exception): self.c.reset_for_settings_restore()
        self.e.release.assert_not_called()
        self.c._thread=None

    def test_pending_stream_close_prevents_restore(self):
        self.e._closing_stream=True
        with self.assertRaises(Exception): self.c.reset_for_settings_restore()
        self.e.release.assert_not_called()
        self.e._closing_stream=False
