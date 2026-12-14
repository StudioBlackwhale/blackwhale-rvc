"""Language-specific fonts use the standard padded popup item layout."""
import unittest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QStyledItemDelegate
import test_model_settings as fixtures
from program_settings import ProgramSettingsDialog
from theme_manager import set_dark
from ui_i18n import LANGUAGE_NAMES, set_language


class LanguagePopupSpacingTests(unittest.TestCase):
    def test_padding_fonts_and_selection_in_both_themes(self):
        fixture = fixtures.ModelSettingsUiTests()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        w = fixture.window
        d = ProgramSettingsDialog(w)
        self.addCleanup(d.deleteLater)
        d.show()
        fixture.app.processEvents()
        combo = d.language_combo
        self.assertIsInstance(combo.itemDelegate(), QStyledItemDelegate)
        self.assertIn('padding-left: 12px', combo.view().styleSheet())
        self.assertEqual([combo.itemText(i) for i in range(combo.count())], list(LANGUAGE_NAMES))
        for i in range(combo.count()):
            self.assertTrue(combo.itemData(i, Qt.FontRole).family())
        before = w._slider_values()
        w.backend_controller.reset_mock()
        for dark in (False, True):
            set_dark(dark)
            combo.showPopup()
            fixture.app.processEvents()
            view = combo.view()
            index = combo.model().index(2, 0)
            rect = view.visualRect(index)
            self.assertGreaterEqual(rect.height(), 30)
            QTest.mouseMove(view.viewport(), rect.center())
            fixture.app.processEvents()
            QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=rect.center())
            fixture.app.processEvents()
            self.assertEqual(combo.currentIndex(), 2)
            self.assertEqual(w._slider_values(), before)
        w.backend_controller.update.assert_not_called()
        w.backend_controller.start.assert_not_called()
