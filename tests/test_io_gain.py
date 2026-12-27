"""Temporary input/output gain: backend application points and audio-card rows."""
import dataclasses
import json
import unittest
from unittest.mock import MagicMock

import numpy as np

import test_model_settings as fixtures
import test_output_fanout as fanout_tests
import realtime_backend as backend


class GainBackendTests(unittest.TestCase):
    """Reuses the fan-out fixture: _process_rvc_block returns input + 1 on two channels."""

    setUp = fanout_tests.FanoutTests.setUp
    process = fanout_tests.FanoutTests.process

    def test_settings_default_to_unity_and_are_bounded(self):
        self.assertEqual(self.settings.input_gain_db, 0.0)
        self.assertEqual(self.settings.output_gain_db, 0.0)
        state = {"model_path": self.settings.model_path, "audio_input": "Mic", "audio_output": "Main"}
        for raw, expected in ((12, 12.0), (99, 30.0), (-99, -30.0), (-25, -25.0), ("x", 0.0), (float("nan"), 0.0)):
            settings = backend.RealtimeSettings.from_state(dict(state, input_gain_db=raw, output_gain_db=raw))
            self.assertEqual((settings.input_gain_db, settings.output_gain_db), (expected, expected))

    def test_gain_changes_are_live_not_structural(self):
        changed = dataclasses.replace(self.settings, input_gain_db=10.0, output_gain_db=-6.0)
        self.assertFalse(backend._settings_need_restart(self.settings, changed))
        self.assertEqual(backend._settings_signature(self.settings), backend._settings_signature(changed))

    def test_input_gain_is_applied_before_any_processing(self):
        seen = []
        self.engine._process_rvc_block.side_effect = lambda audio, settings: (
            seen.append(audio.copy()) or np.repeat(audio[:, None], 2, axis=1))
        self.settings.monitor_enabled = False
        self.settings.input_gain_db = 20.0
        source = np.full((16, 2), 0.01, dtype=np.float32)
        out = np.empty((16, 2), dtype=np.float32)
        self.engine.audio_callback(source, out, 16, None, None)
        self.assertIsNone(self.engine.take_runtime_error())
        np.testing.assert_allclose(seen[0], 0.1, rtol=1e-5)
        np.testing.assert_array_equal(source, np.float32(0.01))  # PortAudio's buffer is not modified

    def test_output_gain_scales_main_output_but_not_monitor_and_clips(self):
        self.engine.sync_monitor()
        self.settings.output_gain_db = -12.0
        out = self.process()  # block value is 2 before gain
        np.testing.assert_allclose(out, 2 * 10 ** (-12 / 20), rtol=1e-5)
        tapped = np.empty_like(out)
        self.engine.monitor_output._callback(tapped, 16, None, None)
        np.testing.assert_array_equal(tapped, 2)  # monitor keeps its own level
        self.settings.output_gain_db = 6.0
        np.testing.assert_array_equal(self.process(), 1.0)


class GainUiTests(unittest.TestCase):
    def setUp(self):
        from ui_i18n import set_language
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, "ja_JP")
        self.window = self.fixture.window

    def row_y(self, widget):
        return widget.mapTo(self.window.audio_card_frame, widget.rect().topLeft()).y()

    def test_input_gain_stays_with_input_and_output_gains_move_to_footer(self):
        w = self.window
        w.resize(1180, 860)
        w.show()
        self.fixture.app.processEvents()
        # Input gain moved into the input dropdown's click-volume popup (row hidden).
        self.assertFalse(w.input_volume_row.isVisible())
        order = [w.audio_input_combo, w.audio_output_combo, w.audio_monitor_combo,
                 w.noise_gate_row, w.audio_noise_controls]
        ys = [self.row_y(item) for item in order]
        self.assertEqual(ys, sorted(ys))
        for upper, lower in zip(order, order[1:]):
            self.assertLessEqual(self.row_y(upper) + upper.height(), self.row_y(lower))
        self.assertLessEqual(self.row_y(w.audio_noise_controls) + w.audio_noise_controls.height(),
                             w.audio_card_frame.height())
        self.assertFalse(w.output_volume_row.isVisible())
        self.assertFalse(w.monitor_volume_row.isVisible())
        for name in ('output', 'monitor'):
            # Output/monitor gains are in the device dropdowns' popups, not the footer.
            self.assertFalse(getattr(w, 'footer_' + name + '_volume_slider').isVisible())
            self.assertIn(name, w.device_volume_buttons)

    def test_rows_are_symmetric_around_zero(self):
        for row in (self.window.input_volume_row, self.window.output_volume_row):
            self.assertEqual((row.minimum, row.maximum), (-30, 30))
            row.set_value(0)
            self.assertEqual(row.slider.value(), row.steps // 2)   # 0 dB sits in the middle

    def test_values_reach_runtime_state_but_not_model_settings(self):
        w = self.window
        w.input_volume_spin.setValue(18)
        w.output_volume_spin.setValue(-4)
        state = w._collect_runtime_state()
        self.assertEqual((state["input_gain_db"], state["output_gain_db"]), (18.0, -4.0))
        self.assertNotIn("入力音量", state["parameters"])
        self.assertNotIn("出力音量", state["parameters"])
        self.assertEqual(w.runtime_state["input_gain_db"], 18.0)

    def test_running_backend_gets_live_updates(self):
        w = self.window
        controller = w.backend_controller
        controller.is_running = True
        w.input_volume_spin.setValue(12)
        self.assertEqual(controller.update.call_args.args[0]["input_gain_db"], 12.0)

    def test_saved_with_program_state_and_restored(self):
        w = self.window
        w.input_volume_spin.setValue(15)
        w.output_volume_spin.setValue(3)
        self.assertTrue(w._save_ui_state())
        saved = json.loads(fixtures.main_window.UI_STATE_PATH.read_text(encoding="utf-8"))
        self.assertEqual((saved["input_gain_db"], saved["output_gain_db"]), (15.0, 3.0))
        reopened = self.fixture.create_window()
        self.assertEqual((reopened.input_volume_spin.value(), reopened.output_volume_spin.value()), (15, 3))


if __name__ == "__main__":
    unittest.main()
