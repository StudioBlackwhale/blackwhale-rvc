"""Model shortcuts must observe the same input lock as the Text to RVC editor."""
from threading import Event
import unittest
from unittest.mock import patch

import test_text_mode as fixtures


class OfflineSwitchTests(unittest.TestCase):
    def test_model_hotkey_respects_tts_lock(self):
        panel = fixtures.BundledTextModeTests.open_panel(self)
        w = self.window
        panel.editor.setPlainText("Testing TTS to RVC.")
        panel.set_folder(str(self.folder))
        started = Event()

        def fake_synthesize(request, folder, abort, progress):
            started.set()
            abort.wait(4)
            return folder / 'unused.wav'

        with patch.dict(w.hotkeys.bindings, {'b': (999, 'Ctrl+B')}), \
                patch('tts_bridge.synthesize', side_effect=fake_synthesize), patch('text_mode.runtime_paths'):
            self.assertEqual(w.selected_preset_id, 'a')
            w.text_generate_button.click()
            try:
                self.assertTrue(started.wait(2))
                self.assertFalse(w.preset_column.isEnabled())
                with patch.object(w, '_save_ui_state') as save:
                    w._on_model_hotkey('b')
                    self.assertEqual(w.selected_preset_id, 'a')
                    save.assert_not_called()
            finally:
                w.file_conversion.abort()
                fixtures.TextModeTests.wait_for_text_job(self)
            self.assertTrue(w.preset_column.isEnabled())
            w._on_model_hotkey('b')
            self.assertEqual(w.selected_preset_id, 'b')

    def test_active_file_model_cannot_be_hidden_or_deleted_after_selecting_another_model(self):
        file_tests = fixtures.fixtures.FileModeWindowTests
        file_tests.setUp(self)
        w = self.window
        self.assertTrue(w.enter_file_mode())
        w.add_files(file_tests.audio_files(self, "queued.wav"))
        file_tests.wait_checked(self)
        started, finish = Event(), Event()

        def blocked_convert(job, settings):
            started.set()
            finish.wait(4)
            return job.target

        with patch.object(self.engine, "convert", side_effect=blocked_convert):
            w.on_file_convert_clicked()
            try:
                self.assertTrue(started.wait(2))
                w.select_preset("b")
                self.assertEqual(w.selected_preset_id, "b")
                self.assertFalse(w._preset_in_use("b"))
                w.hide_model("a")
                with self.subTest(action="hide"):
                    self.assertTrue(w._is_visible_preset("a"))
                w.delete_selected_preset("a")
                with self.subTest(action="delete"):
                    self.assertIsNotNone(w._target_preset("a"))
            finally:
                finish.set()
                file_tests.wait_idle(self)
            self.assertFalse(w._preset_in_use("a"))
