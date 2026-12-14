import unittest
from unittest.mock import patch
from PySide6.QtCore import QPoint, QEvent, Qt
from PySide6.QtGui import QEnterEvent, QIcon, QPixmap
from PySide6.QtWidgets import QApplication
import test_model_settings as fixtures
from desktop_integration import TrayController
from widgets import RoundedMenu


class ChromeRestoreTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.window, self.app = self.fixture.window, self.fixture.app
        self.window.show()
        self.app.processEvents()

    def test_duplicate_requests_in_same_event_stack_toggle_only_once(self):
        self.window.request_toggle_maximized()
        self.window.request_toggle_maximized()
        self.app.processEvents()
        self.app.processEvents()
        self.assertTrue(self.window.isMaximized())
        self.window.request_toggle_maximized()
        self.app.processEvents()
        self.app.processEvents()
        self.assertFalse(self.window.isMaximized())

    def test_model_toolbar_stays_at_bottom_and_section_gap_compact(self):
        for language in (0, 1, 2):
            self.window.language_combo.setCurrentIndex(language)
            self.app.processEvents()
            # Output gain moved to the footer; the model toolbar must not move with it.
            toolbar = self.window.preset_footer_buttons
            bottom = toolbar.mapTo(self.window.preset_column, QPoint(0, toolbar.height())).y()
            column = self.window.preset_column
            self.assertEqual(bottom, column.contentsRect().bottom() + 1 - column.layout().contentsMargins().bottom())
            self.assertEqual(self.window.cards_grid.verticalSpacing(), 5)

    def test_title_logo_attached_and_separator_and_four_corners(self):
        bar = self.window.title_bar
        self.assertEqual(bar.title.x() - (bar.logo.x()+bar.logo.width()), 7)
        self.assertIn('border-bottom: 1px', bar.styleSheet())
        self.assertEqual(self.window.footer_separator.height(), 1)
        mask = self.window.mask()
        for point in (QPoint(0, 0), QPoint(self.window.width()-1, 0),
                      QPoint(0, self.window.height()-1), QPoint(self.window.width()-1, self.window.height()-1)):
            self.assertFalse(mask.contains(point))
        self.assertTrue(mask.contains(self.window.rect().center()))

    def test_menu_shrinks_to_longest_text_and_has_round_bounds(self):
        menu = self.window.create_model_menu('a')
        self.addCleanup(menu.deleteLater)
        self.assertIsInstance(menu, RoundedMenu)
        menu.show()
        self.app.processEvents()
        longest = max(menu.fontMetrics().horizontalAdvance(a.text()) for a in menu.actions())
        self.assertGreaterEqual(menu.width(), 160)
        self.assertLessEqual(menu.width(), max(160, longest+70))
        self.assertFalse(menu.mask().contains(QPoint(0, 0)))
        menu.hide()

    def test_tray_first_action_has_logo_in_icon_column(self):
        pixels = QPixmap(32, 32)
        pixels.fill(Qt.blue)
        self.window.setWindowIcon(QIcon(pixels))
        tray = TrayController(self.window)
        self.addCleanup(tray.tray.hide)
        self.addCleanup(tray.deleteLater)
        self.assertFalse(tray.show_action.icon().isNull())
        self.assertTrue(tray.show_action.isIconVisibleInMenu())
        self.assertIsInstance(tray.menu, RoundedMenu)
