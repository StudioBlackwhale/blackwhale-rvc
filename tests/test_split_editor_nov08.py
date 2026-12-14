"""Mode drafts and global output choices survive independent model edits."""
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt, QPoint
from PySide6.QtGui import QPixmap, QColor
from PySide6.QtWidgets import QLineEdit

import test_model_settings as fixtures
from model_management import SnapshotEditor, initial_snapshot, model_thumbnail
from program_settings import ProgramSettingsDialog
from realtime_timing import LOOKAHEAD_KEY
from file_conversion import OUTPUT_SAMPLE_RATES
from ui_i18n import set_language


FILE_SNAPSHOT_KEYS = {'parameters', 'algorithm', 'dpdfnet_enabled', 'output_noise_cancel'}


class SplitEditorTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.w, self.app = self.fixture.window, self.fixture.app

    def test_both_mode_drafts_survive_tab_switch_and_commit_together(self):
        dialog = ProgramSettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)

        def edit(editor):
            editor.rows['ピッチ'].value_box.setValue(7)
            editor.mode.setCurrentIndex(1)
            editor.rows['ピッチ'].value_box.setValue(-9)
            editor.algorithm.setCurrentText('harvest')
            editor.mode.setCurrentIndex(0)
            self.assertEqual(editor.rows['ピッチ'].value_box.value(), 7)
            return 1

        before = deepcopy(self.w._collect_runtime_state()['parameters'])
        with patch.object(SnapshotEditor, 'exec', edit):
            dialog.model_panel.edit_snapshot()
        self.assertNotIn('settings', self.w.presets[0])
        self.assertNotIn('file_settings', self.w.presets[0])
        self.w.backend_controller.reset_mock()
        dialog.accept()
        self.assertEqual(self.w.presets[0]['settings']['values']['parameters']['ピッチ'], 7)
        self.assertEqual(self.w.presets[0]['file_settings']['values']['parameters']['ピッチ'], -9)
        self.assertEqual(self.w._collect_runtime_state()['parameters'], before)
        self.w.backend_controller.update.assert_not_called()

    def test_cancel_discards_changes_in_both_tabs(self):
        dialog = ProgramSettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        before = deepcopy(dialog.model_panel.drafts)

        def edit(editor):
            editor.rows['ピッチ'].value_box.setValue(5)
            editor.mode.setCurrentIndex(1)
            editor.rows['ピッチ'].value_box.setValue(-6)
            editor.name_edit.setText('Discard')
            return 0

        with patch.object(SnapshotEditor, 'exec', edit):
            dialog.model_panel.edit_snapshot()
        self.assertEqual(dialog.model_panel.drafts, before)

    def test_opening_other_tab_without_edit_does_not_create_another_snapshot(self):
        editor = SnapshotEditor(self.w.presets[0], 'settings', self.w)
        self.addCleanup(editor.deleteLater)
        editor.mode.setCurrentIndex(1)
        self.assertEqual(set(editor.edited_snapshots()), {'settings'})

    def test_legacy_model_formats_cannot_override_global_choices_or_restart_state(self):
        for preset, values in zip(self.w.presets, (
                dict(output_format='wav', video_format='mp4', sample_rate=16000),
                dict(output_format='opus', video_format='webm', sample_rate=24000))):
            saved = initial_snapshot(preset, 'file_settings')
            saved['values'].update(values)
            preset['file_settings'] = saved
        self.w.enter_file_mode()
        self.addCleanup(self.w.shutdown_file_conversion)
        self.w.file_video_combo.setCurrentIndex(self.w.file_video_combo.findData('mkv'))
        self.w.file_format_combo.setCurrentIndex(self.w.file_format_combo.findData('flac'))
        self.w.file_rate_combo.setCurrentIndex(OUTPUT_SAMPLE_RATES.index(48000))
        expected = ('mkv', 'flac', 48000)
        for model in ('b', 'a', 'b'):
            self.w.select_preset(model)
            self.assertEqual((self.w.file_video_combo.currentData(), self.w.file_format_combo.currentData(),
                              self.w._file_sample_rate()), expected)
            self.w.on_restore_settings_clicked()
            self.assertEqual((self.w.file_video_combo.currentData(), self.w.file_format_combo.currentData(),
                              self.w._file_sample_rate()), expected)
        self.w.on_save_preset_clicked()
        self.assertEqual(set(self.w._selected_preset()['file_settings']['values']), FILE_SNAPSHOT_KEYS)
        self.w._save_ui_state()
        other = self.fixture.create_window()
        other.enter_file_mode()
        self.addCleanup(other.shutdown_file_conversion)
        self.assertEqual((other.file_video_combo.currentData(), other.file_format_combo.currentData(),
                          other._file_sample_rate()), expected)

    def test_editor_omits_output_fields_and_hides_image_filename(self):
        preset = dict(self.w.presets[0], icon_path=str(Path(fixtures.main_window.__file__).parent / 'app_icon.png'))
        editor = SnapshotEditor(preset, 'file_settings', self.w)
        self.addCleanup(editor.deleteLater)
        editor.show()
        self.app.processEvents()
        self.assertFalse(editor.icon_picker.isVisible())
        self.assertTrue(editor.edit_image_button.isVisible())
        self.assertTrue(editor.edit_image_button.icon().cacheKey())
        editor.flags['dpdfnet_enabled'].setChecked(True)
        values = editor.result_snapshot()['values']
        self.assertEqual(set(values), FILE_SNAPSHOT_KEYS)
        self.assertIs(values['dpdfnet_enabled'], True)
        self.assertIs(values['output_noise_cancel'], False)
        self.assertEqual([field.text() for field in editor.findChildren(QLineEdit)
                          if field.isVisibleTo(editor) and field is editor.icon_picker.display], [])
        editor.hide()

    def test_thumbnail_corners_are_transparent_for_an_opaque_image(self):
        path = self.fixture.root / 'opaque-thumbnail.png'
        source = QPixmap(40, 40)
        source.fill(QColor('red'))
        self.assertTrue(source.save(str(path)))
        image = model_thumbnail(str(path)).pixmap(32, 32).toImage()
        self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
        self.assertEqual(image.pixelColor(16, 16).alpha(), 255)

    def test_six_performance_rows_end_on_protection_baseline(self):
        self.w.integrated_fade_check.setChecked(True)
        self.w.show()
        self.w.resize(1180, 960)
        self.app.processEvents()
        rows = {row.title: row for row in self.w._model_slider_rows()}
        past, protect = rows['追加推論時間'], rows['子音・息の保護']
        self.assertEqual(past.slider.mapTo(self.w, QPoint()).y(), protect.slider.mapTo(self.w, QPoint()).y())
        self.assertEqual(rows['プロセス数'].slider.mapTo(self.w, QPoint()).y(),
                         rows['ピッチ'].slider.mapTo(self.w, QPoint()).y())
        self.assertFalse(hasattr(self.w, 'context_row'))


if __name__ == '__main__':
    unittest.main()
