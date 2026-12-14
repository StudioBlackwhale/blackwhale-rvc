"""Program settings > Audio: sample rate, rate source, WASAPI, passthrough warning; ASIO notice."""
import json
import os
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

import test_model_settings as fixtures

main_window = fixtures.main_window


class AudioSettingsTabTests(unittest.TestCase):
    def setUp(self):
        from ui_i18n import set_language
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        devices = patch.object(main_window.MainWindow, "_load_audio_device_data", lambda self: (
            [{"name": "MME", "index": 0}, {"name": "ASIO", "index": 1}], [
                {"name": "Test mic", "index": 0, "hostapi": 0, "max_input_channels": 1, "max_output_channels": 0,
                 "default_samplerate": 48000},
                {"name": "Test speaker", "index": 1, "hostapi": 0, "max_input_channels": 0, "max_output_channels": 2,
                 "default_samplerate": 48000},
                {"name": "ASIO driver", "index": 2, "hostapi": 1, "max_input_channels": 2, "max_output_channels": 2,
                 "default_samplerate": 44100},
            ]))
        self.fixture.setUp()
        devices.start()
        self.addCleanup(devices.stop)
        self.window = self.fixture.create_window()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, "ja_JP")
        self.app = self.fixture.app
        self.message = MagicMock()
        message_patch = patch.object(main_window, "AppMessageDialog", self.message)
        message_patch.start()
        self.addCleanup(message_patch.stop)

    def dialog(self):
        from program_settings import ProgramSettingsDialog
        dialog = ProgramSettingsDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_audio_tab_follows_general_and_holds_the_moved_options(self):
        dialog = self.dialog()
        self.assertEqual([dialog.tabs.tabText(i) for i in range(dialog.tabs.count())],
                         ["一般", "オーディオ", "モデル", "ホットキー", "バックアップ", "情報"])
        audio = dialog.tabs.widget(1)
        for item in (dialog.exclusive_check, dialog.passthrough_confirm_check,
                     dialog.sample_model_rate_radio, dialog.sample_device_rate_radio):
            self.assertTrue(audio.isAncestorOf(item))
        self.assertTrue(self.window.sample_rate_combo.isHidden())
        self.assertTrue(self.window.sample_rate_source_widget.isHidden())
        self.assertFalse(hasattr(dialog, 'sample_rate_combo'))

    def test_saving_applies_rate_and_source_to_the_runtime_state(self):
        dialog = self.dialog()
        self.window._select_sample_rate(44100)  # Existing numeric state is preserved, not edited in settings.
        dialog.sample_device_rate_radio.click()
        dialog.passthrough_confirm_check.setChecked(False)
        dialog.accept()
        self.assertEqual(self.window.sample_rate_combo.currentText(), "44100 Hz")
        self.assertTrue(self.window.sample_device_rate_radio.isChecked())
        state = self.window._collect_runtime_state()
        self.assertEqual((state["sample_rate"], state["sample_rate_mode"]), (44100, "device"))
        self.assertFalse(self.window.program_preferences["confirm_passthrough"])
        saved = json.loads(main_window.UI_STATE_PATH.read_text(encoding="utf-8"))
        self.assertEqual((saved["sample_rate"], saved["sample_rate_mode"]), (44100, "device"))

    def test_asio_locks_the_rate_controls(self):
        combo = self.window.audio_host_combo
        combo.setCurrentIndex(combo.findText("ASIO"))
        dialog = self.dialog()
        self.assertTrue(self.window.sample_device_rate_radio.isChecked())
        self.assertFalse(self.window.sample_model_rate_radio.isEnabled())
        self.assertIn('ASIO', self.window.sample_model_rate_radio.toolTip())
        self.assertTrue(dialog.sample_device_rate_radio.isChecked())
        self.assertFalse(dialog.sample_model_rate_radio.isEnabled())
        self.assertIn('ASIO', dialog.sample_model_rate_radio.toolTip())

    def test_source_changes_are_staged_until_save(self):
        dialog = self.dialog()
        before = self.window.sample_device_rate_radio.isChecked()
        target = dialog.sample_model_rate_radio if before else dialog.sample_device_rate_radio
        target.click()
        self.assertEqual(self.window.sample_device_rate_radio.isChecked(), before)
        self.assertNotEqual(dialog._values()[5], 'device' if before else 'model')
        # Discarding the dialog must not change the runtime binding.
        from PySide6.QtWidgets import QDialog
        QDialog.reject(dialog)
        self.assertEqual(self.window.sample_device_rate_radio.isChecked(), before)

    def test_rate_controls_fit_audio_tab_in_both_themes(self):
        from theme_manager import set_dark
        self.addCleanup(set_dark, False)
        folder = Path(os.environ['RVC_TEST_PREVIEW_DIR'])
        folder.mkdir(parents=True, exist_ok=True)
        dialog = self.dialog()
        dialog.tabs.setCurrentIndex(1)
        dialog.show()
        for index in (0, 1, 2):
            dialog.language_combo.setCurrentIndex(index)
            for dark in (False, True):
                set_dark(dark)
                self.app.processEvents()
                for choice in (dialog.sample_model_rate_radio, dialog.sample_device_rate_radio):
                    self.assertTrue(choice.isVisible())
                    self.assertGreaterEqual(choice.width(), choice.sizeHint().width())
                    self.assertTrue(dialog.rect().contains(choice.mapTo(dialog, choice.rect().bottomRight())))
                dialog.grab().save(str(folder / f'audio-settings-{index}-{dark}.png'))
        dialog.hide()
        set_dark(False)

    def test_choosing_asio_explains_the_fixed_rate_once(self):
        combo = self.window.audio_host_combo
        asio, mme = combo.findText("ASIO"), combo.findText("MME")
        combo.setCurrentIndex(asio)  # programmatic (e.g. restore): no notice
        self.message.assert_not_called()
        combo.setCurrentIndex(mme)
        combo.activated.emit(mme)
        self.message.assert_not_called()
        combo.setCurrentIndex(asio)
        combo.activated.emit(asio)
        self.message.assert_called_once()
        self.assertIn("ASIO", self.message.call_args.args[1])
        combo.activated.emit(asio)  # already ASIO
        self.message.assert_called_once()


if __name__ == "__main__":
    unittest.main()
