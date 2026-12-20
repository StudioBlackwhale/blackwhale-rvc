import unittest
from unittest.mock import patch
import test_model_settings as fixtures
import test_ui_theme as theme_tests
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from ui_i18n import LocalButton
from press_feedback import PRESS_FEEDBACK_MS
from program_settings import ProgramSettingsDialog
from theme_manager import set_dark, current
import window_presentation
from qt_settle import settle_deferred_deletes


class WindowPressFeedbackTests(unittest.TestCase):
    hover = theme_tests.UiThemeTests.hover
    color_at = theme_tests.UiThemeTests.color_at

    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        set_dark(False)
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_dark, False)
        self.window, self.app = self.fixture.window, self.fixture.app
        self.window.show()
        self.app.processEvents()
        settle_deferred_deletes()  # Timed checks below must not absorb earlier tests' cleanup.

    # Atomic writes can take longer than the press itself under sustained I/O.
    # The settings tests exercise real saves. Here we measure the button's timer.
    @patch("main_window._atomic_write_json")
    def test_short_click_action_is_immediate_but_color_lasts(self, write):
        button = self.window.save_settings_button
        for dark in (False, True):
            set_dark(dark)
            self.hover(button, True)
            calls = []
            callback = lambda: calls.append(True)
            write.reset_mock()
            button.clicked.connect(callback)
            button.click()
            self.assertEqual(calls, [True])
            write.assert_called_once()
            self.assertFalse(button.isDown())
            self.assertTrue(button._press_feedback.held)
            self.assertEqual(self.color_at(button), current()['BUTTON_PRESSED'].upper())
            QTest.qWait(55)
            self.assertTrue(button._press_feedback.held)
            QTest.qWait(PRESS_FEEDBACK_MS + 30)
            self.assertFalse(button._press_feedback.held)
            self.assertEqual(self.color_at(button), current()['BUTTON_HOVER'].upper())
            self.assertEqual(calls, [True])
            button.clicked.disconnect(callback)

    def test_long_press_stays_down_and_keyboard_is_immediate(self):
        button = LocalButton('test', self.window)
        button.show()
        self.addCleanup(button.deleteLater)
        calls=[]
        button.clicked.connect(lambda: calls.append(True))
        QTest.keyPress(button, Qt.Key_Space)
        QTest.qWait(PRESS_FEEDBACK_MS + 30)
        self.assertTrue(button.isDown())
        self.assertFalse(button._press_feedback.held)
        self.assertEqual(calls, [])
        QTest.keyRelease(button, Qt.Key_Space)
        self.assertEqual(calls, [True])

    @patch("main_window._atomic_write_json")
    def test_repeat_click_restarts_visual_timer_and_disable_clears(self, write):
        button=self.window.save_settings_button
        button.click()
        QTest.qWait(70)
        button.click()
        QTest.qWait(70)
        self.assertTrue(button._press_feedback.held)
        self.assertEqual(write.call_count, 2)
        button.setEnabled(False)
        self.assertFalse(button._press_feedback.held)

    def test_hidden_button_has_no_lingering_press(self):
        button=self.window.save_settings_button
        button.click()
        button.hide()
        self.assertFalse(button._press_feedback.held)
        button.show()
        self.assertFalse(button._press_feedback.held)

    def test_dialog_exec_prepares_while_hidden_and_keeps_theme(self):
        for dark in (False, True):
            set_dark(dark)
            dialog=ProgramSettingsDialog(self.window)
            self.addCleanup(dialog.deleteLater)
            observed=[]
            original=window_presentation.prepare_window
            def prepare(widget):
                observed.append(widget.isVisible())
                original(widget)
                self.assertFalse(widget.isVisible())
            with patch.object(window_presentation, 'prepare_window', side_effect=prepare):
                QTimer.singleShot(0, dialog.reject)
                dialog.exec()
            self.assertEqual(observed, [False])

    def test_main_reopen_prepares_once_and_visible_show_does_not(self):
        self.window.hide()
        observed=[]
        original=window_presentation.prepare_window
        def prepare(widget):
            observed.append(widget.isVisible())
            original(widget)
        with patch.object(window_presentation, 'prepare_window', side_effect=prepare):
            self.window.show()
            self.window.show()
            self.app.processEvents()
        self.assertEqual(observed, [False])

    def test_destroy_during_feedback_is_safe(self):
        button=LocalButton('test')
        button.click()
        button.deleteLater()
        QTest.qWait(PRESS_FEEDBACK_MS + 30)
