"""Caption menu anchoring and discoverable language selection."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from copy import deepcopy

from PySide6.QtCore import QTimer, Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFormLayout
from theme_manager import set_dark
from ui_i18n import set_language, tr, SUPPORTED_LANGUAGES
from program_settings import ProgramSettingsDialog
from window_chrome import MODE_MENU_RIGHT_MARGIN, MODE_TEXT_RIGHT_INSET
import test_model_settings as fixtures


class ModeLanguageTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.ModelSettingsUiTests()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.addCleanup(set_dark, False)
        self.addCleanup(set_language, 'ja_JP')
        self.w, self.app = fixture.window, fixture.app
        self.w.show()
        self.app.processEvents()
        self.folder = Path(os.environ['RVC_TEST_PREVIEW_DIR'])
        self.folder.mkdir(parents=True, exist_ok=True)

    def test_caption_font_and_native_popup_alignment(self):
        bar = self.w.title_bar
        self.assertEqual(bar.file_button.font().pixelSize(), 14)
        self.assertIn('text-align: right', bar.file_button.styleSheet())
        for language in range(len(SUPPORTED_LANGUAGES)):
            self.w.language_combo.setCurrentIndex(language)
            self.app.processEvents()
            observed = []
            def inspect():
                observed.append((bar.mode_menu.geometry().right(), bar.mode_arrow_right()))
                if language == 1:
                    bar.grab().scaledToWidth(bar.width() * 2).save(str(self.folder / 'mode-header.png'))
                    bar.mode_menu.grab().save(str(self.folder / 'mode-menu.png'))
                bar.mode_menu.hide()
            QTimer.singleShot(60, inspect)
            bar.file_button.showMenu()
            # Wait for the timer instead of a fixed 90 ms: under load (or with windows left
            # by earlier tests) the 60 ms timer can fire later than that.
            for _ in range(200):
                if observed:
                    break
                QTest.qWait(10)
            self.assertEqual(len(observed), 1)
            right, anchor = observed[0]
            bounds = bar.file_button.screen().availableGeometry()
            self.assertEqual(right, min(anchor + MODE_MENU_RIGHT_MARGIN, bounds.right()))
            self.assertFalse(self.w._file_mode)

    def test_arrow_position_stays_fixed_between_modes(self):
        bar = self.w.title_bar
        before = bar.mode_arrow_right()
        bar._select_mode('file')
        self.app.processEvents()
        self.assertEqual(bar.mode_arrow_right(), before)
        self.assertTrue(bar.mode_actions['file'].isChecked())
        bar._select_mode('realtime')
        self.app.processEvents()
        self.assertEqual(bar.mode_arrow_right(), before)
        self.assertTrue(bar.mode_actions['realtime'].isChecked())

    def test_globe_opens_existing_language_list_and_follows_theme(self):
        dialog = ProgramSettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        icons = []
        for dark in (False, True):
            set_dark(dark)
            self.app.processEvents()
            icons.append(dialog.language_icon.icon().pixmap(18, 18).toImage())
            self.assertFalse(icons[-1].isNull())
            self.assertIs(dialog.language_icon.parentWidget(), dialog.language_combo.parentWidget())
            self.assertLess(dialog.language_icon.geometry().right(), dialog.language_combo.x())
            self.assertLess(dialog.language_label.mapTo(dialog, QPoint()).x(),
                            dialog.language_icon.mapTo(dialog, QPoint()).x())
            form = dialog.language_label.parentWidget().layout().itemAt(0).layout()
            self.assertEqual(dialog.language_label.x(), form.itemAt(1, QFormLayout.ItemRole.LabelRole).widget().x())
            self.assertEqual(dialog.language_icon.accessibleName(), tr('言語'))
            dialog.grab().save(str(self.folder / f'language-{dark}.png'))
        self.assertNotEqual(icons[0], icons[1])
        dialog.language_icon.click()
        self.app.processEvents()
        self.assertTrue(dialog.language_combo.view().isVisible())
        dialog.language_combo.hidePopup()
        for language in (*SUPPORTED_LANGUAGES[1:], 'ja_JP'):
            dialog.language_combo.setCurrentIndex(SUPPORTED_LANGUAGES.index(language))
            self.app.processEvents()
            self.assertEqual(dialog.language_label.text(), tr('言語'))
            self.assertEqual(dialog.language_icon.accessibleName(), tr('言語'))
        self.assertIn('한국어', [dialog.language_combo.itemText(i) for i in range(dialog.language_combo.count())])
        dialog.reject()

    def test_mode_menu_alpha_border_and_text_spacing(self):
        bar = self.w.title_bar
        menu = bar.mode_menu
        self.assertGreaterEqual(MODE_TEXT_RIGHT_INSET, 24)
        for dark in (False, True):
            set_dark(dark)
            bar.file_button.showMenu()
            self.app.processEvents()
            self.assertTrue(menu.mask().isEmpty())
            self.assertTrue(menu.testAttribute(Qt.WA_TranslucentBackground))
            pixmap = menu.grab()
            image = pixmap.toImage()
            self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
            self.assertGreater(image.pixelColor(image.width() // 2, 1).alpha(), 0)
            pixmap.scaledToWidth(menu.width() * 3).save(str(self.folder / f'popup-border-{dark}.png'))
            menu.hide()

    def test_settings_model_rows_reveal_logo(self):
        seed = deepcopy(self.w.presets[0])
        self.w.presets = [dict(deepcopy(seed), id=f'preview-{i}', name=f'Model {i}') for i in range(8)]
        dialog = ProgramSettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        dialog.tabs.setCurrentIndex(2)
        dialog.show()
        table = dialog.model_panel.table
        table.selectRow(3)
        table.hover_row = 4
        self.assertTrue(table.property('transparentRows'))
        self.assertFalse(table.viewport().autoFillBackground())
        surface = dialog.tabs.widget(2)
        for dark in (False, True):
            set_dark(dark)
            self.app.processEvents()
            normal = surface.grab().toImage()
            dialog.grab().save(str(self.folder / f'models-{dark}.png'))
            with patch('brand_background.paint_curve', new=lambda *args: None):
                plain = surface.grab().toImage()
            for row in (3, 4):
                rect = table.visualItemRect(table.item(row, 0))
                rect.setWidth(table.viewport().width())
                rect.moveTopLeft(table.viewport().mapTo(surface, rect.topLeft()))
                scale = normal.devicePixelRatio()
                changed = sum(normal.pixelColor(round(x * scale), round(y * scale)) != plain.pixelColor(round(x * scale), round(y * scale))
                              for x in range(rect.left()+3, rect.right()-3, 5)
                              for y in range(rect.top()+3, rect.bottom()-3, 5))
                self.assertGreater(changed, 10, (dark, row))
            dialog.grab().save(str(self.folder / f'models-{dark}.png'))
        dialog.reject()
