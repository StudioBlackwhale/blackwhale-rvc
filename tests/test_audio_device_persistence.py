import json
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import test_model_settings as fixtures
import test_output_fanout as fanout
import main_window
import realtime_backend as backend
from rvc_ui_layout_prototype.device_selection import match_device
from model_settings import snapshot
from ui_i18n import set_language


HOSTS = [{"index": 0, "name": "MME"}, {"index": 1, "name": "Windows WASAPI"}]


def device(index, name, host=1, direction="output"):
    return {"index": index, "name": name, "hostapi": host,
            "max_input_channels": int(direction == "input"),
            "max_output_channels": 2 * int(direction == "output")}


def inventory():
    return [device(0, "Headphones", 0), device(1, "Mic", direction="input"),
            device(2, "Cable"), device(3, "Headphones")]


class DeviceMatchTests(unittest.TestCase):
    def test_stale_index_cannot_override_name(self):
        choices = [{"name": "Wrong", "index": 1}, {"name": "Wanted", "index": 2}]
        self.assertEqual(match_device(choices, "Wanted", 1)["index"], 2)

    def test_same_name_on_wrong_host_is_not_an_index_match(self):
        choices = [{"name": "Headphones", "index": 1, "hostapi_name": "MME"},
                   {"name": "Headphones", "index": 2, "hostapi_name": "Windows WASAPI"}]
        self.assertEqual(match_device(choices, "Headphones", 1, "Windows WASAPI")["index"], 2)
        self.assertIsNone(match_device(choices[:1], "Headphones", 1, "Windows WASAPI"))

    def test_ambiguous_names_without_matching_hint_are_not_guessed(self):
        choices = [{"name": "Same", "index": 1}, {"name": "Same", "index": 2}]
        self.assertIsNone(match_device(choices, "Same", 9))
        self.assertEqual(match_device(choices, "Same", 2)["index"], 2)

    def test_missing_and_similar_names_are_not_fallbacks(self):
        choices = [{"name": "Cable 16ch", "index": 1},
                   {"name": "Cable", "index": None, "missing": True}]
        self.assertIsNone(match_device(choices, "Cable", 1))
        self.assertIsNone(match_device(choices, "", 1))

    def test_invalid_index_still_allows_unique_identity(self):
        for index in (None, "broken", [], "9"):
            self.assertEqual(match_device([{"name": "Mic", "index": 2}], "Mic", index)["index"], 2)


class DevicePersistenceUiTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, "ja_JP")
        self.hosts = deepcopy(HOSTS)
        self.devices = inventory()
        patcher = patch.object(main_window.MainWindow, "_load_audio_device_data",
                               lambda window: (deepcopy(self.hosts), deepcopy(self.devices)))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.saved = {"preset_id": "a", "audio_host": "Windows WASAPI",
                      "audio_input": "Mic", "audio_input_index": 1,
                      "audio_output": "Cable", "audio_output_index": 2,
                      "audio_monitor": "Headphones", "audio_monitor_index": 3,
                      "audio_monitor_host": "Windows WASAPI",
                      "output_enabled": True, "monitor_enabled": True}

    def open_saved(self):
        main_window.UI_STATE_PATH.write_text(json.dumps(self.saved), encoding="utf-8")
        return self.fixture.create_window()

    def state(self, window):
        return window._collect_runtime_state()

    def reorder(self):
        self.devices = [device(1, "Wrong mic", direction="input"), device(2, "Wrong speaker"),
                        device(3, "Headphones", 0), device(6, "Mic", direction="input"),
                        device(7, "Cable"), device(8, "Headphones")]

    def test_restart_resolves_all_routes_by_name_and_host_after_reorder(self):
        window = self.open_saved()
        window._save_ui_state()
        self.reorder()
        restarted = self.fixture.create_window()
        state = self.state(restarted)
        for route, name, index in (("input", "Mic", 6), ("output", "Cable", 7),
                                   ("monitor", "Headphones", 8)):
            self.assertEqual(state["audio_" + route], name)
            self.assertEqual(state["audio_" + route + "_index"], index)
        self.assertEqual(state["audio_monitor_host"], "Windows WASAPI")

    def test_long_device_labels_keep_routing_and_full_tip(self):
        from PySide6.QtCore import QEvent, QPoint, Qt
        from PySide6.QtGui import QHelpEvent
        from PySide6.QtWidgets import QStyleOptionComboBox
        import ui_i18n
        name = "Blackwhale 16ch " + "Long USB Audio Controller " * 4 + "Line Out"
        self.devices = [device(2, name), device(3, name), device(1, name, direction="input")]
        self.saved.update(audio_output=name, audio_output_index=2, audio_input=name,
                          audio_monitor="Missing " + name)
        window = self.open_saved()
        for combo in (window.audio_input_combo, window.audio_output_combo, window.audio_monitor_combo):
            combo.setFixedWidth(220)
            original = combo.currentText()
            data = combo.currentData()
            self.assertIn(name, original)
            self.assertIn(name, combo.itemData(combo.currentIndex(), Qt.ToolTipRole))
            option = QStyleOptionComboBox()
            combo.initStyleOption(option)
            self.assertIn("…", option.currentText)
            self.assertTrue(option.currentText.endswith(original[-4:]))
            if combo is window.audio_output_combo:
                self.assertIn("[#2]", option.currentText)
            tip = combo.toolTip()
            with patch.object(ui_i18n, "wrapped_tooltip", return_value="tip") as render, \
                    patch.object(ui_i18n.QToolTip, "showText") as display:
                event = QHelpEvent(QEvent.ToolTip, QPoint(30, 10), QPoint(50, 50))
                self.assertTrue(ui_i18n.TooltipWrapper().eventFilter(combo, event))
                display.assert_called_once()
                self.assertEqual(render.call_args.args[0], original + "\n" + tip)
            self.assertEqual(combo.toolTip(), tip)
            self.assertEqual(combo.currentText(), original)
            self.assertEqual(combo.currentData(), data)
            combo.setFixedWidth(1800)
            self.assertEqual(combo.hover_description(), tip)

    def test_missing_route_keeps_device_name_when_the_host_is_already_visible(self):
        from PySide6.QtWidgets import QStyleOptionComboBox
        self.saved["audio_output"] = "Blackwhale 16ch"
        window = self.open_saved()
        combo = window.audio_output_combo
        combo.setFixedWidth(270)
        display = QStyleOptionComboBox()
        combo.initStyleOption(display)
        self.assertIn("Blackwhale 16ch", display.currentText)
        self.assertIn("Windows WASAPI", combo.currentText())
        self.assertIn(combo.currentText(), combo.hover_description())

    def test_missing_devices_survive_multiple_saves_and_restarts(self):
        self.devices = [device(1, "Other mic", direction="input"), device(2, "Other speaker")]
        window = self.open_saved()
        for _ in range(3):
            state = self.state(window)
            for route in ("input", "output", "monitor"):
                self.assertEqual(state["audio_" + route], self.saved["audio_" + route])
                self.assertIsNone(state["audio_" + route + "_index"])
                self.assertTrue(getattr(window, "audio_" + route + "_combo").currentData()["missing"])
            window._save_ui_state()
            window = self.fixture.create_window()

    def test_disconnected_devices_restore_after_return_at_new_indexes(self):
        self.devices = []
        window = self.open_saved()
        window._save_ui_state()
        self.reorder()
        restarted = self.fixture.create_window()
        self.assertEqual(self.state(restarted)["audio_input_index"], 6)
        self.assertEqual(self.state(restarted)["audio_output_index"], 7)
        self.assertEqual(self.state(restarted)["audio_monitor_index"], 8)

    def test_refresh_updates_input_output_monitor_and_host_indexes(self):
        window = self.open_saved()
        self.reorder()
        self.hosts = [{"index": 8, "name": "Windows WASAPI"}, {"index": 5, "name": "MME"}]
        for item in self.devices:
            item["hostapi"] = 8 if item["hostapi"] == 1 else 5
        window.refresh_monitor_devices()
        state = self.state(window)
        self.assertEqual(state["audio_host"], "Windows WASAPI")
        self.assertEqual([state["audio_" + key + "_index"] for key in ("input", "output", "monitor")], [6, 7, 8])

    def test_refresh_remembers_missing_routes_then_restores_them(self):
        window = self.open_saved()
        self.devices = []
        window.refresh_monitor_devices()
        self.assertEqual(self.state(window)["audio_input"], "Mic")
        self.assertIsNone(self.state(window)["audio_input_index"])
        self.reorder()
        window.refresh_monitor_devices()
        self.assertEqual(self.state(window)["audio_input_index"], 6)
        self.assertEqual(self.state(window)["audio_monitor_index"], 8)

    def test_monitor_does_not_fall_back_to_same_name_on_other_host(self):
        self.devices = [item for item in self.devices if item["index"] != 3]
        window = self.open_saved()
        self.assertEqual(self.state(window)["audio_monitor_host"], "Windows WASAPI")
        self.assertIsNone(self.state(window)["audio_monitor_index"])

    def test_legacy_monitor_host_is_migrated_from_valid_identity(self):
        del self.saved["audio_monitor_host"]
        self.saved["audio_monitor_index"] = 0
        window = self.open_saved()
        self.assertEqual(self.state(window)["audio_monitor_host"], "MME")
        window._save_ui_state()
        self.assertEqual(json.loads(main_window.UI_STATE_PATH.read_text())["audio_monitor_host"], "MME")

    def test_legacy_stale_monitor_index_uses_main_host_for_duplicate_names(self):
        del self.saved["audio_monitor_host"]
        self.saved["audio_monitor_index"] = 99
        window = self.open_saved()
        self.assertEqual(self.state(window)["audio_monitor_index"], 3)
        self.assertEqual(self.state(window)["audio_monitor_host"], "Windows WASAPI")

    def test_missing_host_does_not_select_first_available_host(self):
        self.saved["audio_host"] = "ASIO"
        window = self.open_saved()
        state = self.state(window)
        self.assertEqual(state["audio_host"], "ASIO")
        self.assertIsNone(state["audio_input_index"])
        self.assertIsNone(state["audio_output_index"])
        window._save_ui_state()
        restarted = self.fixture.create_window()
        self.assertEqual(self.state(restarted)["audio_host"], "ASIO")

    def test_model_save_and_switch_preserve_missing_global_routes(self):
        self.devices = []
        window = self.open_saved()
        window.save_settings_button.click()
        expected = self.state(window)
        window.select_preset("b")
        window.select_preset("a")
        for key in ("audio_host", "audio_input", "audio_output", "audio_monitor", "audio_monitor_host"):
            self.assertEqual(self.state(window)[key], expected[key])
            self.assertNotIn(key, window._selected_preset()["settings"]["values"])

    def test_explicit_device_selection_replaces_only_that_preference(self):
        self.devices.append(device(6, "New cable"))
        window = self.open_saved()
        before = self.state(window)
        combo = window.audio_output_combo
        combo.setCurrentIndex(combo.findText("New cable"))
        combo.activated.emit(combo.currentIndex())
        restarted = self.fixture.create_window()
        after = self.state(restarted)
        self.assertEqual(after["audio_output"], "New cable")
        for key in ("audio_input", "audio_monitor", "audio_monitor_host"):
            self.assertEqual(after[key], before[key])
        self.assertEqual(snapshot(after), snapshot(before))

    def test_explicit_monitor_unselection_clears_remembered_device(self):
        self.devices = []
        window = self.open_saved()
        combo = window.audio_monitor_combo
        unselected = next(i for i in range(combo.count()) if combo.itemData(i) == {})
        combo.setCurrentIndex(unselected)
        combo.activated.emit(unselected)
        restarted = self.fixture.create_window()
        self.assertEqual(self.state(restarted)["audio_monitor"], "")
        self.assertEqual(self.state(restarted)["audio_monitor_host"], "")

    def test_disabled_monitor_keeps_device_through_missing_restart(self):
        self.saved["monitor_enabled"] = False
        self.devices = []
        window = self.open_saved()
        window._save_ui_state()
        self.devices = inventory()
        restarted = self.fixture.create_window()
        self.assertFalse(self.state(restarted)["monitor_enabled"])
        self.assertEqual(self.state(restarted)["audio_monitor_index"], 3)

    def test_missing_label_retranslates_without_changing_saved_names_or_dispatching(self):
        self.devices = []
        window = self.open_saved()
        controller = window.backend_controller
        controller.is_running = True
        controller.reset_mock()
        window.language_combo.setCurrentIndex(1)
        self.assertIn("미검출", window.audio_input_combo.currentText())
        self.assertEqual(self.state(window)["audio_input"], "Mic")
        window.language_combo.setCurrentIndex(0)
        self.assertIn("未検出", window.audio_input_combo.currentText())
        self.assertEqual(self.state(window)["audio_monitor"], "Headphones")
        controller.update.assert_not_called()

    def test_duplicate_labels_do_not_become_device_names_on_refresh(self):
        self.devices.append(device(7, "Cable"))
        window = self.open_saved()
        self.assertEqual(self.state(window)["audio_output_index"], 2)
        window.refresh_monitor_devices()
        self.assertEqual(self.state(window)["audio_output"], "Cable")
        self.assertEqual(self.state(window)["audio_output_index"], 2)


class DeviceBackendTests(unittest.TestCase):
    def setUp(self):
        self.audio = MagicMock()
        self.audio.default = SimpleNamespace(device=[-1, -1])
        self.audio.query_hostapis.return_value = [{"name": "MME"}, {"name": "Windows WASAPI"}]
        self.audio.query_devices.return_value = [device(0, "Wrong mic", direction="input"),
            device(1, "Wrong cable"), device(2, "Mic", direction="input"), device(3, "Cable"),
            device(4, "Mic", host=0, direction="input"), device(5, "Cable", host=0)]
        patcher = patch.object(backend, "sd", self.audio)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.engine = backend.HeadlessRealtimeEngine()
        self.engine.update_devices("Windows WASAPI")

    def test_stale_indexes_are_resolved_after_backend_reenumeration(self):
        self.engine.set_devices("Mic", "Cable", 0, 1)
        self.assertEqual(self.audio.default.device, [2, 3])

    def test_missing_named_route_never_changes_audio_defaults(self):
        for input_name, output_name in (("Missing", "Cable"), ("Mic", "Missing")):
            with self.subTest(input_name=input_name, output_name=output_name):
                with self.assertRaises(backend.BackendError):
                    self.engine.set_devices(input_name, output_name, 0, 1)
                self.assertEqual(self.audio.default.device, [-1, -1])

    def test_similar_output_names_are_not_substituted(self):
        with self.assertRaises(backend.BackendError):
            self.engine.set_devices("Mic", "Cable 16ch")
        self.assertEqual(self.audio.default.device, [-1, -1])

    def test_host_and_channel_direction_are_validated(self):
        self.engine.set_devices("Mic", "Cable", 4, 5)
        self.assertEqual(self.audio.default.device, [2, 3])
        with self.assertRaises(backend.BackendError):
            self.engine.set_devices("Cable", "Mic", 3, 2)

    def test_missing_host_never_falls_back_to_mme(self):
        with self.assertRaises(backend.BackendError):
            self.engine.update_devices("ASIO")
        self.assertEqual(self.audio.default.device, [-1, -1])

    def test_asio_same_device_contract_is_preserved(self):
        self.audio.query_hostapis.return_value = [{"name": "ASIO"}]
        self.audio.query_devices.return_value = [
            dict(name="Duplex", hostapi=0, max_input_channels=2, max_output_channels=2),
            dict(name="Other", hostapi=0, max_input_channels=2, max_output_channels=2)]
        self.engine.update_devices("ASIO")
        self.engine.set_devices("Duplex", "Duplex", 1, 1)
        self.assertEqual(self.audio.default.device, [0, 0])
        with self.assertRaises(backend.BackendError):
            self.engine.set_devices("Duplex", "Other", 0, 1)


class MonitorHostTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fanout.FanoutTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.engine, self.audio, self.settings = self.fixture.engine, self.fixture.audio, self.fixture.settings
        self.audio.query_hostapis = lambda: [{"name": "MME"}, {"name": "Windows WASAPI"}]
        self.audio.devices = [device(0, "Main"), device(1, "Headphones", 0), device(2, "Headphones")]
        self.settings.audio_monitor_host = "Windows WASAPI"

    def test_monitor_resolves_same_name_on_saved_host_not_stale_index(self):
        self.engine.sync_monitor()
        self.assertEqual(self.audio.streams[0].kwargs["device"], 2)
        self.assertIs(self.engine.stream, self.fixture.main)

    def test_missing_monitor_host_does_not_open_other_host(self):
        self.audio.devices.pop()
        self.engine.sync_monitor()
        self.assertEqual(self.audio.streams, [])
        self.assertTrue(self.engine.monitor_error)
        self.assertTrue(self.fixture.main.active)
        self.assertEqual(self.settings.audio_monitor, "Headphones")
        self.assertEqual(self.settings.audio_monitor_host, "Windows WASAPI")

    def test_monitor_host_survives_settings_roundtrip(self):
        state = backend._settings_to_state(self.settings)
        restored = backend.RealtimeSettings.from_state(state)
        self.assertEqual(restored.audio_monitor_host, "Windows WASAPI")
        self.assertFalse(backend._settings_need_restart(self.settings, restored))


if __name__ == "__main__":
    unittest.main()
