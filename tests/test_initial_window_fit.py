from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QRect
import test_model_settings as fixtures


class InitialWindowFitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ModelSettingsUiTests.setUpClass()

    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.window = self.fixture.window
        self.window.show()
        self.fixture.app.processEvents()

    def fit(self, available):
        screen = SimpleNamespace(availableGeometry=lambda: available)
        with patch.object(self.window, "screen", return_value=screen):
            self.window._apply_initial_window_size()
        self.fixture.app.processEvents()

    def test_tall_screen_opens_with_complete_settings_visible(self):
        self.fit(QRect(0, 0, 1920, 1040))
        self.assertGreater(self.window.height(), 720)
        self.assertEqual(self.window.content_scroll.verticalScrollBar().maximum(), 0)
        self.assertGreaterEqual(self.window.content_scroll.viewport().height(),
                                self.window.content_wrapper.height())

    def test_short_screen_keeps_footer_inside_work_area_and_content_scrollable(self):
        area = QRect(1920, -50, 1280, 720)
        self.fit(area)
        self.assertTrue(area.contains(self.window.frameGeometry()))
        self.assertGreater(self.window.content_scroll.verticalScrollBar().maximum(), 0)
        self.assertTrue(self.window.centralWidget().rect().contains(self.window.footer_frame.geometry()))

    def test_fit_uses_current_screen_origin_including_negative_coordinates(self):
        area = QRect(-1920, 120, 1920, 1040)
        self.fit(area)
        self.assertTrue(area.contains(self.window.frameGeometry()))

    def test_tray_restore_does_not_override_user_resized_window(self):
        self.fit(QRect(0, 0, 1920, 1040))
        self.window.resize(1100, 760)
        self.fixture.app.processEvents()
        before = self.window.geometry()
        self.window.hide()
        self.window.show()
        self.fixture.app.processEvents()
        self.assertEqual(self.window.geometry(), before)


if __name__ == "__main__":
    unittest.main()
