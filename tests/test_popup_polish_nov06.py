import os
from pathlib import Path
import unittest
from unittest.mock import patch
from PySide6.QtCore import QPoint, QCoreApplication, QEvent
from PySide6.QtWidgets import QTableWidgetItem
import test_model_settings as fixtures
from theme_manager import set_dark
from ui_i18n import set_language
from program_settings import ProgramSettingsDialog


class PopupPolishTests(unittest.TestCase):
    def setUp(self):
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_dark, False)
        self.addCleanup(set_language, 'ja_JP')
        self.w, self.app = self.fixture.window, self.fixture.app
        self.w.show()
        self.app.processEvents()
        self.folder = Path(os.environ['RVC_TEST_PREVIEW_DIR'])
        self.folder.mkdir(parents=True, exist_ok=True)

    def test_device_width_labels_slider_and_mini_labels(self):
        for width in (1020, 1440):
            self.w.resize(width, 840)
            self.app.processEvents()
            for key, button in self.w.device_volume_buttons.items():
                button.click()
                panel = button.panel
                self.app.processEvents()
                title, slider, field = panel.rows[key]
                combo = getattr(self.w, 'audio_' + key + '_combo')
                self.assertEqual(panel.width(), combo.width())
                bounds = combo.screen().availableGeometry()
                self.assertEqual(panel.x(), max(bounds.left(), min(combo.mapToGlobal(QPoint()).x(), bounds.right() - panel.width() + 1)))
                self.assertFalse(title.isVisible())
                self.assertEqual(slider.x(), 12)
                self.assertEqual(slider.width(), panel.width() - 24 - 10 - field.width())
                self.assertLess(slider.geometry().right(), field.x())
                panel.grab().save(str(self.folder / f'gain-{width}-{key}.png'))
                panel.hide()
        self.w.enter_mini_mode()
        mini = self.w._mini_window
        self.addCleanup(mini.hide)
        mini.volume_button.click()
        self.assertTrue(all(title.isVisible() for title, _, _ in mini.volume_button.panel.rows.values()))

    def test_backup_logo_visible_through_list_in_both_themes(self):
        self.w.on_language_changed(1, persist=False)
        dialog = ProgramSettingsDialog(self.w)
        def close_dialog():
            dialog.hide()
            # The fixture owns its parent and removes the app event filter first.
        self.addCleanup(close_dialog)
        dialog.tabs.setCurrentIndex(4)
        dialog.show()
        table = dialog.history_table
        table.setRowCount(2)
        for r in range(2):
            for c, text in enumerate(('Backup ' + str(r + 1), '2026-11-06 12:00', '2')):
                table.setItem(r, c, QTableWidgetItem(text))
        surface = dialog.tabs.widget(4)
        for dark in (False, True):
            set_dark(dark)
            self.app.processEvents()
            viewport = table.viewport()
            self.assertFalse(viewport.autoFillBackground())
            normal = surface.grab().toImage()
            surface.grab().save(str(self.folder / f'backup-{dark}.png'))
            with patch('brand_background.paint_curve', new=lambda *args, **kwargs: None):
                plain = surface.grab().toImage()
            scale = normal.devicePixelRatio()
            origin = viewport.mapTo(surface, QPoint())
            changed = sum(normal.pixelColor(round((origin.x() + x) * scale), round((origin.y() + y) * scale)) !=
                          plain.pixelColor(round((origin.x() + x) * scale), round((origin.y() + y) * scale))
                          for x in range(10, viewport.width() - 10, 8)
                          for y in range(110, viewport.height() - 10, 8))
            self.assertGreater(changed, 10, 'Watermark must remain visible inside the list viewport')
            table.selectRow(0)
            self.assertEqual(table.currentRow(), 0)
