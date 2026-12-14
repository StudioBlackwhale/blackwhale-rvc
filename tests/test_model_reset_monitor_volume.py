import json
from copy import deepcopy
import unittest
from unittest.mock import patch

import test_model_settings as fixtures
from PySide6.QtCore import Qt, QPoint
from PySide6.QtWidgets import QPushButton
import main_window
from design_tokens import PRIMARY, WHITE
from model_settings import factory_settings, snapshot
from ui_i18n import set_language
from widgets import AppMessageDialog


class ModelResetMonitorVolumeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, "ja_JP")
        self.window = self.fixture.window

    def test_reset_removed_and_restore_without_saved_values_is_noop(self):
        self.assertFalse(hasattr(self.window, "reset_settings_button"))
        self.fixture.general_row().set_value(7)
        before = self.window._collect_runtime_state()
        self.assertFalse(self.window.restore_settings_button.isEnabled())
        self.window.on_restore_settings_clicked()
        self.assertEqual(self.window._collect_runtime_state(), before)

    def test_saved_restore_preserves_global_volume(self):
        self.fixture.general_row().set_value(7)
        self.fixture.save()
        self.window.monitor_volume_spin.setValue(-9)
        self.fixture.general_row().set_value(-2)
        self.window.restore_settings_button.click()
        self.assertEqual(self.fixture.general_row().value_box.value(), 7)
        self.assertEqual(self.window.monitor_volume_spin.value(), -9)

    def test_volume_is_global_persistent_and_not_part_of_model_snapshot(self):
        self.window.monitor_volume_spin.setValue(-11)
        self.fixture.save()
        self.assertNotIn("monitor_volume", self.window._selected_preset()["settings"]["values"])
        self.window.select_preset("b")
        self.window.on_restore_settings_clicked()
        self.assertEqual(self.window.monitor_volume_spin.value(), -11)
        self.window._save_ui_state()
        restarted = self.fixture.create_window()
        self.assertEqual(restarted.monitor_volume_spin.value(), -11)

    def test_reused_slider_and_keyboard_entry_dispatch_once_and_remain_global(self):
        from PySide6.QtTest import QTest
        from widgets import LinkedSliderRow
        row = self.window.monitor_volume_row
        self.assertIsInstance(row, LinkedSliderRow)
        controller = self.window.backend_controller
        controller.is_running = True
        controller.reset_mock()
        row.slider.setValue(37)                     # -30 dB + 37 steps = +7 dB
        self.assertEqual(row.value_box.value(), 7)
        controller.update.assert_called_once()
        self.assertAlmostEqual(controller.update.call_args.args[0]["monitor_volume"], 10 ** (7 / 20))
        self.assertNotIn(row.title, self.window._collect_runtime_state()["parameters"])
        self.window.show()
        row.value_box.setFocus()
        row.value_box.selectAll()
        QTest.keyClicks(row.value_box, "-6")
        QTest.keyClick(row.value_box, Qt.Key_Return)
        self.assertEqual(row.slider.value(), 24)
        self.assertAlmostEqual(self.window._collect_runtime_state()["monitor_volume"], 10 ** (-6 / 20))
        self.fixture.save()
        self.assertNotIn(row.title, self.window._selected_preset()["settings"]["values"]["parameters"])

    def test_monitor_slider_is_disabled_with_shared_endpoint(self):
        self.window.audio_monitor_combo.setCurrentIndex(1)
        self.assertFalse(self.window.monitor_volume_row.slider.isEnabled())
        self.window.audio_monitor_combo.setCurrentIndex(0)
        self.assertTrue(self.window.monitor_volume_row.slider.isEnabled())

    def test_route_toggle_background_distinguishes_all_four_states(self):
        self.window.show()
        control = self.window.footer_mode_switch
        for mode in ("raw", "monitor", "both", "off"):
            control.set_mode(mode)
            self.fixture.app.processEvents()
            for button in (control.output_button, control.monitor_button):
                color = button.grab().toImage().pixelColor(20, 10).name()
                self.assertEqual(color, (PRIMARY if button.isChecked() else WHITE).lower())

    def test_shared_device_disables_volume_without_losing_value(self):
        self.window.monitor_volume_spin.setValue(-12)
        self.window.audio_monitor_combo.setCurrentIndex(1)
        self.assertFalse(self.window.monitor_volume_spin.isEnabled())
        self.window.language_combo.setCurrentIndex(1)
        self.assertIn("같은 출력 장치", self.window.monitor_volume_spin.toolTip())
        self.window.audio_monitor_combo.setCurrentIndex(0)
        self.assertTrue(self.window.monitor_volume_spin.isEnabled())
        self.assertEqual(self.window.monitor_volume_spin.value(), -12)

    def test_invalid_saved_volume_falls_back_safely(self):
        # Saved values are linear gain; the slider shows whole dB (-30 .. +30).
        for value, expected in ((None, 0), ("bad", 0), (-2, -30), (0, -30), (1.0, 0), (0.3, -10),
                                (0.12, -18), (9, 19), (100, 30)):
            state = self.window._collect_runtime_state()
            state["monitor_volume"] = value
            main_window.UI_STATE_PATH.write_text(json.dumps(state), encoding="utf-8")
            self.assertEqual(self.fixture.create_window().monitor_volume_spin.value(), expected)

    def test_program_settings_button_fits_and_remains_available_without_model(self):
        self.window.show()
        for language in (0, 1, 2):
            self.window.language_combo.setCurrentIndex(language)
            for width, height in ((980, 620), (1440, 1000)):
                self.window.resize(width, height)
                self.fixture.app.processEvents()
                button = self.window.program_settings_button
                self.assertIs(button.parentWidget(), self.window.title_bar)
                self.assertTrue(self.window.title_bar.rect().contains(button.geometry()))
                self.assertLessEqual(button.fontMetrics().horizontalAdvance(button.text()), button.width() - 12)
        self.window.clear_selected_preset()
        self.assertTrue(self.window.program_settings_button.isEnabled())

