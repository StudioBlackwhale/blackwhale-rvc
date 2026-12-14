"""Presentation-only regression checks, with isolated settings and no audio worker."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QColor, QDragEnterEvent, QDragLeaveEvent, QDropEvent, QEnterEvent, QPalette
from PySide6.QtWidgets import QComboBox, QFileDialog, QLineEdit, QStyledItemDelegate
import test_file_flow_revision as fixtures
from file_dialog_style import prepare_file_dialog
from theme_manager import current, set_dark
from ui_i18n import retranslate_tree, set_language


class DialogListPolishTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.FlowTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.w, self.app = self.fixture.w, self.fixture.app
        self.addCleanup(self.w.shutdown_file_conversion)
        self.previews = Path(os.environ['RVC_TEST_PREVIEW_DIR'])
        self.previews.mkdir(parents=True, exist_ok=True)

    def test_dialog_labels_fields_and_popup_contrast(self):
        d = QFileDialog(self.w)
        d.setOption(QFileDialog.DontUseNativeDialog)
        d.setDirectory(str(self.fixture.fixture.root))
        d.setNameFilters(['Audio (*.wav *.flac *.mp3)', 'Video (*.mp4 *.mkv)', 'All files (*)'])
        self.addCleanup(d.close)
        for role, text in ((QFileDialog.LookIn, 'Look in(&I):'),
                           (QFileDialog.FileName, 'File name(N):'),
                           (QFileDialog.FileType, 'Files of &type:')):
            d.setLabelText(role, text)
        prepare_file_dialog(d)
        for role in (QFileDialog.LookIn, QFileDialog.FileName, QFileDialog.FileType):
            self.assertNotRegex(d.labelText(role), r'[&()]')
        d.show()
        for dark in (False, True, False, True):
            set_dark(dark)
            self.app.processEvents()
            for cls, name in ((QComboBox, 'lookInCombo'), (QLineEdit, 'fileNameEdit'),
                              (QComboBox, 'fileTypeCombo')):
                field = d.findChild(cls, name)
                self.assertEqual(field.palette().color(QPalette.Text), QColor(current()['TEXT']))
                self.assertEqual(field.palette().color(QPalette.Base), QColor(current()['FIELD']))
            d.grab().save(str(self.previews / f'dialog-{dark}.png'))
            combo = d.findChild(QComboBox, 'fileTypeCombo')
            self.assertIsInstance(combo.itemDelegate(), QStyledItemDelegate)
            combo.showPopup()
            self.app.processEvents()
            view = combo.view()
            for role in (QPalette.Text, QPalette.HighlightedText):
                self.assertEqual(view.palette().color(role), QColor(current()['TEXT']))
            view.grab().save(str(self.previews / f'types-{dark}.png'))
            self.assertEqual(combo.count(), 3)
            combo.setCurrentIndex(1)
            self.assertEqual(d.selectedNameFilter(), 'Video (*.mp4 *.mkv)')
            combo.hidePopup()

    def test_list_hover_drop_feedback_and_reset(self):
        w = self.fixture.enter()
        lst = w.file_list
        path = Path(self.fixture.fixture.root) / 'voice.wav'
        path.touch()
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path))])
        for dark in (False, True):
            set_dark(dark)
            lst.leaveEvent(QEvent(QEvent.Leave))
            self.app.processEvents()
            normal = lst.viewport().grab().toImage().pixelColor(10, 10)
            point = QPointF(20, 20)
            lst.enterEvent(QEnterEvent(point, point, point))
            self.app.processEvents()
            hovered = lst.viewport().grab().toImage().pixelColor(10, 10)
            self.assertNotEqual(normal, hovered)
            self.assertEqual(hovered, QColor(current()['BUTTON_HOVER']))
            lst.leaveEvent(QEvent(QEvent.Leave))
            enter = QDragEnterEvent(QPoint(20, 20), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
            lst.dragEnterEvent(enter)
            self.assertTrue(enter.isAccepted())
            self.assertTrue(lst._drop_active)
            self.assertIn(f"border: 1px solid {current()['PRIMARY']}", lst.styleSheet())
            lst.grab().save(str(self.previews / f'drop-{dark}.png'))
            lst.dragLeaveEvent(QDragLeaveEvent())
            self.assertFalse(lst._drop_active)
            lst.dragEnterEvent(enter)
            drop = QDropEvent(point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
            with patch.object(w.file_preflight, 'request'):
                lst.dropEvent(drop)
            self.assertFalse(lst._drop_active)
            self.assertEqual([Path(p) for p in w._file_paths()], [path])
            w.on_clear_files_clicked()
            lst.editable = False
            lst.refresh_empty_state()
            lst.dragEnterEvent(enter)
            self.assertFalse(enter.isAccepted())
            self.assertFalse(lst._drop_active)
            lst.editable = True
            lst.refresh_empty_state()

    def test_audio_edges_and_left_aligned_half_columns(self):
        w = self.w
        right = lambda obj: obj.mapTo(w, obj.rect().topRight()).x()
        for language in ('ko_KR', 'ja_JP', 'en_US'):
            set_language(language)
            retranslate_tree(w)
            for width in (1020, 1180):
                w.resize(width, 820)
                self.app.processEvents()
                # Input gain row is hidden (popup); the noise gate slider matches the performance sliders.
                self.assertEqual(right(w.noise_gate_row.slider), right(w.performance_card_frame.findChildren(type(w.noise_gate_row))[0].slider))
                fade = next(r for r in w.performance_card_frame.findChildren(type(w.noise_gate_row)) if r.title == 'フェード長')
                # The vocoder row under フェード starts at that row's title column.
                self.assertEqual(w.vocoder_check.mapTo(w, QPoint()).x(), fade.title_label.mapTo(w, QPoint()).x())
                left = lambda obj: obj.mapTo(w, QPoint()).x()
                # The gate slider starts at the device fields' left edge.
                self.assertEqual(left(w.noise_gate_row.slider), left(w.audio_input_combo))
                self.assertTrue(w.sample_rate_source_widget.isHidden())
                if language == 'ko_KR':
                    for dark in (False, True):
                        set_dark(dark)
                        self.app.processEvents()
                        w.grab().save(str(self.previews / f'audio-{width}-{dark}.png'))
