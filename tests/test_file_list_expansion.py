import os
from pathlib import Path
import unittest
from unittest.mock import patch
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QListWidgetItem
import test_file_flow_revision as flow_fixtures
from theme_manager import set_dark, current


class ExpandedFileListTests(unittest.TestCase):
    def setUp(self):
        self.fixture = flow_fixtures.FlowTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.w = self.fixture.enter()
        self.app = self.fixture.app
        self.addCleanup(self.w.shutdown_file_conversion)

    def test_file_actions_match_model_actions_and_destination_stays_aligned(self):
        w = self.w
        for width in (1020, 1180):
            w.resize(width, 820)
            self.app.processEvents()
            self.assertLess(w.file_list.height(), 300)
            top = lambda item: item.mapTo(w, QPoint()).y()
            self.assertEqual(top(w.file_add_button), top(w.import_model_button))
            self.assertEqual(top(w.file_add_button) - top(w.file_list) - w.file_list.height(), 16)
            self.assertEqual(top(w.file_video_combo) - top(w.file_add_button) - w.file_add_button.height(), 16)
            self.assertLessEqual(abs(top(w.file_export_field) - top(w._file_row('子音・息の保護'))), 1)
            position = w.file_export_field.mapTo(w, QPoint())
            w.file_inspection_label.setText('Test warning')
            w.file_inspection_label.show()
            self.app.processEvents()
            self.assertEqual(w.file_export_field.mapTo(w, QPoint()), position)
            w.file_inspection_label.hide()

    def test_noise_controls_order_and_independent_tooltips(self):
        w = self.w
        w.leave_file_mode()
        for language in (0, 1, 2):
            w.language_combo.setCurrentIndex(language)
            self.app.processEvents()
            top = lambda item: item.mapTo(w, QPoint()).y()
            ordered = (w.audio_input_combo, w.audio_output_combo, w.audio_monitor_combo,
                       w.noise_gate_row, w.audio_noise_controls)
            for first, second in zip(ordered, ordered[1:]):
                self.assertGreaterEqual(top(second), top(first) + first.height())
            for control in (w.noise_gate_row.title_label, w.dpdfnet_toggle, w.output_noise_check):
                self.assertIn(('別の機能', '별도의 기능', 'Independent of')[language], control.toolTip())

    def test_empty_icon_click_tooltip_and_filled_state(self):
        w = self.w
        folder = Path(os.environ['RVC_TEST_PREVIEW_DIR'])
        folder.mkdir(parents=True, exist_ok=True)
        for language in (0, 1, 2):
            w.language_combo.setCurrentIndex(language)
            for dark in (False, True):
                set_dark(dark)
                self.app.processEvents()
                self.assertEqual(w.file_add_button.mapTo(w, QPoint()).y(),
                                 w.import_model_button.mapTo(w, QPoint()).y())
                self.assertEqual(w.file_list.viewport().cursor().shape(), Qt.PointingHandCursor)
                self.assertTrue(w.file_list.toolTip())
                rect = QRect(w.file_list.viewport().rect().center() - QPoint(40, 40),
                             w.file_list.viewport().rect().center() + QPoint(40, 40))
                hinted = w.file_list.viewport().grab(rect).toImage()
                accent = QColor(current()['PRIMARY'])
                self.assertGreater(sum(hinted.pixelColor(x, y) == accent
                                       for x in range(hinted.width()) for y in range(hinted.height())), 30)
                w.grab().save(str(folder / f'empty-{language}-{dark}.png'))
                w.file_list.editable = False
                w.file_list.refresh_empty_state()
                self.app.processEvents()
                self.assertNotEqual(hinted, w.file_list.viewport().grab(rect).toImage())
                w.file_list.editable = True
                w.file_list.refresh_empty_state()
        with patch('file_mode.QFileDialog.getOpenFileNames', return_value=([], '')) as picker:
            QTest.mouseClick(w.file_list.viewport(), Qt.LeftButton, pos=w.file_list.viewport().rect().center())
            picker.assert_called_once()
        w.file_list.addItem(QListWidgetItem('clip.wav'))
        w.file_list.refresh_empty_state()
        self.app.processEvents()
        self.assertEqual(w.file_list.viewport().cursor().shape(), Qt.ArrowCursor)
        self.assertFalse(w.file_list.toolTip())
