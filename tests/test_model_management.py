"""Client-only model settings management and mode selector regressions."""
from copy import deepcopy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch, PropertyMock
from PySide6.QtCore import Qt, QPoint, QPointF
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest

import test_model_settings as fixtures
from model_management import SnapshotEditor, initial_snapshot
from model_settings import encode_settings, factory_settings
from program_settings import ProgramSettingsDialog
from ui_i18n import set_language, tr

main_window = fixtures.main_window


class ModelManagementTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.w, self.app = self.fixture.window, self.fixture.app

    def dialog(self):
        dialog = ProgramSettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def editor(self, preset, key):
        editor = SnapshotEditor(preset, key, self.w)
        self.addCleanup(editor.deleteLater)
        return editor

    def stored(self):
        return json.loads(main_window.PRESETS_PATH.read_text(encoding='utf-8'))

    def test_model_tab_has_only_individual_visibility_controls(self):
        dialog = self.dialog()
        self.assertEqual(dialog.tabs.tabText(2), tr('モデル'))
        self.assertTrue(dialog.tabs.widget(2).isAncestorOf(dialog.model_panel))
        for removed in ('sample_models_check', 'sample_models_label', 'show_hidden_button',
                        'hidden_models_hint', 'hidden_models_label'):
            self.assertFalse(hasattr(dialog, removed))

    def test_legacy_hidden_samples_are_staged_as_individually_hidden(self):
        self.w.presets += [dict(id='s1', name='Sample 1', bundled='one', model_path='s1.pth'),
                           dict(id='s2', name='Sample 2', bundled='two', model_path='s2.pth')]
        self.w.program_preferences['show_sample_models'] = False
        before = deepcopy(self.w.presets)
        dialog = self.dialog()
        self.assertFalse(dialog.model_panel.visibility['s1'].isChecked())
        self.assertFalse(dialog.model_panel.visibility['s2'].isChecked())
        self.assertEqual(self.w.presets, before)
        dialog.model_panel.visibility['s1'].setChecked(True)
        dialog.accept()
        self.assertTrue(self.w.program_preferences['show_sample_models'])
        self.assertEqual([p['id'] for p in self.w._visible_presets()], ['a', 'b', 's1'])
        self.assertTrue(next(p for p in self.stored() if p['id'] == 's2')['hidden'])

    def test_cancel_legacy_visibility_migration_never_writes_settings(self):
        self.w.presets[1]['bundled'] = 'demo'
        self.w.program_preferences['show_sample_models'] = False
        before = main_window.PRESETS_PATH.read_bytes()
        dialog = self.dialog()
        with patch.object(dialog, '_ask_save_changes') as prompt:
            dialog.reject()
            prompt.assert_not_called()
        self.assertFalse(self.w.program_preferences['show_sample_models'])
        self.assertNotIn('hidden', self.w.presets[1])
        self.assertEqual(main_window.PRESETS_PATH.read_bytes(), before)

    def test_top_mode_tabs_show_only_selected_snapshot_status(self):
        self.w.presets[0]['settings'] = encode_settings(factory_settings())
        dialog = self.dialog()
        dialog.tabs.setCurrentIndex(2)
        dialog.show()
        self.app.processEvents()
        panel = dialog.model_panel
        self.assertEqual(panel.table.columnCount(), 3)
        self.assertLess(panel.mode.geometry().bottom(), panel.table.mapTo(panel, QPoint()).y())
        self.assertEqual(panel.table.item(0, 2).text(), tr('保存済み'))
        self.assertEqual(panel.edit_button.text(), tr('設定を編集'))
        before = panel.changes()
        panel.mode.setCurrentIndex(1)
        self.assertEqual(panel.settings_key(), 'file_settings')
        self.assertEqual(panel.table.item(0, 2).text(), tr('未保存'))
        self.assertEqual(panel.edit_button.text(), tr('設定を作成'))
        self.assertEqual(panel.delete_button.text(), tr('設定を削除'))
        self.assertFalse(panel.delete_button.isEnabled())
        self.assertEqual(panel.selected()['id'], 'a')
        self.assertEqual(panel.changes(), before)
        panel.mode.setCurrentIndex(0)
        self.assertEqual(panel.table.item(0, 2).text(), tr('保存済み'))
        dialog.hide()

    def test_editor_wheel_scrolls_page_without_changing_slider_or_numeric_field(self):
        editor = self.editor(self.w.presets[0], 'settings')
        editor.show()
        self.app.processEvents()
        bar = editor.scroll.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        for name in ('ピッチ', 'Index使用率'):
            row = editor.rows[name]
            for control in (row.slider, row.value_box, row.value_box.lineEdit()):
                for focused in (False, True):
                    with self.subTest(name=name, control=type(control).__name__, focused=focused):
                        control.setFocus() if focused else control.clearFocus()
                        bar.setValue(0)
                        before = editor.result_snapshot()
                        center = control.rect().center()
                        event = QWheelEvent(QPointF(center), QPointF(control.mapToGlobal(center)),
                                            QPoint(), QPoint(0, -120), Qt.NoButton, Qt.NoModifier,
                                            Qt.ScrollUpdate, False)
                        self.app.sendEvent(control, event)
                        self.assertEqual(editor.result_snapshot(), before)
                        self.assertGreater(bar.value(), 0)
        bar.setValue(0)
        row = editor.rows['ピッチ']
        QTest.mouseClick(row.slider, Qt.LeftButton, pos=row.slider.rect().center())
        self.assertNotEqual(row.value_box.value(), 17)
        row.value_box.setFocus()
        QTest.keyClick(row.value_box, Qt.Key_A, Qt.ControlModifier)
        QTest.keyClicks(row.value_box, '6')
        QTest.keyClick(row.value_box, Qt.Key_Tab)
        self.assertEqual(row.value_box.value(), 6)
        editor.hide()

    def test_output_noise_label_reuses_main_window_translation(self):
        from ui_i18n import LocalLabel
        for language in ('ko_KR', 'en_US', 'ja_JP'):
            set_language(language)
            editor = self.editor(self.w.presets[0], 'settings')
            expected = tr('出力ノイズキャンセル')
            self.assertEqual(editor.flags['output_noise_cancel'].text(), expected)
            self.assertEqual(editor.flags['output_noise_cancel'].accessibleName(), expected)
            if language == 'ko_KR':
                self.assertEqual(expected, '출력 노이즈 제거')

    def test_individual_visibility_is_staged_and_hotkey_is_preserved(self):
        self.w.presets[1]['hotkey'] = 'Ctrl+Alt+1'
        dialog = self.dialog()
        dialog.model_panel.visibility['b'].setChecked(False)
        self.assertNotIn('hidden', self.stored()[1])
        dialog.accept()
        self.assertTrue(self.stored()[1]['hidden'])
        self.assertEqual(self.stored()[1]['hotkey'], 'Ctrl+Alt+1')
        self.assertEqual([p['id'] for p in self.w._visible_presets()], ['a'])

    def test_reveal_only_one_hidden_model(self):
        self.w.presets[0]['hidden'] = self.w.presets[1]['hidden'] = True
        dialog = self.dialog()
        dialog.model_panel.visibility['b'].setChecked(True)
        dialog.accept()
        self.assertTrue(self.stored()[0]['hidden'])
        self.assertNotIn('hidden', self.stored()[1])

    def test_active_model_cannot_be_hidden(self):
        self.w.backend_controller.is_running = True
        dialog = self.dialog()
        dialog.model_panel.visibility['a'].setChecked(False)
        before = main_window.PRESETS_PATH.read_bytes()
        dialog.accept()
        self.assertIn(tr('変換中のモデル'), dialog.error_label.text())
        self.assertEqual(main_window.PRESETS_PATH.read_bytes(), before)

    def test_create_two_distinct_snapshots_preserves_live_values_and_other_data(self):
        dialog = self.dialog()
        state = deepcopy(self.w._collect_runtime_state())
        for preset, pitch in zip(dialog.model_panel.drafts, (5, -7)):
            saved = initial_snapshot(preset, 'settings')
            saved['values']['parameters']['ピッチ'] = pitch
            preset['settings'] = saved
        controller = self.w.backend_controller
        controller.reset_mock()
        dialog.accept()
        self.assertEqual([p['settings']['values']['parameters']['ピッチ'] for p in self.stored()], [5, -7])
        self.assertEqual(self.stored()[0]['extra'], 'keep')
        self.assertEqual(self.w._collect_runtime_state()['parameters'], state['parameters'])
        controller.update.assert_not_called()
        self.assertTrue(self.w.restore_settings_button.isEnabled())
        self.w.select_preset('b')
        self.assertEqual(self.fixture.general_row().value_box.value(), -7)
        self.w.select_preset('a')
        self.assertEqual(self.fixture.general_row().value_box.value(), 5)

    def test_file_defaults_seed_only_shared_realtime_values(self):
        saved = factory_settings()
        saved['parameters'].update({'ピッチ': -6, 'Index使用率': 0.8, '音量バランス': 0.4})
        saved['algorithm'] = 'harvest'
        file = initial_snapshot({'settings': encode_settings(saved)}, 'file_settings')['values']
        self.assertEqual(file['parameters']['ピッチ'], -6)
        self.assertEqual(file['parameters']['Index使用率'], 0.8)
        self.assertEqual(file['parameters']['音量バランス'], 0.4)
        self.assertEqual(file['algorithm'], 'rmvpe')

    def test_saved_snapshot_edit_does_not_dispatch_to_running_backend(self):
        dialog = self.dialog()
        dialog.model_panel.drafts[0]['settings'] = encode_settings(factory_settings())
        controller = self.w.backend_controller
        controller.is_running = True
        controller.reset_mock()
        dialog.accept()
        controller.update.assert_not_called()
        controller.start.assert_not_called()
        controller.preload.assert_not_called()
        self.assertIn('settings', self.stored()[0])

    def test_snapshot_edit_with_audio_preference_change_still_updates_backend(self):
        dialog = self.dialog()
        dialog.model_panel.drafts[0]['settings'] = encode_settings(factory_settings())
        dialog.low_latency_monitor_check.setChecked(True)
        controller = self.w.backend_controller
        controller.is_running = True
        controller.reset_mock()
        dialog.accept()
        controller.update.assert_called_once()
        self.assertTrue(controller.update.call_args.args[0]['monitor_low_latency'])

    def test_edit_file_snapshot_does_not_touch_realtime(self):
        self.w.presets[0]['settings'] = encode_settings(factory_settings())
        original = deepcopy(self.w.presets[0]['settings'])
        dialog = self.dialog()
        draft = dialog.model_panel.drafts[0]
        editor = self.editor(draft, 'file_settings')
        editor.rows['ピッチ'].value_box.setValue(-3)
        draft['file_settings'] = editor.result_snapshot()
        dialog.accept()
        self.assertEqual(self.stored()[0]['settings'], original)
        self.assertEqual(self.stored()[0]['file_settings']['values']['parameters']['ピッチ'], -3)

    def test_delete_snapshot_is_staged_and_cancel_keeps_it(self):
        original = encode_settings(factory_settings())
        self.w.presets[0]['settings'] = original
        dialog = self.dialog()
        with patch('model_management.AppMessageDialog.exec', return_value=1):
            dialog.model_panel.delete_snapshot()
        self.assertNotIn('settings', dialog.model_panel.drafts[0])
        self.assertEqual(self.w.presets[0]['settings'], original)
        with patch.object(dialog, '_ask_save_changes', return_value=2):
            dialog.reject()
        self.assertEqual(self.w.presets[0]['settings'], original)

    def test_save_failure_preserves_registry_and_disk(self):
        dialog = self.dialog()
        dialog.model_panel.drafts[0]['settings'] = encode_settings(factory_settings())
        before = deepcopy(self.w.presets)
        disk = main_window.PRESETS_PATH.read_bytes()
        with patch.object(main_window, '_atomic_write_json', side_effect=OSError('test write failure')):
            dialog.accept()
        self.assertEqual(self.w.presets, before)
        self.assertEqual(main_window.PRESETS_PATH.read_bytes(), disk)
        self.assertTrue(dialog.error_label.text())

    def test_stale_editor_never_overwrites_new_save(self):
        dialog = self.dialog()
        dialog.model_panel.drafts[0]['settings'] = encode_settings(factory_settings())
        self.w.presets[0]['settings'] = {'version': 1, 'values': {'algorithm': 'harvest'}}
        current = deepcopy(self.w.presets)
        dialog.accept()
        self.assertEqual(self.w.presets, current)
        self.assertTrue(dialog.error_label.text())

    def test_deleting_only_file_snapshot_keeps_realtime_and_model(self):
        self.w.presets[0]['settings'] = encode_settings(factory_settings())
        self.w.presets[0]['file_settings'] = initial_snapshot(self.w.presets[0], 'file_settings')
        dialog = self.dialog()
        dialog.model_panel.mode.setCurrentIndex(1)
        with patch('model_management.AppMessageDialog.exec', return_value=1):
            dialog.model_panel.delete_snapshot()
        dialog.accept()
        self.assertNotIn('file_settings', self.stored()[0])
        self.assertIn('settings', self.stored()[0])
        self.assertEqual(self.stored()[0]['model_path'], 'a.pth')

    def test_file_editor_ignores_corrupt_numeric_fields(self):
        preset = {'file_settings': {'version': 1, 'values': {'parameters': {
            'ピッチ': float('nan'), 'Index使用率': 'invalid', '音量バランス': float('inf')}}}}
        editor = self.editor(preset, 'file_settings')
        result = editor.result_snapshot()['values']['parameters']
        self.assertEqual(result['ピッチ'], 0)
        self.assertEqual(result['Index使用率'], 0.3)

    def test_running_file_model_cannot_be_hidden(self):
        self.w.enter_file_mode()
        dialog = self.dialog()
        dialog.model_panel.visibility['a'].setChecked(False)
        with patch.object(type(self.w.file_conversion), 'is_running', new_callable=PropertyMock, return_value=True):
            dialog.accept()
        self.assertFalse(self.w.presets[0].get('hidden'))
        self.assertTrue(dialog.error_label.text())

    def test_realtime_editor_keeps_adaptive_settings(self):
        values = factory_settings()
        values['adaptive_f0_center_strength'] = 0.42
        editor = self.editor({'settings': encode_settings(values)}, 'settings')
        editor.rows['ピッチ'].value_box.setValue(4)
        result = editor.result_snapshot()['values']
        self.assertEqual(result['parameters']['ピッチ'], 4)
        self.assertEqual(result['adaptive_f0_center_strength'], 0.42)

    def test_mode_menu_has_check_and_cancel_keeps_actual_mode(self):
        bar = self.w.title_bar
        self.assertIs(bar.file_button.menu(), bar.mode_menu)
        self.assertTrue(bar.mode_actions['realtime'].isChecked())
        # Explicit mode selection now enters the requested mode instead of toggling.
        with patch.object(self.w, 'enter_file_mode', return_value=False) as switch:
            bar.mode_actions['realtime'].trigger()
            switch.assert_not_called()
            bar.mode_actions['file'].trigger()
            switch.assert_called_once_with()
        self.assertFalse(self.w._file_mode_active())
        self.assertTrue(bar.mode_actions['realtime'].isChecked())
        self.assertFalse(bar.mode_actions['file'].isChecked())
        self.w.enter_file_mode()
        self.assertTrue(bar.mode_actions['file'].isChecked())
        self.assertEqual(bar.file_button.text(), tr('ファイル変換'))
        self.w.leave_file_mode()
        self.assertTrue(bar.mode_actions['realtime'].isChecked())
        self.assertNotIn('v0.0.0', self.w.windowTitle())

    def test_languages_and_preview_geometry(self):
        from theme_manager import set_dark
        folder = os.environ.get('RVC_TEST_PREVIEW_DIR')
        for language in ('ko_KR', 'ja_JP', 'en_US'):
            self.w.on_language_changed(('ja_JP', 'ko_KR', 'en_US').index(language), persist=False)
            dialog = self.dialog()
            dialog.tabs.setCurrentIndex(2)
            dialog.show()
            self.app.processEvents()
            self.assertEqual(dialog.tabs.tabText(2), tr('モデル'))
            self.assertLessEqual(dialog.model_panel.table.horizontalScrollBar().maximum(), 0)
            if folder:
                output = Path(folder)
                output.mkdir(parents=True, exist_ok=True)
                dialog.grab().save(str(output / (language + '-models.png')))
            dialog.hide()
        if folder:
            self.w.resize(1280, 900)
            self.w.show()
            self.app.processEvents()
            self.w.grab().save(str(Path(folder) / 'main.png'))
            editor = self.editor(self.w.presets[0], 'settings')
            editor.show()
            self.app.processEvents()
            editor.grab().save(str(Path(folder) / 'editor.png'))
            editor.hide()


if __name__ == '__main__':
    unittest.main()
