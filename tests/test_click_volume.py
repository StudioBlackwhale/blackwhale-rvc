import os
from pathlib import Path
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt, QPoint, QPointF, QEvent, QTimer
from PySide6.QtGui import QEnterEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QSlider
import test_model_settings as fixtures
from theme_manager import set_dark
from ui_i18n import set_language


class ClickVolumeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_dark, False)
        self.addCleanup(set_language, 'ja_JP')
        self.w, self.app = self.fixture.window, self.fixture.app
        self.w._skip_startup_actions = True
        self.w.show()
        self.app.processEvents()

    def mini(self):
        self.w.enter_mini_mode()
        self.app.processEvents()
        mini = self.w._mini_window
        self.addCleanup(mini.hide)
        return mini

    def test_device_buttons_click_toggle_outside_close_and_no_hover(self):
        for key, button in self.w.device_volume_buttons.items():
            combo = getattr(self.w, 'audio_' + key + '_combo')
            self.assertTrue(combo.rect().contains(button.geometry()))
            point = QPointF(button.rect().center())
            self.app.sendEvent(button, QEnterEvent(point, point, point))
            self.assertIsNone(button.panel)
            QTest.mouseClick(button, Qt.LeftButton)
            self.assertTrue(button.panel.isVisible())
            self.assertTrue(button.isChecked())
            self.assertFalse(combo.view().isVisible())
            QTest.mouseClick(button, Qt.LeftButton)
            self.assertFalse(button.panel.isVisible())
            QTest.mouseClick(button, Qt.LeftButton)
            QTest.mouseClick(self.w, Qt.LeftButton, pos=QPoint(10, 80))
            self.assertFalse(button.panel.isVisible())

    def test_single_open_panel_and_no_visible_old_sliders(self):
        self.assertFalse(self.w.input_volume_row.isVisible())
        for key in ('input', 'output', 'monitor'):
            self.assertFalse(getattr(self.w, 'footer_' + key + '_volume_slider').isVisible())
        a, b = self.w.device_volume_buttons['input'], self.w.device_volume_buttons['output']
        a.click()
        b.click()
        self.assertFalse(a.panel.isVisible())
        self.assertTrue(b.panel.isVisible())

    def test_gain_numeric_mute_all_routes_use_existing_handlers(self):
        self.w.backend_controller.is_running = True
        for key, button in self.w.device_volume_buttons.items():
            button.click()
            panel = button.panel
            _, slider, field = panel.rows[key]
            self.w.backend_controller.reset_mock()
            slider.setValue(-12)
            self.assertEqual(getattr(self.w, key + '_volume_spin').value(), -12)
            self.w.backend_controller.update.assert_called_once()
            slider.setValue(-31)
            self.assertTrue(getattr(self.w, key + '_mute_button').isChecked())
            field.setValue(-8)
            self.assertFalse(getattr(self.w, key + '_mute_button').isChecked())
            self.assertEqual(getattr(self.w, key + '_volume_spin').value(), -8)
            self.w.backend_controller.start.assert_not_called()
            self.w.backend_controller.stop.assert_not_called()

    def test_pending_numeric_entry_survives_sync_and_units_excluded(self):
        button = self.w.device_volume_buttons['input']
        button.click()
        field = button.panel.rows['input'][2]
        field.setValue(-5)
        field.lineEdit().selectAll()
        self.assertEqual(field.lineEdit().selectedText(), '-5')
        QTest.keyClicks(field.lineEdit(), '-23')
        button.panel.sync()
        self.assertEqual(field.cleanText(), '-23')
        QTest.mouseClick(self.w, Qt.LeftButton, pos=QPoint(10, 80))
        self.assertFalse(button.panel.isVisible())
        self.assertEqual(self.w.input_volume_spin.value(), -23)

    def test_mini_center_button_shows_both_rows_below_without_resize(self):
        mini = self.mini()
        geometry = mini.geometry()
        self.assertEqual(mini.height(), 132)
        self.assertAlmostEqual(mini.volume_button.geometry().center().x(), mini.width() / 2, delta=1)
        self.assertFalse([s for s in mini.findChildren(QSlider) if s.isVisible()])
        mini.volume_button.click()
        panel = mini.volume_button.panel
        self.assertEqual(set(panel.rows), {'output', 'monitor'})
        self.assertTrue(all(field.isVisible() for _, _, field in panel.rows.values()))
        self.assertEqual(mini.geometry(), geometry)
        self.assertEqual(panel.y(), mini.y() + mini.height())
        panel.rows['output'][1].setValue(-11)
        panel.rows['monitor'][1].setValue(-19)
        self.assertEqual(self.w.output_volume_spin.value(), -11)
        self.assertEqual(self.w.monitor_volume_spin.value(), -19)
        mini.volume_button.click()
        self.assertFalse(panel.isVisible())

    def test_disable_modal_mode_and_settings_close(self):
        button = self.w.device_volume_buttons['monitor']
        button.click()
        panel = button.panel
        self.w.footer_monitor_volume_slider.setEnabled(False)
        panel.sync()
        self.assertFalse(panel.rows['monitor'][1].isEnabled())
        before = self.w.monitor_volume_spin.value()
        panel.apply('monitor', 21)
        self.assertEqual(self.w.monitor_volume_spin.value(), before)
        with patch('program_actions.ProgramSettingsDialog') as dialog:
            self.w.open_program_settings()
            self.assertFalse(panel.isVisible())
            dialog.return_value.exec.assert_called_once()
        mini = self.mini()
        mini.volume_button.click()
        self.w.leave_mini_mode()
        self.assertFalse(mini.volume_button.panel.isVisible())

    def test_escape_keeps_settings_toggle(self):
        from program_settings import ProgramSettingsDialog
        button = self.w.device_volume_buttons['output']
        button.click()
        opened = []
        def create(owner, parent=None):
            dialog = ProgramSettingsDialog(owner, parent=parent)
            def close():
                opened.append(dialog.isVisible())
                QTest.keyClick(dialog, Qt.Key_Escape)
            QTimer.singleShot(0, close)
            return dialog
        with patch('program_actions.ProgramSettingsDialog', side_effect=create):
            QTest.keyClick(button.panel.rows['output'][2], Qt.Key_Escape)
        self.assertEqual(opened, [True])
        self.assertFalse(button.panel.isVisible())

    def test_language_theme_previews(self):
        folder = Path(os.environ['RVC_TEST_PREVIEW_DIR'])
        folder.mkdir(parents=True, exist_ok=True)
        for lang in range(3):
            self.w.on_language_changed(lang, persist=False)
            for dark in (False, True):
                set_dark(dark)
                self.w.resize(1020, 840)
                self.app.processEvents()
                button = self.w.device_volume_buttons['input']
                button.click()
                button.panel.rows['input'][2].setValue(-23)
                self.app.processEvents()
                self.w.grab().save(str(folder / f'main-{lang}-{dark}.png'))
                button.panel.grab().save(str(folder / f'device-{lang}-{dark}.png'))
                button.panel.hide()
                mini = self.mini()
                mini.volume_button.click()
                self.app.processEvents()
                mini.grab().save(str(folder / f'mini-{lang}-{dark}.png'))
                mini.volume_button.panel.grab().save(str(folder / f'pair-{lang}-{dark}.png'))
                self.w.leave_mini_mode()
