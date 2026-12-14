import html
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt, QTimer, QSignalBlocker
from PySide6.QtGui import QTextDocument, QFontMetrics
from PySide6.QtWidgets import QDialog, QPushButton
from PySide6.QtTest import QTest
import test_model_settings as fixtures
from program_settings import ProgramSettingsDialog
from ui_i18n import set_language, wrapped_tooltip
from theme_manager import set_dark
from widgets import LinkedSliderRow, AppMessageDialog
import file_mode


class PolishTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.addCleanup(set_dark, False)
        self.w, self.app = self.fixture.window, self.fixture.app
        self.w.show()
        self.w.resize(1020, 820)
        self.app.processEvents()

    def center(self, widget):
        return widget.mapTo(self.w, widget.rect().center()).y()

    def test_realtime_row_alignment_spacing_and_screenshots(self):
        w = self.w
        folder = Path(os.environ['TEMP']).parent / 'previews'
        folder.mkdir(exist_ok=True)
        rows = {r.title: r for r in w._model_slider_rows()}
        for index in (0, 1, 2):
            w.language_combo.setCurrentIndex(index)
            for dark in (False, True):
                set_dark(dark)
                self.app.processEvents()
                # Five rows on each side: vocoder sits under フェード, 追加推論時間 is last,
                # and 子音・息の保護 is the last general row.
                right_rows = (rows['サンプリング長さ'], rows['プロセス数'], rows['フェード長'],
                              w.performance_checks, rows['追加推論時間'])
                for left, right in zip(('ピッチ', '音色', 'Index使用率', '音量バランス', '子音・息の保護'), right_rows):
                    self.assertAlmostEqual(self.center(rows[left]), self.center(right), delta=1)
                self.assertAlmostEqual(self.center(w.vocoder_check), self.center(w.performance_checks), delta=1)
                # Integrated fade (the default) derives the lookahead, so only its row is hidden.
                self.assertFalse(rows['追加推論時間'].isHidden())
                self.assertTrue(rows['後方文脈'].isHidden())
                self.assertEqual(self.center(rows['プロセス数']) - self.center(rows['サンプリング長さ']), 40)
                self.assertLess(w.audio_card_frame.geometry().bottom(), w.performance_card_frame.y())
                self.assertTrue(w.audio_card_frame.rect().contains(w.audio_noise_controls.geometry()))
                w.grab().save(str(folder / f'realtime-{index}-{dark}.png'))

    def test_sliders_without_mute_have_symmetric_spacing_and_fill_width(self):
        w = self.w
        for index in (0, 1, 2):
            w.language_combo.setCurrentIndex(index)
            self.app.processEvents()
            rows = [r for r in w.performance_card_frame.findChildren(LinkedSliderRow) if not r.isHidden()]
            rows.append(w.noise_gate_row)
            # Sliders start at the device fields' left edge (the label gap absorbs the rest)
            # and end at the shared value column, so the slider gap equals the value gap only
            # by chance; what must hold is one slider length and one right edge.
            for row in rows:
                self.assertAlmostEqual(row.value_box.geometry().right() + 1, w._audio_row_width, delta=1)
                label = row.title_label
                if label.wordWrap():
                    self.assertLessEqual(label.heightForWidth(label.width()), label.height(), label.text())
                else:
                    self.assertGreaterEqual(label.width(), label.fontMetrics().horizontalAdvance(label.text()), label.text())
            self.assertEqual(len({r.slider.width() for r in rows}), 1)

    def test_driver_popup_width_is_control_width(self):
        combo = self.w.audio_host_combo
        with QSignalBlocker(combo):
            combo.clear()
            combo.addItems(['MME', 'Windows DirectSound', 'WASAPI'])
        self.w.update_responsive_layout(self.w.width(), self.w.height())
        self.app.processEvents()
        combo.showPopup()
        self.app.processEvents()
        self.assertEqual(combo.view().window().width(), combo.width())
        combo.hidePopup()

    def test_general_options_line_up_and_no_sample_caption(self):
        w = self.w
        dialog = ProgramSettingsDialog(w)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        for index in (0, 1, 2):
            dialog.language_combo.setCurrentIndex(index)
            dialog._retranslate_settings()
            self.app.processEvents()
            items = (dialog.dark_radio, dialog.close_tray_radio, dialog.startup_file_radio)
            xs = [item.mapTo(dialog, QPoint()).x() for item in items]
            self.assertEqual(len(set(xs)), 1)
        self.assertFalse(hasattr(dialog, 'sample_models_hint'))
        self.assertFalse(hasattr(dialog, 'sample_models_check'))
        dialog.hide()

    def test_tooltips_wrap_current_language_and_preserve_plain_sources(self):
        w = self.w
        w.language_combo.setCurrentIndex(1)
        self.app.processEvents()
        self.assertIn('-60에서 끕니다', w.noise_gate_row.toolTip())
        for widget in (w.noise_gate_row, w.audio_host_combo, w.audio_input_combo, w.audio_output_combo,
                       w.input_volume_row, w.algorithm_combo, w.output_noise_check, w.vocoder_check):
            self.assertTrue(widget.toolTip())
        source = w.audio_host_combo.toolTip()
        wrapped = wrapped_tooltip(source, w.font())
        self.assertIn('<br>', wrapped)
        document = QTextDocument()
        document.setDefaultFont(w.font())
        document.setHtml(wrapped)
        document.adjustSize()
        self.assertLessEqual(document.idealWidth(), 340)
        self.assertEqual(w.audio_host_combo.toolTip(), source)
        self.assertIn('&lt;', wrapped_tooltip('<tag>&', w.font()))

    def test_mode_switch_cancel_close_and_accept(self):
        w = self.w
        controller = w.backend_controller
        controller.is_running = True
        controller.reset_mock()
        with patch.object(file_mode, 'AppMessageDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.Rejected
            self.assertFalse(w.enter_file_mode())
            controller.stop.assert_not_called()
            self.assertFalse(w._file_mode_active())
            self.assertTrue(dialog.call_args.kwargs['confirm'])
            dialog.return_value.exec.return_value = QDialog.Accepted
            self.assertTrue(w.enter_file_mode())
            controller.stop.assert_called_once()
        for action in ('cancel', 'close'):
            dialog = AppMessageDialog('test', 'message', w, confirm=True)
            if action == 'close':
                QTimer.singleShot(0, dialog.close)
            else:
                cancel = next(b for b in dialog.findChildren(QPushButton) if b.text() == 'キャンセル')
                QTimer.singleShot(0, cancel.click)
            self.assertEqual(dialog.exec(), QDialog.Rejected)
            dialog.deleteLater()

    def test_file_combos_algorithm_and_compact_height(self):
        w = self.w
        old_height = w.height()
        w.enter_file_mode()
        self.app.processEvents()
        self.assertEqual(w.height(), old_height)
        combos = (w.file_video_combo, w.file_format_combo, w.file_rate_combo)
        self.assertEqual({c.width() for c in combos}, {220})
        for combo in combos:
            self.assertTrue(combo.property('matchPopupWidth'))
        self.assertTrue(w.file_algorithm_combo.isVisible())
        row = w._file_row('ピッチ')
        right = row.value_box.mapTo(w.file_general_frame, row.value_box.rect().topRight()).x()
        self.assertAlmostEqual(w.file_algorithm_combo.geometry().right(), right, delta=1)
        self.assertTrue(all(not r.isVisible() for r in w.file_algorithm_radios.values()))
        w.file_algorithm_combo.setCurrentText('harvest')
        self.assertEqual(w._file_algorithm(), 'harvest')
        self.assertTrue(w._file_row('音高の平滑化').isEnabled())
        w.file_algorithm_combo.setCurrentText('rmvpe')
        self.assertFalse(w._file_row('音高の平滑化').isEnabled())
        folder = Path(os.environ['TEMP']).parent / 'previews'
        folder.mkdir(exist_ok=True)
        for index in (0, 1, 2):
            w.language_combo.setCurrentIndex(index)
            self.app.processEvents()
            for row in w._file_rows():
                self.assertTrue(w.file_general_frame.rect().contains(row.geometry()))
            w.grab().save(str(folder / f'file-{index}.png'))
        w.leave_file_mode()
        self.assertEqual(w.height(), old_height)
