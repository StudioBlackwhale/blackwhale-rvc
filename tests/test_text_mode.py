"""UI-only checks: backend is mocked; no microphone, downloads or TTS models."""
from copy import deepcopy
from pathlib import Path
import os
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
import test_file_mode as fixtures
from ui_i18n import set_language, retranslate_tree, tr, SUPPORTED_LANGUAGES
from theme_manager import set_dark
from rvc_ui_layout_prototype import app_environment


class ReleaseModeTests(unittest.TestCase):
    def test_preview_hidden_and_no_direct_entry_in_release(self):
        with patch.object(app_environment, 'PROFILE', app_environment.InstallationProfile()):
            fixtures.FileModeWindowTests.setUp(self)
            w = self.window
            self.assertEqual(set(w.title_bar.mode_actions), {'realtime', 'file'})
            self.assertFalse(w.select_conversion_mode('text'))
            self.assertFalse(w.enter_text_mode())
            self.assertFalse(w._file_mode_active())
            self.assertTrue(w.enter_file_mode())
            self.assertFalse(w.enter_text_mode())
            self.assertTrue(w.leave_file_mode())


class TextModeTests(unittest.TestCase):
    def setUp(self):
        profile = patch.object(app_environment, 'PROFILE', app_environment.InstallationProfile(development=True))
        profile.start()
        self.addCleanup(profile.stop)
        fixtures.FileModeWindowTests.setUp(self)

    def enter(self):
        self.assertTrue(self.window.enter_text_mode())
        self.window.show()
        self.window.resize(1020, 850)
        QApplication.processEvents()
        return self.window.text_card_frame

    def test_three_modes_and_shared_rvc_editor(self):
        w = self.window
        panel = self.enter()
        self.assertEqual(set(w.title_bar.mode_actions), {'realtime', 'file', 'text'})
        self.assertEqual(w.title_bar.file_button.text(), 'Text to RVC')
        self.assertIs(w.cards_grid.itemAtPosition(0, 1).widget(), panel)
        self.assertTrue(panel.isVisible())
        self.assertTrue(w.file_general_frame.isVisible())
        self.assertTrue(w.file_card_frame.isHidden())
        self.assertFalse(w.text_generate_button.isEnabled())
        self.assertTrue(w.file_footer_group.isHidden())
        self.assertFalse(w.title_bar.mini_button.isEnabled())

    def test_round_trip_keeps_text_and_engine_options_without_changing_model_settings(self):
        before = deepcopy(self.window.presets)
        panel = self.enter()
        panel.editor.setPlainText('테스트 문장입니다.')
        panel.engine.setCurrentIndex(3)
        panel.controls['emotion'][1].setCurrentIndex(2)
        for _ in range(3):
            self.assertTrue(self.window.enter_file_mode())
            self.assertTrue(panel.isHidden())
            self.assertTrue(self.window.file_card_frame.isVisible())
            self.assertTrue(self.window.leave_file_mode())
            self.assertFalse(self.window._file_mode_active())
            self.assertTrue(self.window.enter_text_mode())
        self.assertEqual(panel.editor.toPlainText(), '테스트 문장입니다.')
        self.assertEqual(panel.controls['emotion'][1].currentIndex(), 2)
        self.assertEqual(before, self.window.presets)

    def test_capabilities_and_engine_drafts(self):
        panel = self.enter()
        self.assertTrue(panel.speed.isVisible())
        self.assertFalse(panel.controls['emotion'][1].isEnabled())
        panel.speed.set_value(1.25)
        panel.engine.setCurrentIndex(3)
        self.assertTrue(panel.controls['emotion'][1].isEnabled())
        self.assertTrue(panel.controls['tempo'][1].isEnabled())
        panel.controls['emotion'][1].setCurrentIndex(3)
        panel.engine.setCurrentIndex(1)
        self.assertFalse(panel.controls['emotion'][1].isEnabled())
        self.assertEqual(panel.controls['voice'][1].count(), 9)
        panel.engine.setCurrentIndex(2)
        self.assertTrue(panel.expression.isVisible())
        self.assertTrue(panel.reference.isVisible())
        panel.engine.setCurrentIndex(3)
        self.assertEqual(panel.controls['emotion'][1].currentIndex(), 3)
        panel.engine.setCurrentIndex(0)
        self.assertAlmostEqual(panel.speed.value_box.value(), 1.25)

    def test_realtime_actions_and_generation_cannot_start_in_text_mode(self):
        self.enter()
        self.controller.reset_mock()
        self.window.on_start_clicked()
        self.window._on_program_shortcut('convert')
        self.window.text_generate_button.click()
        self.controller.start.assert_not_called()
        self.controller.preload.assert_not_called()
        self.assertFalse(self.window.file_conversion.is_running)
        self.assertEqual(self.engine.calls, [])

    def test_cancelled_transition_keeps_dropdown_on_realtime(self):
        self.controller.is_running = True
        self.dialogs.return_value.exec.return_value = 0
        self.window.title_bar._select_mode('text')
        self.assertFalse(getattr(self.window, '_text_mode', False))
        self.assertTrue(self.window.title_bar.mode_actions['realtime'].isChecked())
        self.assertIn('Text to RVC', self.dialogs.call_args.args[1])

    def test_running_file_job_blocks_text_mode(self):
        self.assertTrue(self.window.enter_file_mode())
        with patch.object(type(self.window.file_conversion), 'is_running', new_callable=lambda: property(lambda _: True)):
            self.assertFalse(self.window.enter_text_mode())
        self.assertFalse(getattr(self.window, '_text_mode', False))

    def test_languages_themes_and_screenshots(self):
        panel = self.enter()
        previews = Path(os.environ['RVC_TEST_PREVIEW_DIR'])
        for locale in SUPPORTED_LANGUAGES:
            set_language(locale)
            retranslate_tree(self.window)
            languages = panel.controls['language'][1]
            self.assertEqual([languages.itemText(i) for i in range(languages.count())],
                             ['한국어', 'English', '日本語', '中文'])
            self.window._apply_mode_title()
            for dark in (False, True):
                set_dark(dark)
                for engine in range(4):
                    panel.engine.setCurrentIndex(engine)
                    QApplication.processEvents()
                    self.assertEqual(panel.editor.placeholderText(), tr('読み上げたい文章を入力してください。'))
                    self.assertTrue(panel.rect().contains(panel.preview.geometry()))
                    self.assertTrue(panel.rect().contains(panel.editor.geometry()))
                    if locale in ('ko_KR', 'en_US'):
                        self.window.grab().save(str(previews / f'text-{locale}-{dark}-{engine}.png'))
        set_language('ja_JP')
        set_dark(False)


if __name__ == '__main__':
    unittest.main()
