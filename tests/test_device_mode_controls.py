"""Device-specific UI changes with a simulated controller and synthetic files."""
from copy import deepcopy
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_file_mode as fixtures
from configs import compute_backend as cb
from file_conversion import MISSING_INDEX
from ui_i18n import tr


class DeviceModeControls(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {cb.ENV_BACKEND: cb.WINDOWS_ML, cb.ENV_BLOCKED: ""}))
        self.enterContext(patch("tts_bridge.bundled_chatterbox", return_value=True))
        fixtures.FileModeWindowTests.setUp(self)

    def _running(self):
        self.controller.engine.settings = SimpleNamespace(model_path=str(self.model), f0method="rmvpe")
        self.window._on_backend_started()
        self.controller.is_running = True
        self.controller.reset_mock()

    def _file(self):
        self.assertTrue(self.window.enter_file_mode())
        self.window.add_files(fixtures.FileModeWindowTests.audio_files(self, "test.wav"))
        self.window._set_file_export_dir(str(self.folder))
        fixtures.FileModeWindowTests.wait_checked(self)

    def test_realtime_prevents_unsupported_click_and_combo_change(self):
        w = self.window
        self._running()
        combo = w.algorithm_combo
        for name in ("pm", "harvest", "crepe", "fcpe"):
            self.assertFalse(combo.model().item(combo.findText(name)).isEnabled())
            w.algorithm_radios[name].click()
            combo.setCurrentText(name)
            self.assertEqual(w._selected_algorithm(), "rmvpe")
            self.assertEqual(combo.currentText(), "rmvpe")
        self.controller.update.assert_not_called()

    def test_idle_preset_stays_selected_and_is_never_silently_replaced(self):
        w = self.window
        w.presets[1]["settings"] = {"version": 2, "values": {"algorithm": "harvest"}}
        original = deepcopy(w.presets)
        self.controller.reset_mock()
        w.select_preset("b")
        self.assertEqual(w.selected_preset_id, "b")
        self.assertEqual(w.algorithm_combo.currentText(), "harvest")
        self.assertEqual(w.runtime_state["algorithm"], "harvest")
        self.controller.preload.assert_not_called()
        w.algorithm_combo.setCurrentText("rmvpe")
        self.assertEqual(w.runtime_state["algorithm"], "rmvpe")
        self.assertEqual(original, w.presets)

    def test_failed_restore_keeps_live_f0_on_same_preset(self):
        w = self.window
        self._running()
        w.presets[0]["settings"] = {"version": 2, "values": {"algorithm": "harvest"}}
        original = deepcopy(w.presets)
        self.controller.update.side_effect = lambda _: w._on_backend_error(cb.UNSUPPORTED_WINML)
        w.on_restore_settings_clicked()
        self.controller.update.assert_called_once()
        self.assertEqual(w.algorithm_combo.currentText(), "rmvpe")
        self.assertEqual(w.runtime_state["algorithm"], "rmvpe")
        self.assertEqual(w.presets, original)

    def test_failed_switch_with_shared_voice_restores_playing_card_and_algorithm(self):
        w = self.window
        self._running()
        w.presets[1]["model_path"] = str(self.model)
        for preset in w.presets:
            preset["settings"] = {"version": 2, "values": {"algorithm": "harvest"}}
        original = deepcopy(w.presets)
        self.controller.update.side_effect = lambda _: w._on_backend_error(cb.UNSUPPORTED_WINML)
        w.select_preset("b")
        self.assertEqual(w.selected_preset_id, "a")
        self.assertEqual(w.algorithm_combo.currentText(), "rmvpe")
        self.assertEqual(w.runtime_state["algorithm"], "rmvpe")
        self.assertEqual(w.presets, original)

    def test_file_button_tracks_algorithm_in_both_directions(self):
        self._file()
        w = self.window
        self.assertTrue(w.file_convert_button.isEnabled())
        self.assertEqual(w.file_convert_button.toolTip(), tr("ファイル変換を開始します。"))
        w.file_algorithm_combo.setCurrentText("harvest")
        self.assertFalse(w.file_convert_button.isEnabled())
        self.assertEqual(w.file_convert_button.toolTip(), tr(cb.UNSUPPORTED_WINML))
        w.file_algorithm_combo.setCurrentText("rmvpe")
        self.assertTrue(w.file_convert_button.isEnabled())
        self.assertEqual(w.file_convert_button.toolTip(), tr("ファイル変換を開始します。"))

    def test_text_button_follows_saved_and_edited_algorithm(self):
        w = self.window
        w._selected_preset()["text_settings"] = {"version": 1, "values": {"algorithm": "pm"}}
        self.assertTrue(w.enter_text_mode())
        w.text_card_frame.editor.setPlainText("테스트")
        self.assertFalse(w.text_generate_button.isEnabled())
        w.file_algorithm_combo.setCurrentText("rmvpe")
        self.assertTrue(w.text_generate_button.isEnabled())
        w.file_algorithm_combo.setCurrentText("harvest")
        self.assertFalse(w.text_generate_button.isEnabled())

    def test_missing_index_preserves_rates_until_user_chooses_zero(self):
        w = self.window
        preset = w._selected_preset()
        preset["index_path"] = str(self.folder / "missing.index")
        values = {"parameters": {"Index使用率": .25}}
        preset["settings"] = {"version": 2, "values": deepcopy(values)}
        preset["file_settings"] = {"version": 1, "values": deepcopy(values)}
        original = deepcopy(preset)
        w.select_preset("a")
        self.assertEqual(w._collect_runtime_state()["parameters"]["Index使用率"], .25)
        self._file()
        row = w._file_row("Index使用率")
        self.assertTrue(row.isEnabled())
        self.assertEqual(w._file_settings().index_rate, .25)
        self.assertEqual(w._file_model_problem(), MISSING_INDEX)
        self.assertIn(tr(MISSING_INDEX), w.file_convert_button.toolTip())
        self.assertFalse(w.file_convert_button.isEnabled())
        row.set_value(0)
        self.assertTrue(w.file_convert_button.isEnabled())
        self.assertTrue(w.enter_text_mode())
        w.text_card_frame.editor.setPlainText("테스트")
        self.assertFalse(w.text_generate_button.isEnabled())
        row.set_value(0)
        self.assertTrue(w.text_generate_button.isEnabled())
        self.assertEqual(preset, original)
