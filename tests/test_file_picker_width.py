"""Actual media filters must not determine the file dialog's width."""
import os
from pathlib import Path
import unittest

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QFileDialog, QComboBox, QLineEdit, QTreeView
from file_conversion import INPUT_SUFFIXES
from file_dialog_style import prepare_file_dialog, NavigationIcon
from PySide6.QtGui import QIcon
from dialog_policy import install_dialog_policy
from theme_manager import set_dark
from ui_i18n import set_language, tr
import test_model_settings as fixtures


class FilePickerWidthTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_dark, False)
        self.w, self.app = self.fixture.window, self.fixture.app
        self.filter = 'Media files (' + ' '.join('*' + suffix for suffix in INPUT_SUFFIXES) + ')'
        self.previews = Path(os.environ['RVC_TEST_PREVIEW_DIR'])
        self.previews.mkdir(parents=True, exist_ok=True)

    def test_only_type_column_localizes_windows_folder_fallback(self):
        d = QFileDialog(self.w)
        d.setOption(QFileDialog.DontUseNativeDialog)
        self.addCleanup(d.close)
        prepare_file_dialog(d)
        tree = d.findChild(QTreeView, 'treeView')
        types = tree.itemDelegateForColumn(2)
        self.assertIsNotNone(types)
        self.assertIsNot(tree.itemDelegateForColumn(0), types)
        self.assertEqual(types.displayText('File Folder', tree.locale()), tr('フォルダー：').rstrip('：:').rstrip())
        self.assertEqual(types.displayText('audio/vnd.wave', tree.locale()), 'audio/vnd.wave')

    def test_full_filter_long_path_and_reopen_stay_bounded(self):
        d = QFileDialog(self.w)
        d.setOption(QFileDialog.DontUseNativeDialog)
        d.setDirectory(str(self.fixture.root))
        d.setNameFilters([self.filter, 'All files (*)'])
        d.resize(9500, 480)
        prepare_file_dialog(d)
        self.addCleanup(d.close)
        for dark in (False, True):
            set_dark(dark)
            d.show()
            self.app.processEvents()
            self.assertLessEqual(d.width(), 820)
            self.assertLessEqual(d.minimumSizeHint().width(), 820)
            self.assertIn(self.filter, d.nameFilters())
            before = d.width()
            d.findChild(QLineEdit, 'fileNameEdit').setText('long-filename-' * 80)
            path = d.findChild(QComboBox, 'lookInCombo')
            path.addItem('D:/' + 'long-folder/' * 80)
            path.setCurrentIndex(path.count() - 1)
            self.app.processEvents()
            self.assertEqual(d.width(), before)
            combo = d.findChild(QComboBox, 'fileTypeCombo')
            combo.showPopup()
            self.app.processEvents()
            self.assertLessEqual(combo.view().window().width(), combo.width() + 2)
            combo.view().grab().save(str(self.previews / f'filter-{dark}.png'))
            combo.setCurrentIndex(1)
            self.assertEqual(d.selectedNameFilter(), 'All files (*)')
            combo.setCurrentIndex(0)
            self.assertEqual(d.selectedNameFilter(), self.filter)
            combo.hidePopup()
            d.grab().save(str(self.previews / f'picker-{dark}.png'))
            d.hide()
            d.resize(9500, d.height())
            prepare_file_dialog(d)

    def test_static_file_add_path_applies_policy_before_display(self):
        install_dialog_policy()
        widths = []
        def inspect_and_close():
            d = QApplication.activeModalWidget()
            if isinstance(d, QFileDialog):
                widths.append(d.width())
                d.reject()
        QTimer.singleShot(50, inspect_and_close)
        paths, _ = QFileDialog.getOpenFileNames(self.w, 'Media', str(self.fixture.root),
                                              self.filter + ';;All files (*)')
        self.assertFalse(paths)
        self.assertEqual(len(widths), 1)
        self.assertLessEqual(widths[0], 820)

    def test_document_add_icon_is_not_the_folder_icon(self):
        file_icon = QIcon(NavigationIcon('file-add')).pixmap(48, 48).toImage()
        folder_icon = QIcon(NavigationIcon('folder')).pixmap(48, 48).toImage()
        self.assertNotEqual(file_icon, folder_icon)
        pixels = [(x, y) for x in range(48) for y in range(48) if file_icon.pixelColor(x, y).alpha() > 128]
        self.assertTrue(pixels)
        xs, ys = zip(*pixels)
        self.assertGreater(max(ys) - min(ys), max(xs) - min(xs))
