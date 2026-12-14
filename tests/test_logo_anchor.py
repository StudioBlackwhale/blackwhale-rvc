import os
from pathlib import Path
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt, QRect, QRectF
from PySide6.QtGui import QImage, QPainter, QColor
from PySide6.QtWidgets import QStyleOptionViewItem, QStyle, QStyledItemDelegate
from brand_background import BrandSurface
from settings_widgets import BackupTable
from theme_manager import current, set_dark
from ui_i18n import set_language
import test_model_settings as fixtures


class LogoAnchorTests(unittest.TestCase):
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
        self.app.processEvents()

    def test_mode_switch_resize_and_scroll_do_not_restore_background_logo(self):
        folder = Path(os.environ['RVC_TEST_PREVIEW_DIR'])
        folder.mkdir(parents=True, exist_ok=True)
        for width, height in ((1020, 840), (1440, 960), (1180, 900)):
            self.w.resize(width, height)
            self.app.processEvents()
            surface = self.w.centralWidget()
            self.assertNotIsInstance(surface, BrandSurface)
            for file_mode in (True, False, True, False):
                (self.w.enter_file_mode if file_mode else self.w.leave_file_mode)()
                self.app.processEvents()
                scroll = self.w.content_scroll.verticalScrollBar()
                scroll.setValue(scroll.maximum())
                self.app.processEvents()
                normal = surface.grab().toImage()
                with patch('brand_background.paint_curve', new=lambda *args: None):
                    self.assertEqual(normal, surface.grab().toImage())
                self.w.grab().save(str(folder / f'anchor-{width}-{file_mode}.png'))

    def test_selected_backup_uses_vertical_accent_not_bottom_accent(self):
        table = BackupTable()
        self.addCleanup(table.deleteLater)
        table.setProperty('transparentRows', True)
        table.setRowCount(1)
        table.hover_row = 0
        option = QStyleOptionViewItem()
        option.rect = QRect(4, 4, 110, 30)
        option.state = QStyle.State_Selected | QStyle.State_Enabled
        for dark in (False, True):
            set_dark(dark)
            image = QImage(120, 40, QImage.Format_ARGB32)
            image.fill(Qt.transparent)
            painter = QPainter(image)
            try:
                with patch.object(QStyledItemDelegate, 'paint', new=lambda *args: None):
                    table.itemDelegate().paint(painter, option, table.model().index(0, 0))
            finally:
                painter.end()
            self.assertEqual(image.pixelColor(4, 18), QColor(current()['PRIMARY']))
            self.assertEqual(image.pixelColor(60, 33), QColor(current()['BORDER']))
            self.assertEqual(image.pixelColor(60, 18).alpha(), 0)
