import unittest
from unittest.mock import patch
from copy import deepcopy

import test_model_settings as fixtures
import test_ui_theme as theme_tests
from PySide6.QtCore import QSize
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QPushButton
from PySide6.QtTest import QTest
import main_window
from theme_manager import set_dark, current
from ui_i18n import set_language, retranslate_tree
from qt_settle import settle_deferred_deletes
from widgets import ModelPresetDialog


class ButtonFeedbackTests(unittest.TestCase):
    color_at = theme_tests.UiThemeTests.color_at
    hover = theme_tests.UiThemeTests.hover

    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        set_dark(False)
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.addCleanup(set_dark, False)
        self.window, self.app = self.fixture.window, self.fixture.app
        self.window.show()
        self.app.processEvents()
        settle_deferred_deletes()  # Timed checks below must not absorb earlier tests' cleanup.

    def test_outlined_states_both_themes(self):
        for dark in (False, True):
            set_dark(dark)
            for item in (self.window.save_settings_button, self.window.restore_settings_button,
                         self.window.program_settings_button):
                # The caption gear covers x=10; sample its unpainted inner margin.
                color = lambda: self.color_at(item, 3 if item is self.window.program_settings_button else 10)
                item.setEnabled(True)
                self.hover(item, False)
                normal = color()
                self.hover(item, True)
                self.assertEqual(color(), current()['BUTTON_HOVER'].upper())
                item.setDown(True)
                self.app.processEvents()
                self.assertEqual(color(), current()['BUTTON_PRESSED'].upper())
                self.assertNotEqual(normal, color())
                item.setDown(False)
                item.setEnabled(False)
                self.assertNotEqual(color(), current()['BUTTON_HOVER'].upper())
                item.setEnabled(True)

    def test_dialog_states(self):
        dialog = ModelPresetDialog('edit', {'name': 'Test'}, self.window)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        item = dialog.findChild(QPushButton, 'DialogOutlined')
        self.assertIsNotNone(item)
        for dark in (False, True):
            set_dark(dark)
            self.hover(item, True)
            self.assertEqual(self.color_at(item), current()['BUTTON_HOVER'].upper())
            item.setDown(True)
            self.app.processEvents()
            self.assertEqual(self.color_at(item), current()['BUTTON_PRESSED'].upper())
            item.setDown(False)

    def test_save_success_timer_and_status_unchanged(self):
        item = self.window.save_settings_button
        status = self.window.footer_status_label.text()
        item.click()
        self.assertTrue(item._saved)
        self.assertFalse(item.icon().isNull())
        self.assertEqual(item._feedback_timer.interval(), 1000)
        self.assertEqual(self.window.footer_status_label.text(), status)
        QTest.qWait(1100)
        self.assertFalse(item._saved)
        self.assertTrue(item.icon().isNull())

    def test_failed_save_clears_success_without_changing_presets(self):
        item = self.window.save_settings_button
        item.click()
        before = deepcopy(self.window.presets)
        with (patch.object(main_window, '_atomic_write_json', side_effect=OSError('test')),
              patch.object(main_window.AppMessageDialog, 'exec', return_value=1)):
            item.click()
        self.assertFalse(item._saved)
        self.assertEqual(self.window.presets, before)

    def test_edit_and_selection_clear_success(self):
        item = self.window.save_settings_button
        item.click()
        self.fixture.general_row().value_box.setValue(5)
        self.assertFalse(item._saved)
        item.click()
        self.window.select_preset('b')
        self.assertFalse(item._saved)

    def test_equal_widths_all_locales_and_stable_success_geometry(self):
        buttons = [self.window.import_model_button, self.window.save_settings_button,
                   self.window.restore_settings_button]
        for language in ('ko_KR', 'ja_JP', 'en_US', 'zh_CN', 'zh_TW'):
            set_language(language)
            retranslate_tree(self.window)
            self.app.processEvents()
            widths = [item.width() for item in buttons]
            self.assertLessEqual(max(widths) - min(widths), 1)
            for a, b in zip(buttons, buttons[1:]):
                self.assertEqual(b.x() - a.x() - a.width(), 8)
            item = buttons[1]
            before = item.geometry()
            for saved in (False, True):
                item.show_saved() if saved else item.reset_feedback()
                self.app.processEvents()
                self.assertEqual(item.geometry(), before)
                for b in buttons:
                    needed = b.fontMetrics().horizontalAdvance(b.text()) + 26
                    if not b.icon().isNull():
                        needed += 18
                    self.assertLessEqual(needed, b.width(), (language, b.text(), needed, b.width()))
            item.reset_feedback()

    def test_vector_icon_theme_and_scale(self):
        item = self.window.save_settings_button
        item.show_saved()
        keys = []
        for dark in (False, True):
            set_dark(dark)
            keys.append(item.icon().cacheKey())
            for size in (14, 28):
                image = item.icon().pixmap(QSize(size, size), QIcon.Normal).toImage()
                self.assertEqual(image.width(), size)
                self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
                self.assertTrue(any(image.pixelColor(x, y).alpha() for x in range(size) for y in range(size)))
        self.assertNotEqual(*keys)

    def test_convert_pressed_is_not_just_hover(self):
        item = self.window.footer_action_button
        item._animation.stop()
        for dark in (False, True):
            set_dark(dark)
            item.setProgress(0.0)
            item._hovered = True
            item._pressed = True
            self.assertEqual(self.color_at(item, x=72, y=9), current()['PRIMARY_PRESSED'].upper())
            item._pressed = False
            self.assertEqual(self.color_at(item, x=72, y=9), current()['PRIMARY_LIGHT'].upper())
