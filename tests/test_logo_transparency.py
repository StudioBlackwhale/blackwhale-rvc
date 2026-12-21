import os
from pathlib import Path
import unittest
from unittest.mock import patch
from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QTableWidgetItem
import test_model_settings as fixtures
from program_settings import ProgramSettingsDialog
from theme_manager import set_dark
from ui_i18n import set_language


class LogoTransparencyTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_dark, False)
        self.addCleanup(set_language, 'ja_JP')
        self.w, self.app = self.fixture.window, self.fixture.app
        self.w.on_language_changed(1, persist=False)
        self.w.show()
        self.w.resize(1020, 840)
        self.app.processEvents()
        self.folder = Path(os.environ['RVC_TEST_PREVIEW_DIR'])
        self.folder.mkdir(parents=True, exist_ok=True)

    def assert_no_watermark(self, surface, region):
        normal = surface.grab().toImage()
        with patch('brand_background.paint_curve', new=lambda *args: None):
            plain = surface.grab().toImage()
        scale = normal.devicePixelRatio()
        changed = sum(normal.pixelColor(round(x * scale), round(y * scale)) != plain.pixelColor(round(x * scale), round(y * scale))
                      for x in range(region.left()+3, region.right()-3, 5)
                      for y in range(region.top()+3, region.bottom()-3, 5))
        self.assertEqual(changed, 0)

    def test_main_model_list_and_mini_have_no_background_logo(self):
        for dark in (False, True):
            set_dark(dark)
            self.app.processEvents()
            viewport = self.w.preset_scroll.viewport()
            self.assertFalse(viewport.autoFillBackground())
            self.assertFalse(self.w.preset_container.autoFillBackground())
            normal = self.w.centralWidget().grab().toImage()
            with patch('brand_background.paint_curve', new=lambda *args: None):
                self.assertEqual(normal, self.w.centralWidget().grab().toImage())
            self.w.grab().save(str(self.folder / f'main-{dark}.png'))
            self.w.enter_mini_mode()
            mini = self.w._mini_window
            self.addCleanup(mini.hide)
            self.app.processEvents()
            calls = []
            with patch('brand_background.paint_curve', new=lambda *args: calls.append(True)):
                mini.grab()
            self.assertEqual(calls, [])
            mini.grab().save(str(self.folder / f'mini-{dark}.png'))
            self.w.leave_mini_mode()

    def test_backup_distinguishes_selected_hovered_and_plain_rows(self):
        dialog = ProgramSettingsDialog(self.w)
        self.addCleanup(dialog.hide)
        dialog.tabs.setCurrentIndex(4)
        dialog.show()
        table = dialog.history_table
        table.setRowCount(7)
        for row in range(7):
            for column, text in enumerate((f'Backup {row+1}', '2026-11-06 12:00', '2')):
                table.setItem(row, column, QTableWidgetItem(text))
        table.selectRow(3)
        table.hover_row = 4
        surface = dialog.tabs.widget(4)
        for dark in (False, True):
            set_dark(dark)
            self.app.processEvents()
            surface.grab().save(str(self.folder / f'backup-{dark}.png'))
            table.hover_row = 4
            image = table.viewport().grab().toImage()
            scale = image.devicePixelRatio()
            fills = set()
            for row in (2, 3, 4):
                cell = table.visualItemRect(table.item(row, 0))
                fills.add(image.pixelColor(round((cell.right() - 14) * scale),
                                           round(cell.center().y() * scale)).name())
                rect = table.visualItemRect(table.item(row, 0))
                rect.setWidth(table.viewport().width())
                rect.moveTopLeft(table.viewport().mapTo(surface, rect.topLeft()))
                with self.subTest(dark=dark, row=row):
                    self.assert_no_watermark(surface, rect)
            self.assertEqual(len(fills), 3, (dark, fills))
            self.assertEqual(table.currentRow(), 3)
            surface.grab().save(str(self.folder / f'backup-{dark}.png'))
