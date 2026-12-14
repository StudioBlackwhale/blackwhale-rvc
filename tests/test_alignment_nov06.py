import os
from pathlib import Path
import unittest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QLabel
from theme_manager import set_dark
from ui_i18n import set_language, retranslate_tree, tr
import test_model_settings as fixtures


def center(widget, window):
    return widget.mapTo(window, widget.rect().center()).y()


def baseline(widget, window):
    rect, metrics = widget.contentsRect(), widget.fontMetrics()
    return widget.mapTo(window, QPoint()).y() + rect.y() + (rect.height() - metrics.height()) // 2 + metrics.ascent()


class AlignmentTests(unittest.TestCase):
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

    def title(self, frame, source):
        return next(x for x in frame.findChildren(QLabel) if x.text() == tr(source))

    def test_requested_alignment_both_modes_languages_themes(self):
        w = self.w
        folder = Path(os.environ['RVC_TEST_PREVIEW_DIR'])
        folder.mkdir(parents=True, exist_ok=True)
        for language in ('ko_KR', 'en_US', 'ja_JP'):
            for width in (1020, 1180):
                w.resize(width, 820)
                set_language(language)
                retranslate_tree(w)
                self.app.processEvents()
                general = self.title(w.general_card_frame, '一般設定')
                performance = self.title(w.performance_card_frame, '性能設定')
                self.assertLessEqual(abs(center(general, w) - center(performance, w)), 1)
                # The noise row no longer lines up with the model buttons: the input gain row moved into
                # a popup and the audio card kept its compact height (decided 2026-11-06).
                w.enter_file_mode()
                self.app.processEvents()
                heading = self.title(w.file_card_frame, 'ファイル')
                smooth = w._file_row('子音・息の保護')  # the last file row, level with the output folder
                self.assertLessEqual(abs(baseline(heading, w) - baseline(w.file_count_label, w)), 1)
                self.assertLessEqual(abs(center(smooth, w) - center(w.file_export_field, w)), 1)
                old_position = w.file_export_field.mapTo(w, QPoint())
                w.file_inspection_label.setText('Test warning')
                w.file_inspection_label.show()
                self.app.processEvents()
                self.assertEqual(old_position, w.file_export_field.mapTo(w, QPoint()))
                self.assertLess(w.file_inspection_label.mapTo(w, w.file_inspection_label.rect().bottomLeft()).y(),
                                w.file_export_field.mapTo(w, QPoint()).y())
                for dark in (False, True):
                    set_dark(dark)
                    self.app.processEvents()
                    w.grab().save(str(folder / f'file-{language}-{width}-{dark}.png'))
                w.file_inspection_label.hide()
                w.leave_file_mode()
                self.app.processEvents()
                w.grab().save(str(folder / f'realtime-{language}-{width}.png'))
        w.shutdown_file_conversion()
