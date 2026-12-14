import unittest
from types import SimpleNamespace
from unittest.mock import patch
from PySide6.QtCore import QPoint, QRect, Qt, QCoreApplication, QEvent
import test_model_settings as fixtures
from program_settings import ProgramSettingsDialog
from theme_manager import set_dark
from design_tokens import APP_VERSION


class LayoutSpacingRevisionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_dark, False)
        self.window, self.app = self.fixture.window, self.fixture.app

    def test_initial_card_gaps_and_bottom_gap(self):
        window = self.window
        window.show()
        screen = SimpleNamespace(availableGeometry=lambda: QRect(0, 0, 1920, 1080))
        with patch.object(window, 'screen', return_value=screen):
            window._apply_initial_window_size()
        self.app.processEvents()
        self.assertEqual(window.cards_grid.horizontalSpacing(), 5)
        self.assertEqual(window.cards_grid.verticalSpacing(), 5)
        bottom = window.content_wrapper.mapTo(window, QPoint(0, window.content_wrapper.height())).y()
        separator = window.footer_separator.mapTo(window, QPoint()).y()
        self.assertEqual(separator - bottom, 30)
        self.assertEqual(window.content_scroll.verticalScrollBar().maximum(), 0)

    def test_compact_tabs_and_nested_hint_in_all_languages(self):
        dialog = ProgramSettingsDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        for language in range(dialog.language_combo.count()):
            dialog.language_combo.setCurrentIndex(language)
            self.app.processEvents()
            bar = dialog.tabs.tabBar()
            widths = [bar.tabRect(i).width() for i in range(bar.count())]
            self.assertLessEqual(max(widths) - min(widths), 1)
            self.assertLess(bar.tabRect(0).height(), 40)
            for i in range(bar.count()):
                self.assertGreaterEqual(widths[i], bar.fontMetrics().horizontalAdvance(bar.tabText(i)) + 20)
            dialog.tabs.setCurrentIndex(1)  # WASAPI moved to the audio tab
            self.app.processEvents()
            check = dialog.exclusive_check
            self.assertFalse(hasattr(dialog, 'wasapi_hint'))
            self.assertTrue(check.toolTip())
            self.assertEqual(check.toolTip(), dialog.wasapi_label.toolTip())
            xs = {item.mapTo(dialog, QPoint()).x() for item in (check, dialog.passthrough_confirm_check)}
            self.assertEqual(len(xs), 1)
            dialog.tabs.setCurrentIndex(0)
            self.app.processEvents()
            xs = {item.mapTo(dialog, QPoint()).x() for item in
                  (dialog.last_check, dialog.preload_check, dialog.auto_check)}
            self.assertEqual(len(xs), 1)

    def test_brand_alignment_and_separate_version(self):
        dialog = ProgramSettingsDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        dialog.tabs.setCurrentIndex(5)
        dialog.show()
        for dark in (False, True):
            set_dark(dark)
            self.app.processEvents()
            title, version, owner, logo = dialog.brand_title, dialog.brand_version, dialog.brand_copyright, dialog.studio_logo
            self.assertTrue(title.alignment() & Qt.AlignLeft)
            self.assertTrue(version.alignment() & Qt.AlignLeft)
            self.assertEqual(title.x(), version.x())
            self.assertTrue(version.text().startswith('v.' + APP_VERSION))
            self.assertNotIn(APP_VERSION, title.text())
            self.assertFalse(version.font().bold())
            self.assertGreater(title.font().pixelSize(), version.font().pixelSize())
            bottom = lambda item: item.mapTo(dialog, QPoint(0, item.height())).y()
            self.assertLessEqual(owner.y() - version.geometry().bottom(), 6)
            self.assertGreaterEqual(dialog.brand_logo_column.y(), 30)

    def test_info_bottom_padding_survives_language_changes(self):
        dialog = ProgramSettingsDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        dialog.tabs.setCurrentIndex(5)
        dialog.show()
        for language in range(dialog.language_combo.count()):
            dialog.language_combo.setCurrentIndex(language)
            self.app.processEvents()
            pane, browser = dialog.tabs.widget(5), dialog.licenses_browser
            self.app.processEvents()
            bottom = browser.mapTo(pane, QPoint(0, browser.height())).y()
            self.assertGreaterEqual(pane.height() - bottom, 18)

    def test_pending_layout_callback_is_owned_by_dialog(self):
        dialog = ProgramSettingsDialog(self.window)
        self.assertIs(dialog._info_fit_timer.parent(), dialog)
        dialog.tabs.setCurrentIndex(5)
        dialog.show()
        dialog._schedule_info_fit()
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()


if __name__ == '__main__':
    unittest.main()
