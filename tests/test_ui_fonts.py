import unittest

import test_model_settings as fixtures
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QLabel, QPushButton
from design_tokens import FONT_FAMILY, CONSOLE_FONT
from hotkey_dialog import HotkeyDialog
from ui_i18n import set_language, font_family
from widgets import AppMessageDialog, ModelPresetDialog


class UiFontTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.app = self.fixture.app
        original = self.app.font()
        self.addCleanup(self.app.setFont, original)
        self.addCleanup(set_language, "ja_JP")
        self.app.setFont(QFont(FONT_FAMILY, original.pointSize()))
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.window = self.fixture.window

    def test_ui_and_numeric_fields_request_pretendard(self):
        self.assertEqual(FONT_FAMILY, "Pretendard JP")
        self.assertEqual(CONSOLE_FONT, FONT_FAMILY)
        self.window.show()
        self.app.processEvents()
        for language in (0, 1, 2):
            self.window.language_combo.setCurrentIndex(language)
            self.window.on_language_changed(language)
            self.app.processEvents()
            for widget in (self.window.save_settings_button, self.window.audio_input_combo,
                           self.window.monitor_volume_spin, self.fixture.general_row().value_box,
                           self.window.footer_action_button, self.window.footer_inference_label,
                           self.window.output_noise_check):
                self.assertEqual(widget.font().family(), font_family(), widget.objectName())

    def test_dialog_text_and_buttons_inherit_pretendard(self):
        for dialog in (AppMessageDialog("エラー", "test", self.window),
                       ModelPresetDialog("edit", {"name": "Test"}, self.window),
                       HotkeyDialog({"name": "Test"}, lambda value: None, parent=self.window)):
            self.addCleanup(dialog.deleteLater)
            dialog.show()
            self.app.processEvents()
            for widget in dialog.findChildren(QLabel) + dialog.findChildren(QPushButton):
                self.assertEqual(widget.font().family(), FONT_FAMILY, widget.text())
            dialog.close()
