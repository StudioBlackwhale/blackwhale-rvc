import json
import os
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "rvc_ui_layout_prototype"))
sys.path.insert(0, str(ROOT))

import shiboken6
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication
import main_window
from model_settings import SETTINGS_VERSION, encode_settings, restore_settings, snapshot
from widgets import LinkedSliderRow


class ModelSettingsCodecTests(unittest.TestCase):
    def setUp(self):
        self.defaults = {
            "parameters": {"pitch": 0, "index": 0.3}, "algorithm": "rmvpe",
            "dpdfnet_enabled": False, "adaptive_f0_center_strength": 1.0,
            "adaptive_f0_target_profile": "",
        }

    def test_snapshot_excludes_global_state_and_owns_nested_values(self):
        state = dict(self.defaults, audio_input="mic", output_mode="monitor", converting=True)
        saved = encode_settings(state)
        self.assertEqual(saved["values"], self.defaults)
        state["parameters"]["pitch"] = 12
        self.assertEqual(saved["values"]["parameters"]["pitch"], 0)

    def test_invalid_envelopes_fall_back_without_mutating_defaults(self):
        for saved in (None, [], {}, {"version": 999, "values": {}},
                      {"version": True, "values": {}}, {"version": 1, "values": []}):
            with self.subTest(saved=saved):
                restored = restore_settings(saved, self.defaults)
                self.assertEqual(restored, self.defaults)
                restored["parameters"]["pitch"] = 12
                self.assertEqual(self.defaults["parameters"]["pitch"], 0)

    def test_corrupt_fields_fall_back_individually(self):
        restored = restore_settings({"version": 1, "values": {
            "parameters": {"pitch": float("nan"), "index": 0.7, "unknown": 1},
            "algorithm": "invalid", "dpdfnet_enabled": "false",
            "adaptive_f0_center_strength": float("inf"),
            "adaptive_f0_target_profile": [], "audio_input": "wrong",
        }}, self.defaults)
        expected = deepcopy(self.defaults)
        expected["parameters"]["index"] = 0.7
        self.assertEqual(restored, expected)


class ModelSettingsUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)
        for name in ("PRESETS_PATH", "UI_STATE_PATH", "LEGACY_PRESETS_PATH", "LEGACY_UI_STATE_PATH"):
            patcher = patch.object(main_window, name, self.root / (name + ".json"))
            patcher.start()
            self.addCleanup(patcher.stop)
        # Bundled samples are covered by test_sample_models; other UI tests see none.
        import sample_models
        samples_patch = patch.object(sample_models, "SAMPLES_DIR", self.root / "no-samples")
        samples_patch.start()
        self.addCleanup(samples_patch.stop)
        self.presets = [
            {"id": "a", "name": "A", "model_path": "a.pth", "index_path": "a.index", "extra": "keep"},
            {"id": "b", "name": "B", "model_path": "b.pth", "index_path": "b.index"},
        ]
        # These fixtures represent models WITH an available index.
        for preset in self.presets:
            index = self.root / preset["index_path"]
            index.touch()
            preset["index_path"] = str(index)
        main_window.PRESETS_PATH.write_text(json.dumps(self.presets), encoding="utf-8")
        main_window.UI_STATE_PATH.write_text('{"preset_id": "a", "output_mode": "raw", "audio_host": "MME", "audio_input": "Test mic", "audio_output": "Test speaker"}', encoding="utf-8")
        controller_patch = patch.object(main_window, "RealtimeBackendController")
        self.factory = controller_patch.start()
        self.addCleanup(controller_patch.stop)
        self.factory.side_effect = lambda *args: MagicMock(
            is_running=False, is_starting=False, is_preloading=False,
        )
        device_patch = patch.object(main_window.MainWindow, "_load_audio_device_data", lambda self: (
            [{"name": "MME", "index": 0}], [
                {"name": "Test mic", "index": 0, "hostapi": 0, "max_input_channels": 1, "max_output_channels": 0},
                {"name": "Test speaker", "index": 1, "hostapi": 0, "max_input_channels": 0, "max_output_channels": 2},
            ],
        ))
        device_patch.start()
        self.addCleanup(device_patch.stop)
        self.windows = []
        self.addCleanup(self.destroy_windows)
        self.window = self.create_window()

    def create_window(self):
        window = main_window.MainWindow()
        self.windows.append(window)
        return window

    def destroy_windows(self):
        for window in self.windows:
            if not shiboken6.isValid(window):
                continue
            self.app.removeEventFilter(window)
            # Preflight and conversion threads must stop before Qt destroys their owner.
            if not getattr(window, "_file_shutting_down", False):
                window.shutdown_file_conversion()
            window.deleteLater()
        # Tests run without app.exec(). Flush deferred windows and detached cards.
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def general_row(self, window=None):
        # The gate lives with input devices now; locate pitch by identity, not position.
        return next(row for row in (window or self.window)._model_slider_rows() if row.title == "ピッチ")

    def save(self):
        self.window.save_settings_button.click()

    def test_clicks_and_rollback_keep_the_same_cards_and_update_the_highlight(self):
        from PySide6.QtCore import Qt, QCoreApplication, QEvent
        from PySide6.QtTest import QTest
        window = self.window
        layout = window.preset_layout
        cards = [layout.itemAt(i).widget() for i in range(layout.count())]
        self.assertEqual([card.preset_id for card in cards], ["a", "b"])

        def check(expected):
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            self.assertEqual(window.selected_preset_id, expected)
            for i, card in enumerate(cards):
                self.assertIs(layout.itemAt(i).widget(), card)
                selected = card.preset_id == expected
                self.assertEqual(card.avatar_widget.selected, selected)
                for widget in (card, card.avatar_widget, card.name_label):
                    self.assertEqual(widget.property("presetSelected"), selected)

        for card in (cards[1], cards[0], cards[1]):
            QTest.mouseClick(card, Qt.LeftButton)
            check(card.preset_id)
        window._confirmed_preset_id = "a"
        window._restore_confirmed_selection()
        check("a")
        window.clear_selected_preset()
        check(None)

    def test_added_preset_gets_a_new_selected_card(self):
        with patch.object(main_window, "ModelPresetDialog") as dialog:
            dialog.return_value.exec.return_value = True
            dialog.return_value.data.return_value = dict(name="C", model_path="c.pth",
                                                       index_path="", icon_path="")
            self.window.open_add_model_dialog()
        layout = self.window.preset_layout
        self.assertEqual(layout.count(), 3)
        added = layout.itemAt(2).widget()
        self.assertEqual(added.preset_id, self.window.selected_preset_id)
        self.assertTrue(added.avatar_widget.selected)

    def test_two_models_restore_independent_snapshots(self):
        row = self.general_row()
        row.set_value(5)
        self.window.algorithm_radios["fcpe"].setChecked(True)
        self.window.vocoder_check.setChecked(True)
        self.save()
        a = snapshot(self.window._collect_runtime_state())
        self.window.select_preset("b")
        row.set_value(-7)
        self.window.algorithm_radios["pm"].setChecked(True)
        self.save()
        b = snapshot(self.window._collect_runtime_state())
        self.window.select_preset("a")
        self.assertEqual(snapshot(self.window._collect_runtime_state()), a)
        self.window.select_preset("b")
        self.assertEqual(snapshot(self.window._collect_runtime_state()), b)

    def index_row(self):
        return next(r for r in self.window.findChildren(LinkedSliderRow) if r.title == "Index使用率")

    def test_indexless_model_locks_zero_and_indexed_model_restores_value(self):
        row = self.index_row()
        row.value_box.setValue(0.65)
        self.save()
        self.window.presets[1]["index_path"] = ""
        self.window.presets[1]["settings"] = {"version": 1, "values": {
            "parameters": {"Index使用率": 0.8}}}
        self.window.select_preset("b")
        self.assertFalse(row.isEnabled())
        self.assertEqual(row.slider.value(), 0)
        self.assertEqual(row.value_box.value(), 0.0)
        self.assertEqual(self.window.runtime_state["parameters"]["Index使用率"], 0.0)
        self.window.select_preset("a")
        self.assertTrue(row.isEnabled())
        self.assertEqual(row.value_box.value(), 0.65)

    def test_deleted_index_requires_relink_or_an_explicit_zero_rate(self):
        from realtime_backend import BackendError, RealtimeSettings

        model = self.root / "a.pth"
        model.touch()
        preset = self.window.presets[0]
        preset["model_path"] = str(model)
        index = Path(preset["index_path"])
        row = self.index_row()
        row.value_box.setValue(.65)
        valid = RealtimeSettings.from_state(self.window._collect_runtime_state())
        self.assertEqual((valid.index_path, valid.index_rate), (str(index), .65))

        index.unlink()
        state = self.window._collect_runtime_state()
        self.assertEqual(state["parameters"]["Index使用率"], .65)
        self.assertEqual(state["index_path"], str(index))
        self.assertTrue(row.isEnabled())
        with self.assertRaisesRegex(BackendError, "Indexファイル"):
            RealtimeSettings.from_state(state)

        row.value_box.setValue(0.0)
        disabled = RealtimeSettings.from_state(self.window._collect_runtime_state())
        self.assertEqual((disabled.index_path, disabled.index_rate), ("", 0.0))
        self.assertEqual(preset["index_path"], str(index))

    def test_first_indexless_model_does_not_erase_indexed_factory_default(self):
        self.presets[0]["index_path"] = ""
        main_window.PRESETS_PATH.write_text(json.dumps(self.presets), encoding="utf-8")
        # Keep a nonzero startup fallback so this still detects accidental zeroing
        # even when the release factory Index rate itself is zero.
        state = json.loads(main_window.UI_STATE_PATH.read_text(encoding="utf-8"))
        state["parameters"] = {"Index使用率": 0.3}
        main_window.UI_STATE_PATH.write_text(json.dumps(state), encoding="utf-8")
        window = self.create_window()
        self.assertEqual(window._collect_runtime_state()["parameters"]["Index使用率"], 0.0)
        window.select_preset("b")
        self.assertEqual(window._collect_runtime_state()["parameters"]["Index使用率"], 0.3)

    def test_failed_switch_restores_confirmed_selection_without_loading(self):
        from types import SimpleNamespace
        controller = self.window.backend_controller
        controller.engine.settings = SimpleNamespace(model_path="a.pth")
        self.window._on_backend_started()
        self.window.select_preset("b")
        controller.reset_mock()
        self.window._on_backend_error("test load failure")
        self.assertEqual(self.window.selected_preset_id, "a")
        self.assertEqual(self.window.runtime_state["model_path"], "a.pth")
        controller.start.assert_not_called()
        controller.preload.assert_not_called()
        controller.update.assert_not_called()

    def test_synchronous_rejection_does_not_reload_rolled_back_selection(self):
        from types import SimpleNamespace
        controller = self.window.backend_controller
        controller.engine.settings = SimpleNamespace(model_path="a.pth")
        self.window._on_backend_started()
        controller.is_running = True
        controller.update.side_effect = lambda state: self.window._on_backend_error("invalid model")
        controller.reset_mock()
        self.window.select_preset("b")
        self.assertEqual(self.window.selected_preset_id, "a")
        controller.preload.assert_not_called()

    def test_failed_preload_restores_selection_and_success_advances_confirmation(self):
        from types import SimpleNamespace
        controller = self.window.backend_controller
        controller.engine.settings = SimpleNamespace(model_path="a.pth")
        self.window._on_backend_preloaded()
        self.window.select_preset("b")
        self.window._on_backend_preload_error("failed")
        self.assertEqual(self.window.selected_preset_id, "a")
        self.window.select_preset("b")
        controller.engine.settings = SimpleNamespace(model_path="b.pth")
        self.window._on_backend_preloaded()
        self.window.select_preset("a")
        self.window._on_backend_error("failed")
        self.assertEqual(self.window.selected_preset_id, "b")

    def test_rollback_prefers_actual_running_model_over_queued_confirmation(self):
        from types import SimpleNamespace
        controller = self.window.backend_controller
        self.window._confirmed_preset_id = "a"
        controller.is_running = True
        controller.engine.settings = SimpleNamespace(model_path="b.pth")
        self.window._on_backend_error("invalid newer selection")
        self.assertEqual(self.window.selected_preset_id, "b")

    def test_idle_deselection_is_not_undone_by_start_error(self):
        self.window._confirmed_preset_id = "a"
        self.window.clear_selected_preset()
        self.window._on_backend_error("モデルを選んでください")
        self.assertIsNone(self.window.selected_preset_id)

    def test_restore_discards_unsaved_edits(self):
        row = self.general_row()
        row.set_value(3)
        self.save()
        row.set_value(12)
        self.window.restore_settings_button.click()
        self.assertEqual(row.value_box.value(), 3)

    def test_restore_is_exact_for_adjacent_decimal_slider_values(self):
        row = next(row for row in self.window._model_slider_rows() if row.title == "Index使用率")
        row.value_box.setValue(0.20)
        self.save()
        row.value_box.setValue(0.21)
        self.window.restore_settings_button.click()
        self.assertEqual(row.value_box.value(), 0.20)

    def test_saved_settings_win_over_last_session_on_restart(self):
        self.general_row().set_value(-5)
        self.save()
        self.general_row().set_value(8)
        self.window._save_ui_state()
        restarted = self.create_window()
        self.assertEqual(self.general_row(restarted).value_box.value(), -5)
        self.assertFalse(restarted.is_converting)

    def test_unsaved_model_uses_startup_fallback_not_previous_edits(self):
        initial = snapshot(self.window._collect_runtime_state())
        self.general_row().set_value(9)
        self.window.select_preset("b")
        self.assertEqual(snapshot(self.window._collect_runtime_state()), initial)

    def test_global_audio_and_monitor_settings_are_unchanged(self):
        self.save()
        self.window.sample_device_rate_radio.setChecked(True)
        self.window.wasapi_exclusive_check.setChecked(True)
        self.window.on_output_mode_changed("monitor")
        before = self.window._collect_runtime_state()
        self.window.restore_settings_button.click()
        after = self.window._collect_runtime_state()
        for key in ("audio_host", "audio_input", "audio_output", "audio_input_index",
                    "audio_output_index", "sample_rate", "sample_rate_mode",
                    "wasapi_exclusive", "output_mode"):
            self.assertEqual(before[key], after[key], key)

    def test_running_selection_dispatches_only_complete_state_once(self):
        self.window.select_preset("b")
        self.general_row().set_value(-9)
        self.window.dpdfnet_toggle.setChecked(True)
        self.window.output_noise_check.setChecked(True)
        self.window.runtime_state["adaptive_f0_target_profile"] = "b-profile.json"
        self.save()
        self.window.select_preset("a")
        controller = self.window.backend_controller
        controller.is_running = True
        self.window.is_converting = True
        controller.reset_mock()
        self.window.select_preset("b")
        controller.update.assert_called_once()
        state = controller.update.call_args.args[0]
        self.assertEqual(state["model_path"], "b.pth")
        self.assertEqual(state["parameters"][self.general_row().title], -9)
        self.assertTrue(state["dpdfnet_enabled"])
        self.assertTrue(state["output_noise_cancel"])
        self.assertEqual(state["adaptive_f0_target_profile"], "b-profile.json")
        self.assertTrue(state["converting"])
        controller.configure_dpdfnet.assert_not_called()
        controller.stop.assert_not_called()
        controller.start.assert_not_called()

    def test_running_restore_dispatches_once_and_save_dispatches_nothing(self):
        self.save()
        controller = self.window.backend_controller
        controller.is_running = True
        self.window.is_converting = True
        controller.reset_mock()
        self.save()
        controller.update.assert_not_called()
        self.window.restore_settings_button.click()
        controller.update.assert_called_once()
        self.assertTrue(self.window.is_converting)

    def test_failed_save_preserves_disk_and_memory(self):
        self.save()
        before_disk = main_window.PRESETS_PATH.read_bytes()
        before_memory = deepcopy(self.window.presets)
        self.general_row().set_value(1)
        with patch.object(main_window.os, "replace", side_effect=PermissionError("read only")), \
                patch.object(main_window, "AppMessageDialog") as dialog:
            self.save()
            dialog.assert_called_once()
        self.assertEqual(main_window.PRESETS_PATH.read_bytes(), before_disk)
        self.assertEqual(self.window.presets, before_memory)
        self.assertFalse(list(self.root.glob(".*.tmp")))

    def test_save_preserves_metadata_and_other_models(self):
        self.save()
        saved = json.loads(main_window.PRESETS_PATH.read_text(encoding="utf-8"))
        self.assertEqual(saved[1], self.presets[1])
        for key, value in self.presets[0].items():
            self.assertEqual(saved[0][key], value)
        self.assertEqual(saved[0]["settings"]["version"], SETTINGS_VERSION)

    def test_extreme_and_malformed_values_do_not_crash_restoration(self):
        self.window.presets[1]["settings"] = {"version": 1, "values": {
            "parameters": {self.general_row().title: 1e308},
            "algorithm": [], "dpdfnet_enabled": "false",
        }}
        self.window.select_preset("b")
        self.assertEqual(self.general_row().value_box.value(), self.general_row().maximum)
        self.assertFalse(self.window.dpdfnet_toggle.isChecked())

    def test_no_selection_disables_settings_actions(self):
        self.window.clear_selected_preset()
        self.assertFalse(self.window.save_settings_button.isEnabled())
        self.assertFalse(self.window.restore_settings_button.isEnabled())

    def test_legacy_presets_migrate_without_losing_metadata(self):
        main_window.PRESETS_PATH.unlink()
        main_window.LEGACY_PRESETS_PATH.write_text(json.dumps(self.presets), encoding="utf-8")
        migrated = self.create_window()
        self.assertEqual(migrated.presets, self.presets)
        self.assertEqual(json.loads(main_window.PRESETS_PATH.read_text()), self.presets)


if __name__ == "__main__":
    unittest.main()
