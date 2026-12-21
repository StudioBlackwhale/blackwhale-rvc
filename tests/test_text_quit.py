"""A preview-only TTS job has no file conversion to warn about."""
import unittest
from unittest.mock import patch

import test_text_mode as fixtures
from ui_i18n import SUPPORTED_LANGUAGES, set_language, tr


class TextQuitTests(unittest.TestCase):
    def test_closing_a_text_job_uses_the_text_prompt_and_respects_cancel(self):
        fixtures.BundledTextModeTests.open_panel(self)
        w = self.window
        with patch('file_mode.AppMessageDialog') as file_dialog, \
                patch('text_mode.AppMessageDialog') as text_dialog:
            self.assertTrue(w.confirm_quit_during_file_conversion())
            text_dialog.assert_not_called()
            with patch.object(w.file_conversion, '_thread', object()):
                text_dialog.return_value.exec.return_value = 0
                file_dialog.return_value.exec.return_value = 0
                self.assertFalse(w.confirm_quit_during_file_conversion())
                file_dialog.assert_not_called()
                title, body, parent = text_dialog.call_args.args
                self.assertEqual(title, 'Text to RVC')
                self.assertIs(parent, w)
                self.assertTrue(text_dialog.call_args.kwargs['confirm'])
                for language in SUPPORTED_LANGUAGES:
                    set_language(language)
                    if language != 'ja_JP':
                        self.assertNotEqual(tr(body), body, language)
                    if language == 'ko_KR':
                        self.assertIn('저장하지 않은 음성', tr(body))
                text_dialog.return_value.exec.return_value = 1
                self.assertTrue(w.confirm_quit_during_file_conversion())
            self.assertTrue(w.enter_file_mode())
            with patch.object(w.file_conversion, '_thread', object()):
                self.assertFalse(w.confirm_quit_during_file_conversion())
                file_dialog.assert_called_once()
