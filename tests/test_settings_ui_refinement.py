"""Settings meaning, migration, disabled controls and compact file dialogs."""
from pathlib import Path
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QDialogButtonBox, QFileDialog, QLineEdit, QListView, QToolButton
import test_model_settings as fixtures
main_window = fixtures.main_window
from file_conversion import FILTER_SIZES, OUTPUT_SAMPLE_RATES, protect_to_strength, strength_to_protect
from file_dialog_style import prepare_file_dialog
from ui_i18n import set_language, retranslate_tree, tr
from widgets import ModelPresetDialog
import theme_manager


class MappingTests(unittest.TestCase):
    def test_every_legacy_protect_value_preserves_effect(self):
        for step in range(51):
            raw = step / 100
            self.assertAlmostEqual(strength_to_protect(protect_to_strength(raw)), raw)
        self.assertEqual(protect_to_strength(.33), 34)
        self.assertEqual(strength_to_protect(0), .5)
        self.assertEqual(strength_to_protect(100), 0)

    def test_new_strength_roundtrips_and_increases_monotonically(self):
        values = [strength_to_protect(value) for value in range(101)]
        self.assertEqual(values, sorted(values, reverse=True))
        for value in range(101):
            self.assertEqual(protect_to_strength(strength_to_protect(value)), value)


class UiRefinementTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass(); self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.window = self.fixture.window

    def enter(self):
        self.window.enter_file_mode()
        return self.window

    def test_old_filter_values_migrate_by_actual_effect(self):
        w = self.enter()
        for old in range(8):
            w.ui_state['file_converter'] = dict(filter_radius=old, protect=.33)
            w._restore_file_state()
            self.assertEqual(w._file_row('音高の平滑化').value_box.value(), int(old >= 3))
            self.assertEqual(w._file_row('子音・息の保護').value_box.value(), 34)

    def test_new_filter_steps_and_protection_persist(self):
        # Filter step and protection are saved per model in file_settings (設定を保存), not in ui_state.
        import json
        w = self.enter()
        smoothing, protection = w._file_row('音高の平滑化'), w._file_row('子音・息の保護')
        for step in range(len(FILTER_SIZES)):
            smoothing.slider.setValue(step)
            protection.slider.setValue(37)
            parameters = w._file_settings_snapshot()['values']['parameters']
            self.assertEqual((parameters['音高の平滑化'], parameters['子音・息の保護']), (step, 37))
            w.on_save_preset_clicked()
            saved = next(p for p in json.loads(main_window.PRESETS_PATH.read_text(encoding='utf-8'))
                         if p.get('id') == w.selected_preset_id)
            self.assertEqual(saved['file_settings']['values']['parameters']['音高の平滑化'], step)
            self.assertEqual(saved['file_settings']['values']['parameters']['子音・息の保護'], 37)
            smoothing.slider.setValue((step + 1) % len(FILTER_SIZES))
            protection.slider.setValue(10)
            w._sync_file_settings_from_model()
            self.assertEqual(smoothing.value_box.value(), step)
            self.assertEqual(protection.value_box.value(), 37)

    def test_filter_labels_and_applicability_follow_algorithm_and_language(self):
        w = self.enter()
        row = w._file_row('音高の平滑化')
        self.assertFalse(row.isEnabled())
        w.file_algorithm_radios['harvest'].setChecked(True)
        self.assertTrue(row.isEnabled())
        for locale, labels in [('ko_KR', ('꺼짐','약','중','강')), ('en_US', ('Off','Low','Medium','High'))]:
            set_language(locale); retranslate_tree(w)
            for level, text in enumerate(labels):
                row.slider.setValue(level)
                self.assertEqual(row.value_box.text(), text)
        w.file_algorithm_radios['rmvpe'].setChecked(True)
        self.assertFalse(row.isEnabled())
        self.assertEqual(row.value_box.value(), 3)

    def test_protect_without_index_keeps_value_but_blocks_input(self):
        w = self.enter()
        row = w._file_row('子音・息の保護')
        row.slider.setValue(63)
        w._file_row('Index使用率').slider.setValue(0)
        self.assertFalse(row.isEnabled())
        self.assertTrue(row.value_box.isReadOnly())
        self.assertEqual(row.value_box.value(), 63)
        w._file_row('Index使用率').slider.setValue(30)
        self.assertTrue(row.isEnabled())
        self.assertFalse(row.value_box.isReadOnly())
        self.assertEqual(row.value_box.value(), 63)

    def test_process_count_is_harvest_only_and_preserved(self):
        w = self.window
        row = next(row for row in w._model_slider_rows() if row.title == 'プロセス数')
        value = row.value_box.value()
        for algorithm in ('rmvpe','pm','harvest','crepe','fcpe','harvest'):
            w.algorithm_radios[algorithm].setChecked(True)
            self.assertEqual(row.isEnabled(), algorithm == 'harvest')
            self.assertEqual(row.value_box.value(), value)
            self.assertEqual(row.value_box.isReadOnly(), algorithm != 'harvest')
            if algorithm != 'harvest':
                QTest.mouseClick(row.slider, Qt.LeftButton, pos=QPoint(row.slider.width()-1, 10))
                QTest.keyClick(row.value_box, Qt.Key_Up)
                self.assertEqual(row.value_box.value(), value)

    def test_disabled_knob_is_gray_in_both_themes(self):
        row = next(row for row in self.window._model_slider_rows() if row.title == 'プロセス数')
        for dark in (False,True):
            theme_manager.set_dark(dark)
            row.setEnabled(False)
            image = row.slider.grab().toImage()
            track=row.slider._track_rect()
            x=round(track.left()+track.width()*row.slider._value_ratio())
            # Dark theme uses its own dim knob (widgets.slider_colors).
            self.assertEqual(image.pixelColor(x,row.slider.height()//2),QColor('#465163' if dark else '#858B95'))

    def test_all_rates_are_in_existing_dropdown(self):
        w=self.enter()
        self.assertEqual(w.file_rate_combo.count(),len(OUTPUT_SAMPLE_RATES))
        for index,rate in enumerate(OUTPUT_SAMPLE_RATES):
            w.file_rate_combo.setCurrentIndex(index)
            self.assertEqual(w._file_sample_rate(),rate)
        self.assertIn(96000,OUTPUT_SAMPLE_RATES)
        self.assertIn(16000,OUTPUT_SAMPLE_RATES)

    def test_new_labels_fit_in_all_languages(self):
        w=self.enter()
        w.show()
        for index in range(5):
            w.language_combo.setCurrentIndex(index)
            self.fixture.app.processEvents()
            for title in ('子音・息の保護','音高の平滑化'):
                label=w._file_row(title).title_label
                if label.wordWrap():
                    self.assertLessEqual(label.heightForWidth(label.width()),label.height(),label.text())
                else:
                    self.assertLessEqual(label.fontMetrics().horizontalAdvance(label.text()),label.width(),label.text())

    def test_remove_image_confirmation_cancel_and_replace(self):
        path = Path(fixtures.main_window.__file__).with_name('app_icon.ico')
        dialog=ModelPresetDialog('edit',dict(name='model',icon_path=str(path)),self.window)
        self.addCleanup(dialog.deleteLater)
        picker=dialog.edits['icon_path']
        self.assertFalse(hasattr(picker,'clear_button'))
        with patch('widgets.AppMessageDialog') as confirm:
            confirm.return_value.exec.return_value=False
            picker.choose_button.click()
            self.assertEqual(picker.value(),str(path))
            confirm.return_value.exec.return_value=True
            picker.choose_button.click()
            self.assertEqual(picker.value(),'')
        self.assertTrue(path.is_file())
        self.assertEqual(picker.choose_button.text(),tr('選択'))
        with patch('widgets.QFileDialog') as choose:
            choose.return_value.selectedFiles.return_value = [str(path)]
            QTest.mouseClick(picker.display,Qt.LeftButton)
            choose.return_value.exec.assert_called_once()
            choose.return_value.deleteLater.assert_called_once()
        self.assertEqual(picker.choose_button.text(),tr('解除'))
        self.assertIn(tr('画像の指定だけを解除します。元の画像ファイルは削除しません。'), picker.choose_button.toolTip())
        with patch('widgets.QFileDialog') as choose:
            choose.return_value.selectedFiles.return_value = [str(path)]
            QTest.mouseClick(dialog.preview_avatar,Qt.LeftButton)
            choose.return_value.exec.assert_called_once()
            choose.return_value.deleteLater.assert_called_once()

    def test_dialog_compact_sidebar_translated_buttons_and_alignment(self):
        d=QFileDialog(self.window)
        d.setOption(QFileDialog.DontUseNativeDialog)
        d.setDirectory(str(self.fixture.root))
        self.addCleanup(d.deleteLater)
        self.addCleanup(d.close)
        prepare_file_dialog(d); d.resize(900,570);d.show()
        sidebar=d.findChild(QListView,'sidebar')
        view_buttons = (
            (QFileDialog.List, d.findChild(QToolButton, 'listModeButton')),
            (QFileDialog.Detail, d.findChild(QToolButton, 'detailModeButton')),
        )
        for locale in ('ko_KR','en_US','ja_JP','zh_CN','zh_TW'):
            set_language(locale);d.retranslate()
            for dark in (False,True):
                theme_manager.set_dark(dark)
                self.fixture.app.processEvents()
                box=d.findChild(QDialogButtonBox,'buttonBox')
                accept=box.button(QDialogButtonBox.Open)
                cancel=box.button(QDialogButtonBox.Cancel)
                self.assertEqual((accept.text(),cancel.text()),(tr('開く'),tr('キャンセル')))
                for field,button in ((d.findChild(QLineEdit,'fileNameEdit'),accept),(d.findChild(QComboBox,'fileTypeCombo'),cancel)):
                    self.assertEqual(field.mapTo(d,QPoint(0,0)).y(),button.mapTo(d,QPoint(0,0)).y())
                    self.assertEqual((field.height(),button.height()),(34,34))
                    self.assertFalse(button.font().bold())
                self.assertEqual(sidebar.visualRect(sidebar.model().index(0,0)).height(),28)
                for mode, button in view_buttons:
                    with self.subTest(locale=locale, dark=dark, mode=mode):
                        self.assertEqual(button.isChecked(), d.viewMode() == mode)
                        self.assertFalse(button.isDown())
                        self.assertIn('QToolButton:checked', button.styleSheet())
        d.setAcceptMode(QFileDialog.AcceptSave);d.retranslate()
        self.assertEqual(d.labelText(QFileDialog.Accept),tr('保存'))
