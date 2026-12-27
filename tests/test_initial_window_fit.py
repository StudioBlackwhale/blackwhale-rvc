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

    def test_narrow_work_area_keeps_all_modes_on_one_horizontal_page(self):
        bounds = QRect(0, 0, 854, 456)
        for mode in ('realtime', 'file', 'text'):
            with self.subTest(mode=mode):
                self.window.select_conversion_mode(mode)
                self.fit(bounds)
                self.assertEqual(self.window.content_scroll.horizontalScrollBar().maximum(), 0)
                self.assertTrue(bounds.contains(self.window.frameGeometry()))
                self.assertTrue(self.window.centralWidget().rect().contains(self.window.footer_frame.geometry()))

    def test_export_destinations_line_up_with_last_setting(self):
        w = self.window
        for width, height in ((1020, 820), (1020, 704), (830, 432)):
            w.resize(width, height)
            for mode in ('file', 'text'):
                with self.subTest(mode=mode, width=width, height=height):
                    w.select_conversion_mode(mode)
                    self.fixture.app.processEvents()
                    field = w.file_export_field if mode == 'file' else w.text_card_frame.destination.field
                    last = w._file_row('子音・息の保護')
                    self.assertTrue(field.isVisible())
                    def center(widget):
                        return widget.mapTo(w, widget.rect().center()).y()
                    self.assertLessEqual(abs(center(last) - center(field)), 1)
            w.select_conversion_mode('realtime')

    def test_compact_model_form_keeps_actions_outside_the_scroll_area(self):
        from PySide6.QtWidgets import QScrollArea, QPushButton
        from widgets import ModelPresetDialog
        with patch('widgets.dialog_height_limit', return_value=400):
            dialog = ModelPresetDialog('edit', self.window.presets[0], self.window)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.fixture.app.processEvents()
        body = dialog.findChild(QScrollArea)
        save = dialog.findChild(QPushButton, 'DialogPrimary')
        self.assertIsNotNone(body)
        self.assertEqual(body.horizontalScrollBar().maximum(), 0)
        self.assertLessEqual(dialog.height(), 400)
        self.assertFalse(body.isAncestorOf(save))
        self.assertTrue(dialog.rect().contains(save.mapTo(dialog, save.rect().bottomRight())))
        dialog.reject()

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
