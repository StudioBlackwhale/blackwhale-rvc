"""A sample rate outside the fixed combo list (device fallback, ASIO) survives a restart."""
import json
import unittest
from unittest.mock import MagicMock

import test_model_settings as fixtures

main_window = fixtures.main_window


class SampleRateRestoreTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def window_with_state(self, **values):
        state = {"preset_id": "a", "output_mode": "raw", "audio_host": "MME",
                 "audio_input": "Test mic", "audio_output": "Test speaker"}
        state.update(values)
        main_window.UI_STATE_PATH.write_text(json.dumps(state), encoding="utf-8")
        return self.fixture.create_window()

    def test_fallback_rate_missing_from_list_is_restored_and_kept_on_save(self):
        window = self.window_with_state(sample_rate=96000, sample_rate_mode="device")
        self.assertEqual(window.sample_rate_combo.currentText(), "96000 Hz")
        self.assertTrue(window.sample_device_rate_radio.isChecked())
        self.assertEqual(window._collect_runtime_state()["sample_rate"], 96000)
        window._save_ui_state()
        saved = json.loads(main_window.UI_STATE_PATH.read_text(encoding="utf-8"))
        self.assertEqual(saved["sample_rate"], 96000)

    def test_listed_rate_is_selected_without_duplicate_items(self):
        window = self.window_with_state(sample_rate=44100)
        combo = window.sample_rate_combo
        self.assertEqual(combo.currentText(), "44100 Hz")
        self.assertEqual([combo.itemText(i) for i in range(combo.count())].count("44100 Hz"), 1)

    def test_invalid_saved_rate_keeps_the_default(self):
        for value in (5, 10_000_000, "fast", None):
            with self.subTest(value=value):
                window = self.window_with_state(sample_rate=value)
                self.assertEqual(window.sample_rate_combo.currentText(), "48000 Hz")

    def test_fallback_uses_the_same_selection(self):
        window = self.window_with_state()
        window.backend_controller = MagicMock()
        window.backend_controller.engine.sample_rate_fallback = (40000, 96000)
        window._apply_sample_rate_fallback()
        self.assertEqual(window.sample_rate_combo.currentText(), "96000 Hz")
        restarted = self.window_with_state(**{
            key: value for key, value in json.loads(
                main_window.UI_STATE_PATH.read_text(encoding="utf-8")).items()
            if key in ("sample_rate", "sample_rate_mode")})
        self.assertEqual(restarted.sample_rate_combo.currentText(), "96000 Hz")


if __name__ == "__main__":
    unittest.main()
