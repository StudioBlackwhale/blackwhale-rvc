"""Staged model details, ordered editors and signed context-field regressions."""
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel

import test_model_settings as fixtures
from model_management import SnapshotEditor, apply_model_edits
from program_settings import ProgramSettingsDialog
from realtime_timing import FADE_KEY, LOOKAHEAD_KEY
from ui_i18n import SUPPORTED_LANGUAGES, retranslate_tree, set_language, tr, wrapped_tooltip
from theme_manager import set_dark

main_window = fixtures.main_window


class SettingsEditorTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.addCleanup(set_dark, False)
        self.w, self.app = self.fixture.window, self.fixture.app
        self.icon = str(Path(main_window.__file__).parent / 'app_icon.png')

    def dialog(self):
        dialog = ProgramSettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def editor(self, key):
        dialog = SnapshotEditor(self.w.presets[0], key, self.w)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_editor_sections_and_parameter_order_match_main_ui(self):
        for key, sections, order in (
                ('settings', ('オーディオ', '一般設定', '性能設定'),
                 ('ノイズゲート', 'ピッチ', '音色', 'Index使用率', '音量バランス', '子音・息の保護',
                  'サンプリング長さ', 'プロセス数', FADE_KEY, LOOKAHEAD_KEY, '追加推論時間')),
                ('file_settings', ('一般設定', 'オーディオ'),
                 ('ピッチ', 'Index使用率', '音量バランス', '音高の平滑化', '子音・息の保護'))):
            editor = self.editor(key)
            if key == 'settings':
                editor.pages[key].integrated_fade_check.setChecked(True)
            editor.show()
            self.app.processEvents()
            headings = editor.pages[editor.key].findChildren(QLabel, 'SnapshotSectionTitle')
            self.assertEqual([label.text() for label in headings], [tr(text) for text in sections])
            body = editor.scroll.widget()
            ys = [editor.rows[title].mapTo(body, QPoint()).y() for title in order]
            self.assertEqual(ys, sorted(set(ys)))
            if key == 'settings':
                y = editor.flags['vocoder'].mapTo(body, QPoint()).y()
                self.assertLess(editor.rows[FADE_KEY].mapTo(body, QPoint()).y(), y)
                self.assertLess(y, editor.rows['追加推論時間'].mapTo(body, QPoint()).y())
                self.assertFalse(hasattr(editor, 'context_row'))
            else:
                for flag in ('dpdfnet_enabled', 'output_noise_cancel'):
                    self.assertGreater(editor.flags[flag].mapTo(body, QPoint()).y(), ys[-1])
            editor.hide()

    def test_model_list_has_small_image_and_updates_after_staged_edit(self):
        self.w.presets[0]['icon_path'] = self.icon
        dialog = self.dialog()
        panel = dialog.model_panel
        self.assertEqual(panel.table.iconSize().width(), 32)
        self.assertFalse(panel.table.item(0, 0).icon().isNull())
        panel.drafts[0].update(name='New name', icon_path='')
        panel.refresh()
        self.assertEqual(panel.table.item(0, 0).text(), 'New name')
        self.assertFalse(panel.table.item(0, 0).icon().isNull())

    def test_metadata_and_snapshot_save_together_without_restarting_conversion(self):
        dialog = self.dialog()
        panel = dialog.model_panel
        before_disk = main_window.PRESETS_PATH.read_bytes()
        before_params = deepcopy(self.w._collect_runtime_state()['parameters'])

        def edit(editor):
            editor.name_edit.setText('Renamed')
            editor.icon_picker.set_path(self.icon)
            editor.rows['ピッチ'].value_box.setValue(-5)
            return 1

        with patch.object(SnapshotEditor, 'exec', edit):
            panel.edit_snapshot()
        self.assertEqual(main_window.PRESETS_PATH.read_bytes(), before_disk)
        self.assertEqual(self.w.presets[0]['name'], 'A')
        self.assertEqual(panel.table.item(0, 0).text(), 'Renamed')
        controller = self.w.backend_controller
        controller.is_running = True
        controller.reset_mock()
        dialog.accept()
        stored = json.loads(main_window.PRESETS_PATH.read_text(encoding='utf-8'))[0]
        self.assertEqual(stored['name'], 'Renamed')
        self.assertEqual(stored['icon_path'], self.icon)
        self.assertEqual(stored['settings']['values']['parameters']['ピッチ'], -5)
        self.assertEqual(self.w._collect_runtime_state()['parameters'], before_params)
        self.assertEqual(self.w.runtime_state['model_name'], 'Renamed')
        self.assertFalse(self.w.footer_avatar.pixmap.isNull())
        controller.start.assert_not_called()
        controller.preload.assert_not_called()
        controller.update.assert_not_called()

    def test_cancelled_editor_and_settings_dialog_leave_metadata_unchanged(self):
        dialog = self.dialog()
        panel = dialog.model_panel
        original = deepcopy(panel.drafts)

        def edit(editor):
            editor.name_edit.setText('Discard me')
            editor.icon_picker.set_path(self.icon)
            return 0

        with patch.object(SnapshotEditor, 'exec', edit):
            panel.edit_snapshot()
        self.assertEqual(panel.drafts, original)
        panel.drafts[0].update(name='Not committed', icon_path=self.icon)
        before_disk = main_window.PRESETS_PATH.read_bytes()
        with patch.object(dialog, '_ask_save_changes', return_value=2):
            dialog.reject()
        self.assertEqual(main_window.PRESETS_PATH.read_bytes(), before_disk)
        self.assertEqual(self.w.presets[0]['name'], 'A')

    def test_failed_save_and_stale_name_edit_do_not_overwrite_existing_data(self):
        dialog = self.dialog()
        dialog.model_panel.drafts[0].update(name='New', icon_path=self.icon)
        before = main_window.PRESETS_PATH.read_bytes()
        with patch.object(main_window, '_atomic_write_json', side_effect=OSError('read only')):
            dialog.accept()
        self.assertEqual(self.w.presets[0]['name'], 'A')
        self.assertEqual(main_window.PRESETS_PATH.read_bytes(), before)
        changed = deepcopy(self.w.presets)
        changed[0]['name'] = 'Changed elsewhere'
        with self.assertRaises(ValueError):
            apply_model_edits(changed, dialog.model_panel.changes())

    def test_empty_name_is_rejected_and_image_clear_does_not_delete_source(self):
        editor = self.editor('settings')
        editor.name_edit.setText('  ')
        with patch('model_management.AppMessageDialog.exec', return_value=1):
            editor.accept()
        self.assertEqual(editor.result(), 0)
        editor.icon_picker.set_path(self.icon)
        with patch('widgets.AppMessageDialog.exec', return_value=1):
            editor.icon_picker.choose_button.click()
        self.assertEqual(editor.model_details()['icon_path'], '')
        self.assertTrue(Path(self.icon).is_file())

    def test_open_editors_never_supply_live_parameters_or_inherit_live_availability(self):
        before = deepcopy(self.w._collect_runtime_state()['parameters'])
        for key in ('settings', 'file_settings'):
            editor = self.editor(key)
            editor.rows['ピッチ'].value_box.setValue(-11)
            editor.algorithm.setCurrentText('harvest')
            self.assertEqual(self.w._collect_runtime_state()['parameters'], before)
            title = 'プロセス数' if key == 'settings' else '音高の平滑化'
            self.assertTrue(editor.rows[title].isEnabled())
            self.assertEqual(editor.rows['ピッチ'].value_box.value(), -11)

    def test_separate_context_fields_keep_storage_and_align_wait_with_protection(self):
        self.w.show()
        self.w.resize(1180, 960)
        # Separate fields exist in the separated (BETA) fade mode; integrated is the default.
        self.w.integrated_fade_check.setChecked(True)
        self.app.processEvents()
        rows = {row.title: row for row in self.w._model_slider_rows()}
        past, future = rows['追加推論時間'], rows[LOOKAHEAD_KEY]
        self.assertFalse(past.isHidden() or future.isHidden())
        past.value_box.setValue(3.25)
        self.assertAlmostEqual(self.w._collect_runtime_state()['parameters']['追加推論時間'], 3.25)
        future.value_box.setValue(.27)
        self.assertAlmostEqual(self.w._collect_runtime_state()['parameters'][LOOKAHEAD_KEY], .27)
        self.assertGreater(past.value_box.x(), past.slider.geometry().right())
        self.assertGreater(future.value_box.x(), future.slider.geometry().right())
        # 追加推論時間 stays the last performance row, level with the last general row.
        self.assertEqual(past.slider.mapTo(self.w, QPoint()).y(),
                         rows['子音・息の保護'].slider.mapTo(self.w, QPoint()).y())
        self.assertLess(future.slider.mapTo(self.w, QPoint()).y(), past.slider.mapTo(self.w, QPoint()).y())

    def test_help_is_translated_and_wrapped_for_both_context_values(self):
        for index, language in enumerate(SUPPORTED_LANGUAGES):
            self.w.on_language_changed(index, persist=False)
            rows = {row.title: row for row in self.w._model_slider_rows()}
            past, future = rows['追加推論時間'], rows[LOOKAHEAD_KEY]
            self.assertEqual(past.value_box.toolTip(), tr('指定した秒数分の過去の音声を変換時に参照します。'))
            self.assertEqual(future.value_box.toolTip(), tr('指定した秒数分の未来の音声を変換時に参照します。'))
            # The help describes the actual setting instead of comparing third-party labels.
            self.assertEqual(past.toolTip(), tr(main_window.PARAMETER_TOOLTIPS['追加推論時間']))
            self.assertTrue(past.toolTip())
            if language == 'ko_KR':
                self.assertIn('이전 음성', past.toolTip())
                self.assertNotIn('타 RVC', past.toolTip())
            self.assertIn('<br>', wrapped_tooltip(past.toolTip(), self.app.font()))
            dialog = self.dialog()
            for control in (dialog.auto_device_rate_check, dialog.exclusive_check,
                            dialog.language_combo, dialog.passthrough_confirm_check):
                self.assertTrue(control.toolTip())


if __name__ == '__main__':
    unittest.main()
