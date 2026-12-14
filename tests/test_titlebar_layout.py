import unittest
from unittest.mock import patch
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QFormLayout
import test_model_settings as fixtures
from program_settings import ProgramSettingsDialog
from ui_i18n import set_language
from window_chrome import TITLE_HEIGHT


class TitleBarLayoutTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.window, self.app = self.fixture.window, self.fixture.app
        self.window.show()
        self.app.processEvents()

    def test_title_center_logo_height_and_resize_group(self):
        initial = None
        for width in (1000, 1200, 1600):
            self.window.resize(width, 900)
            self.app.processEvents()
            bar = self.window.title_bar
            self.assertEqual(bar.height(), 42)
            self.assertEqual(bar.logo.width(), 30)
            self.assertAlmostEqual(bar.title.geometry().center().x(), bar.width()/2, delta=1)
            self.assertEqual(self.window.preset_columns, 4)
            self.assertEqual(self.window.preset_footer_buttons.width(), self.window.preset_scroll.width())
            self.assertEqual(self.window.preset_footer_buttons.x(), self.window.preset_scroll.x())
            last = self.window.restore_settings_button
            self.assertEqual(last.x()+last.width(), self.window.preset_footer_buttons.width())
            current = [w.size() for w in (self.window.preset_column, self.window.audio_card_frame,
                                         self.window.general_card_frame, self.window.performance_card_frame)]
            if initial is None: initial = current
            self.assertEqual(initial, current)

    def test_native_hit_regions(self):
        window, bar = self.window, self.window.title_bar
        self.assertEqual(window.caption_hit_test(QPoint(window.width()//2, 25)), 2)
        self.assertEqual(window.caption_hit_test(bar.maximize.mapTo(window, bar.maximize.rect().center())), 9)
        self.assertEqual(window.caption_hit_test(bar.close_button.mapTo(window, bar.close_button.rect().center())), 1)
        self.assertEqual(window.caption_hit_test(QPoint(2, 2)), 13)
        self.assertEqual(window.caption_hit_test(QPoint(window.width()-2, window.height()-2)), 17)

    def test_buttons_maximize_restore_and_title_change(self):
        original = self.window.size()
        self.window.title_bar.maximize.click()
        self.app.processEvents()
        self.assertTrue(self.window.isMaximized())
        self.window.title_bar.maximize.click()
        self.app.processEvents()
        self.assertFalse(self.window.isMaximized())
        self.assertEqual(self.window.size(), original)
        self.window.setWindowTitle('New title')
        self.assertEqual(self.window.title_bar.title.text(), 'New title')

    def test_language_first_and_exit_choices_exclusive_and_transactional(self):
        for original in (False, True):
            self.window.close_to_tray = original
            dialog = ProgramSettingsDialog(self.window)
            form = dialog.tabs.widget(0).layout().itemAt(0).layout()
            self.assertIs(form.itemAt(0, QFormLayout.LabelRole).widget(), dialog.language_label)
            first_field = form.itemAt(0, QFormLayout.FieldRole).widget()
            self.assertTrue(first_field.isAncestorOf(dialog.language_icon))
            self.assertTrue(first_field.isAncestorOf(dialog.language_combo))
            self.assertEqual(dialog.close_tray_radio.isChecked(), original)
            self.assertNotEqual(dialog.close_exit_radio.isChecked(), dialog.close_tray_radio.isChecked())
            dialog.close_exit_radio.click()
            self.assertFalse(dialog.close_tray_radio.isChecked())
            dialog.close_exit_radio.click()
            self.assertTrue(dialog.close_exit_radio.isChecked())
            dialog.close_tray_radio.click()
            self.assertFalse(dialog.close_exit_radio.isChecked())
            self.assertEqual(self.window.close_to_tray, original)
            with patch.object(dialog, '_ask_save_changes', return_value=2):
                dialog.reject()
            self.assertEqual(self.window.close_to_tray, original)
            dialog.deleteLater()

    def test_accept_saves_selected_exit_choice(self):
        dialog = ProgramSettingsDialog(self.window)
        dialog.close_exit_radio.click()
        with patch.object(self.window, 'apply_program_preferences', return_value=True) as save:
            dialog.accept()
            self.assertFalse(save.call_args.args[1])
        dialog.deleteLater()


if __name__ == '__main__':
    unittest.main()
