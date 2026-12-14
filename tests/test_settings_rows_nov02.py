import os
from pathlib import Path
import unittest
from PySide6.QtCore import QPoint, QPointF, Qt, QEvent
from PySide6.QtGui import QColor, QMouseEvent
from PySide6.QtTest import QTest
import test_model_settings as fixtures
from program_settings import ProgramSettingsDialog
from settings_widgets import BackupTable, BackupRowDelegate
from theme_manager import set_dark, current
from ui_i18n import set_language


class SettingsRowsTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass(); self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_dark, False)
        self.addCleanup(set_language, 'ja_JP')
        self.window, self.app = self.fixture.window, self.fixture.app
        self.window.presets[0]['hotkey'] = 'Ctrl+Alt+F20'
        self.window.presets[1]['hotkey'] = 'Ctrl+Alt+F21'
        self.preview = Path(os.environ['TEMP']).parent/'settings-row-previews'
        self.preview.mkdir(exist_ok=True)

    def test_model_shortcuts_select_and_hover_full_row_like_backups(self):
        for dark in (False, True):
            set_dark(dark)
            dialog = ProgramSettingsDialog(self.window)
            self.addCleanup(dialog.deleteLater)
            dialog.tabs.setCurrentIndex(3); dialog.show(); self.app.processEvents()
            table = dialog.model_shortcut_table
            self.assertIsInstance(table, BackupTable)
            self.assertIsInstance(table.itemDelegate(), BackupRowDelegate)
            self.assertEqual(table.columnCount(), 2)
            self.assertEqual(dialog.history_table.columnCount(), 3)
            # Column 1 holds the shortcut editor widget, so it has no table item and
            # a click there goes to the editor. A row is selected from its name cell.
            cell = lambda row, col: table.visualRect(table.model().index(row, col))
            QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=cell(0, 0).center())
            self.app.processEvents()
            self.assertEqual({(i.row(),i.column()) for i in table.selectedIndexes()}, {(0,0),(0,1)})
            image = table.viewport().grab().toImage()
            expected = QColor('#354B6B' if dark else '#DEE7F4')
            for col in (0,1):
                rect = cell(0, col)
                self.assertEqual(image.pixelColor(rect.left()+2,rect.center().y()), expected)
                self.assertEqual(image.pixelColor(rect.right()-2,rect.center().y()), expected)
            rect = cell(1, 0)
            move = QMouseEvent(QEvent.MouseMove, QPointF(rect.center()), Qt.NoButton, Qt.NoButton, Qt.NoModifier)
            self.app.sendEvent(table.viewport(), move); self.app.processEvents()
            self.assertEqual(table.hover_row,1)
            image=table.viewport().grab().toImage()
            for col in (0,1):
                rect=cell(1, col)
                self.assertEqual(image.pixelColor(rect.left()+2,rect.center().y()),QColor(current()['FIELD']))
            dialog.grab().save(str(self.preview/f'shortcuts-{dark}.png'))
            dialog.hide()

    def test_wasapi_keeps_hover_help_without_permanent_hint(self):
        dialog = ProgramSettingsDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        dialog.tabs.setCurrentIndex(1)  # audio tab
        dialog.show()
        for dark in (False,True):
            set_dark(dark)
            for index in range(dialog.language_combo.count()):
                dialog.language_combo.setCurrentIndex(index); self.app.processEvents()
                label, check=dialog.wasapi_label,dialog.exclusive_check
                position=lambda w:w.mapTo(dialog,QPoint())
                self.assertFalse(hasattr(dialog,'wasapi_hint'))
                self.assertTrue(check.toolTip())
                self.assertEqual(check.toolTip(),label.toolTip())
                above=dialog.passthrough_confirm_check
                self.assertEqual(position(check).x(),position(above).x())
                dialog.grab().save(str(self.preview/f'general-{index}-{dark}.png'))
