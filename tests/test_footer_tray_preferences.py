import json
import unittest
from unittest.mock import patch

import test_model_settings as fixtures
import test_desktop_integration as integration
from PySide6.QtCore import Qt
from ui_i18n import set_language, retranslate_tree


class FooterPresentationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, "ja_JP")
        self.window = self.fixture.window
        self.app = self.fixture.app
        self.window.show()
        self.window.resize(1180, 900)
        self.app.processEvents()

    def test_footer_contains_only_literal_model_name(self):
        self.window._selected_preset()["name"] = "<Model A & B>"
        self.window._update_footer_route()
        self.assertEqual(self.window.footer_model_label.text(), "<Model A & B>")
        self.assertEqual(self.window.footer_model_label.toolTip(), "")
        self.assertEqual(self.window.footer_model_label.textFormat(), Qt.PlainText)
        self.assertTrue(self.window.footer_model_label.property("plainTextName"))

    def test_long_model_name_elides_end_and_preserves_full_name(self):
        name = "Model " * 40
        self.window._selected_preset()["name"] = name
        self.window._update_footer_route()
        self.assertEqual(self.window.footer_model_label.toolTip(), "")
        self.assertTrue(self.window.footer_model_label.text().startswith("Model "))
        self.assertTrue(self.window.footer_model_label.text().endswith("\u2026"))

    def test_route_tooltips_keep_complete_names_and_independent_states(self):
        set_language("ko_KR")
        output = self.window.audio_output_combo
        monitor = self.window.audio_monitor_combo
        output.addItem("Long output", {"name": "Main output device " * 8, "index": 12, "hostapi_name": "WASAPI"})
        monitor.addItem("Long monitor", {"name": "Monitor device " * 8, "index": 13, "hostapi_name": "MME"})
        output.setCurrentIndex(output.count() - 1)
        monitor.setCurrentIndex(monitor.count() - 1)
        for mode in ("raw", "monitor", "both", "off"):
            self.window.footer_mode_switch.set_mode(mode)
            self.window.backend_controller.reset_mock()
            before = self.window._collect_runtime_state()
            self.window._update_footer_route()
            for control, combo, title in ((self.window.footer_mode_switch.output_button, output, "출력"),
                                          (self.window.footer_mode_switch.monitor_button, monitor, "모니터")):
                self.assertIn(combo.currentData()["name"], control.toolTip())
                self.assertIn(combo.currentData()["hostapi_name"], control.toolTip())
                self.assertTrue(control.toolTip().startswith(title + ": " + ("ON" if control.isChecked() else "OFF")))
                self.assertIn("선택 장치:", control.toolTip())
            self.assertEqual(self.window._collect_runtime_state(), before)
            self.window.backend_controller.update.assert_not_called()
            self.window.backend_controller.start.assert_not_called()
            self.window.backend_controller.stop.assert_not_called()

    def test_missing_device_is_named_without_claiming_active_playback(self):
        set_language("ko_KR")
        self.window._set_combo_device_if_present(self.window.audio_output_combo, 999, "Missing output", "WASAPI")
        self.window._update_footer_route()
        tooltip = self.window.footer_mode_switch.output_button.toolTip()
        self.assertIn("미검출: Missing output", tooltip)
        self.assertIn("WASAPI", tooltip)
        self.assertIn("선택 장치:", tooltip)

    def test_unselected_devices_and_three_languages(self):
        for language, selected in (("ko_KR", "선택 장치:"), ("en_US", "Selected device:"), ("ja_JP", "選択デバイス:")):
            set_language(language)
            self.window.audio_monitor_combo.setCurrentIndex(0)
            self.window._update_footer_route()
            self.assertIn(selected, self.window.footer_mode_switch.monitor_button.toolTip())

    def test_footer_spacing_fit_and_digit_stability(self):
        self.window.show()
        self.app.processEvents()
        self.window._on_processing_status_changed("running", "", True)
        for language in ("ko_KR", "ja_JP", "en_US"):
            set_language(language)
            retranslate_tree(self.window)
            for width in (980, 1180, 1440):
                self.window.resize(width, 900)
                self.app.processEvents()
                zones = [self.window.footer_left_zone, self.window.footer_control_group, self.window.footer_metrics_group]
                footer = self.window.footer_frame
                for zone in zones:
                    if not zone.isHidden():
                        self.assertTrue(footer.rect().contains(zone.geometry()))
                self.assertAlmostEqual(zones[1].x() + zones[1].width() / 2, footer.width() / 2, delta=0.5)
                self.assertFalse(self.window.footer_avatar.isHidden())
                self.assertGreaterEqual(zones[1].x() - (zones[0].x() + zones[0].width()), 16)
                self.assertGreaterEqual(zones[2].x() - (zones[1].x() + zones[1].width()), 16)
                right_space = footer.width() - zones[2].x() - zones[2].width()
                left_space = zones[2].x() - zones[1].x() - zones[1].width()
                self.assertLessEqual(abs(left_space - right_space), 1)
                labels = (self.window.footer_inference_label, self.window.footer_io_delay_label, self.window.footer_delay_label)
                positions = [label.geometry() for label in labels]
                for left, right in zip(labels, labels[1:]):
                    self.assertEqual(right.x() - left.x() - left.width(), 4)
                for value in (9, 99, 999, 9999, 10000, -1):
                    self.window._on_backend_metrics(max(0, value), 0, 0, value)
                    self.window._on_latency_details(value, value)
                    self.app.processEvents()
                    self.assertEqual([label.geometry() for label in labels], positions)
                if not zones[0].isHidden():
                    self.assertGreaterEqual(self.window.footer_track_widget.width(), 0)


class TrayPreferenceTests(unittest.TestCase):
    setUp = integration.TrayTests.setUp

    def test_old_settings_default_to_hide_on_close(self):
        self.assertTrue(self.window.close_to_tray)
        self.assertTrue(self.controller.close_to_tray_action.isChecked())
        self.assertFalse(self.window.close())
        self.backend.shutdown.assert_not_called()

    def test_disable_only_saves_and_next_close_exits(self):
        before = self.window._collect_runtime_state()
        with patch.object(self.app, "quit") as quit_app:
            self.controller.close_to_tray_action.trigger()
            quit_app.assert_not_called()
        self.assertFalse(self.window.close_to_tray)
        self.assertFalse(self.controller.close_to_tray_action.isChecked())
        self.assertTrue(self.window.isVisible())
        self.backend.shutdown.assert_not_called()
        self.backend.update.assert_not_called()
        self.backend.start.assert_not_called()
        self.backend.stop.assert_not_called()
        self.assertEqual(self.window._collect_runtime_state(), before)
        saved = json.loads(fixtures.main_window.UI_STATE_PATH.read_text(encoding="utf-8"))
        self.assertIs(saved["close_to_tray"], False)
        self.assertTrue(self.window.close())
        self.backend.shutdown.assert_called_once()
        self.assertTrue(self.app.quitOnLastWindowClosed())
        restarted = self.fixture.create_window()
        self.assertFalse(restarted.close_to_tray)
        with patch.object(integration.desktop, "QSystemTrayIcon", self.tray_class):
            controller = integration.desktop.TrayController(restarted)
            self.addCleanup(controller.shutdown)
            restarted.show()
            restarted.backend_controller.reset_mock()
            self.assertTrue(restarted.close())
            restarted.backend_controller.shutdown.assert_called_once()

    def test_disable_while_hidden_preserves_conversion_until_close(self):
        self.window.is_converting = True
        self.backend.is_running = True
        self.assertFalse(self.window.close())
        before = self.window._collect_runtime_state()
        with patch.object(self.app, "quit") as quit_app:
            self.controller.close_to_tray_action.trigger()
            quit_app.assert_not_called()
        self.assertFalse(self.window.isVisible())
        self.assertTrue(self.window.is_converting)
        self.assertFalse(self.window.close_to_tray)
        self.assertEqual(self.window._collect_runtime_state(), before)
        self.backend.shutdown.assert_not_called()
        self.backend.update.assert_not_called()
        self.backend.start.assert_not_called()
        self.backend.stop.assert_not_called()
        self.controller.restore()
        self.assertTrue(self.window.isVisible())
        self.assertTrue(self.window.is_converting)
        self.assertTrue(self.window.close())
        self.backend.shutdown.assert_called_once()

    def test_enable_is_persistent_and_does_not_stop_or_reconfigure_audio(self):
        self.window.close_to_tray = False
        self.controller.retranslate()
        before = self.window._collect_runtime_state()
        with patch.object(self.app, "quit") as quit_app:
            self.controller.close_to_tray_action.trigger()
            quit_app.assert_not_called()
        self.assertTrue(self.window.close_to_tray)
        self.assertTrue(self.fixture.create_window().close_to_tray)
        self.assertEqual(self.window._collect_runtime_state(), before)
        self.backend.shutdown.assert_not_called()
        self.backend.update.assert_not_called()
        self.backend.stop.assert_not_called()
        self.backend.start.assert_not_called()

    def test_failed_save_preserves_preference_file_and_running_app(self):
        path = fixtures.main_window.UI_STATE_PATH
        before = path.read_bytes()
        with patch.object(fixtures.main_window, "_atomic_write_json", side_effect=OSError("disk unavailable")), \
                patch.object(fixtures.main_window, "AppMessageDialog") as dialog, \
                patch.object(self.app, "quit") as quit_app:
            self.controller.close_to_tray_action.trigger()
            quit_app.assert_not_called()
            dialog.assert_called_once()
        self.assertEqual(path.read_bytes(), before)
        self.assertTrue(self.window.close_to_tray)
        self.assertTrue(self.controller.close_to_tray_action.isChecked())
        self.backend.shutdown.assert_not_called()
        self.backend.update.assert_not_called()

    def test_preference_is_not_model_setting_or_backend_parameter(self):
        self.window.set_close_to_tray(False)
        self.assertNotIn("close_to_tray", self.window._collect_runtime_state())
        self.fixture.save()
        self.window.select_preset("b")
        self.window.select_preset("a")
        self.assertFalse(self.window.close_to_tray)
        presets = json.loads(fixtures.main_window.PRESETS_PATH.read_text(encoding="utf-8"))
        self.assertNotIn("close_to_tray", json.dumps(presets))
        self.window._save_ui_state()
        self.assertFalse(self.fixture.create_window().close_to_tray)

    def test_tray_option_is_translated_and_menu_refresh_does_not_save(self):
        for language, text in (("ko_KR", "닫을 때 트레이로 최소화"),
                               ("ja_JP", "閉じるときにトレイに最小化"),
                               ("en_US", "Minimize to tray on close")):
            set_language(language)
            with patch.object(self.window, "_save_ui_state") as save:
                self.controller.menu.aboutToShow.emit()
                save.assert_not_called()
            self.assertEqual(self.controller.close_to_tray_action.text(), text)


if __name__ == "__main__":
    unittest.main()
