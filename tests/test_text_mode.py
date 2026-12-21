"""Text-to-RVC UI and worker tests with offline fakes. No microphone or model downloads."""
from copy import deepcopy
from pathlib import Path
import os
import time
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from PySide6.QtCore import QPoint
import test_file_mode as fixtures
from text_mode import LANGUAGE_KEYS
from ui_i18n import set_language, retranslate_tree, tr, SUPPORTED_LANGUAGES
from theme_manager import set_dark
from rvc_ui_layout_prototype import app_environment


class ReleaseModeTests(unittest.TestCase):
    def test_preview_hidden_and_no_direct_entry_in_release(self):
        with patch('tts_bridge.bundled_chatterbox', return_value=False), \
                patch.object(app_environment, 'PROFILE', app_environment.InstallationProfile()):
            fixtures.FileModeWindowTests.setUp(self)
            w = self.window
            self.assertEqual(set(w.title_bar.mode_actions), {'realtime', 'file'})
            self.assertFalse(w.select_conversion_mode('text'))
            self.assertFalse(w.enter_text_mode())
            self.assertFalse(w._file_mode_active())
            self.assertTrue(w.enter_file_mode())
            self.assertFalse(w.enter_text_mode())
            self.assertTrue(w.leave_file_mode())


class BundledTextModeTests(unittest.TestCase):
    '''Installed UI and the optional development engines share one editor.'''
    def open_panel(self, development=False):
        profile = patch.object(app_environment, 'PROFILE',
                               app_environment.InstallationProfile(development=development))
        bundle = patch('tts_bridge.bundled_chatterbox', return_value=True)
        for option in (profile, bundle):
            option.start()
            self.addCleanup(option.stop)
        self.addCleanup(set_language, 'ja_JP')
        fixtures.FileModeWindowTests.setUp(self)
        self.assertIn('text', self.window.title_bar.mode_actions)
        return TextModeTests.enter(self)

    def test_release_has_only_bundled_engine_and_uses_current_users_voice_library(self):
        panel = self.open_panel()
        self.assertEqual(panel.engine.count(), 1)
        self.assertFalse(panel.engine.isEnabled())
        self.assertEqual(panel.engine.currentText(), 'Chatterbox Multilingual')
        self.assertTrue(panel.expression.isVisible())
        self.assertTrue(panel.reference.isVisible())
        self.assertFalse(panel.speed.isVisible())
        self.assertEqual(panel.library.root, self.folder / 'voice_presets')
        import numpy as np
        voice = panel.library.save(np.ones(2400, dtype='float32') * .1, '합성용')
        panel._set_reference(voice)
        panel.expression.set_value(.7)
        panel.set_folder(str(self.folder))
        panel.editor.setPlainText('설치판 테스트')
        with patch('text_mode.runtime_paths') as paths, \
                patch.object(self.window.file_conversion, 'start', return_value=False) as start:
            self.window.text_generate_button.click()
        paths.assert_called_once_with('chatterbox', 'auto')
        request, output = start.call_args.args[0][0]
        self.assertEqual(request['engine'], 'chatterbox')
        self.assertEqual(request['reference'], voice)
        self.assertAlmostEqual(request['expression'], .7)
        self.assertTrue(Path(output).name.startswith('Chatterbox Multilingual_'))

    def test_chatterbox_languages_are_native_and_pass_unchanged_to_worker(self):
        from text_mode import CHATTERBOX_AUTO, CHATTERBOX_LANGUAGE_TIP
        from tts_runner import speech_segments
        panel = self.open_panel()
        combo = panel.controls['language'][1]
        supported = set('ar da de el en es fi fr he hi it ja ko ms nl no pl pt ru sv sw tr zh'.split())
        self.assertEqual(combo.count(), len(supported) + 1)
        self.assertEqual([combo.itemData(i) for i in range(5)], list(LANGUAGE_KEYS))
        self.assertEqual({combo.itemData(i) for i in range(1, combo.count())}, supported)
        labels = [combo.itemText(i) for i in range(1, combo.count())]
        self.assertEqual(len(set(labels)), 23)
        self.assertIn('Español', labels)
        self.assertEqual(combo.currentData(), 'auto')
        panel.editor.setPlainText('Hello! こんにちは。\n한글 문장입니다.')
        with patch('text_mode.runtime_paths') as paths, \
                patch.object(self.window.file_conversion, 'start', return_value=False) as start:
            for i in range(1, combo.count()):
                language = combo.itemData(i)
                combo.setCurrentIndex(i)
                panel.make_take.click()
                paths.assert_called_with('chatterbox', language)
                request, _ = start.call_args.args[0][0]
                self.assertEqual(request['language'], language)
                self.assertEqual([lang for lang, _ in speech_segments(request, 85)], [language] * 2)
            self.assertEqual(start.call_count, 23)
        combo.setCurrentIndex(combo.findData('es'))
        for locale in SUPPORTED_LANGUAGES:
            set_language(locale)
            retranslate_tree(self.window)
            self.assertEqual(combo.itemText(0), tr(CHATTERBOX_AUTO))
            self.assertNotEqual(combo.itemText(0), tr('自動検出'))
            self.assertGreaterEqual(combo.width() - 36, combo.fontMetrics().horizontalAdvance(combo.itemText(0)))
            self.assertNotEqual(panel.edit_advanced.toolTip(), panel.edit_advanced.text())
            self.assertIn('RVC', panel.controls['voice'][1].toolTip())
            self.assertEqual(combo.toolTip(), tr(CHATTERBOX_LANGUAGE_TIP))
            self.assertEqual([combo.itemText(i) for i in range(1, combo.count())], labels)
            self.assertEqual(panel.request()['language'], 'es')

    def test_chatterbox_only_choices_do_not_leak_to_other_engines(self):
        panel = self.open_panel(development=True)
        combo = panel.controls['language'][1]
        combo.setCurrentIndex(combo.findData('tr'))
        for engine, selection in [(0, 'ko'), (1, 'en'), (3, 'ja')]:
            panel.engine.setCurrentIndex(engine)
            self.assertEqual([combo.itemData(i) for i in range(combo.count())], list(LANGUAGE_KEYS))
            self.assertEqual(panel.request()['language'], 'auto')
            combo.setCurrentIndex(combo.findData(selection))
            panel.engine.setCurrentIndex(2)
            self.assertEqual(panel.request()['language'], 'tr')
            panel.engine.setCurrentIndex(engine)
            self.assertEqual(panel.request()['language'], selection)
        panel.engine.setCurrentIndex(2)
        self.assertTrue(self.window.enter_file_mode())
        self.assertTrue(self.window.enter_text_mode())
        self.assertEqual(panel.request()['language'], 'tr')

    def test_release_missing_bundle_shows_localized_reinstall_without_starting_worker(self):
        import tts_bridge
        panel = self.open_panel()
        panel.editor.setPlainText('설치 확인')
        with patch('text_mode.runtime_paths',
                   side_effect=tts_bridge.SynthesisError(tts_bridge.BUNDLE_INCOMPLETE)), \
                patch('text_mode.AppMessageDialog') as error, \
                patch.object(self.window.file_conversion, 'start') as start:
            for locale in SUPPORTED_LANGUAGES:
                set_language(locale)
                retranslate_tree(self.window)
                self.window.text_generate_button.click()
                message = error.call_args.args[1]
                self.assertEqual(message, tr(tts_bridge.BUNDLE_INCOMPLETE))
                self.assertIn('Chatterbox', message)
                if locale != 'ja_JP':
                    self.assertNotEqual(message, tts_bridge.BUNDLE_INCOMPLETE)
                if locale == 'ko_KR':
                    self.assertIn('다시 설치', message)
        self.assertEqual(error.call_count, len(SUPPORTED_LANGUAGES))
        start.assert_not_called()

    def test_developer_defaults_to_bundled_engine_preserving_session_selection(self):
        panel = self.open_panel(development=True)
        self.assertEqual(panel.request()['engine'], 'chatterbox')
        self.assertTrue(panel.engine.isEnabled())
        self.assertEqual(panel.engine.count(), 4)
        for row, key in enumerate(('melo', 'qwen', 'chatterbox', 'qwen17')):
            panel.engine.setCurrentIndex(row)
            self.assertEqual(panel.request()['engine'], key)
        self.assertTrue(self.window.enter_file_mode())
        self.assertTrue(self.window.enter_text_mode())
        self.assertEqual(panel.request()['engine'], 'qwen17')

    def test_windows_ml_displays_tts_cpu_in_every_language(self):
        from configs import compute_backend as cb
        with patch.dict(os.environ, {cb.ENV_BACKEND: cb.WINDOWS_ML}):
            panel = self.open_panel(development=True)
            for locale in SUPPORTED_LANGUAGES:
                set_language(locale)
                retranslate_tree(self.window)
                QApplication.processEvents()
                self.assertIn('CPU', panel.engine_title.text())
                self.assertLess(panel.engine_title.geometry().right(), panel.engine.geometry().left())


class TextModeTests(unittest.TestCase):
    def setUp(self):
        profile = patch.object(app_environment, 'PROFILE', app_environment.InstallationProfile(development=True))
        profile.start()
        self.addCleanup(profile.stop)
        bundle = patch("tts_bridge.bundled_chatterbox", return_value=False)
        bundle.start()
        self.addCleanup(bundle.stop)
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

    def test_empty_text_cannot_start_realtime_or_generation(self):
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

    def wait_for_text_job(self):
        deadline = time.monotonic() + 5
        while self.window.file_conversion.is_running and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(.01)
        QApplication.processEvents()
        self.assertFalse(self.window.file_conversion.is_running)

    def test_remember_output_folder_without_saving_text_or_changing_file_folder(self):
        w = self.window
        panel = self.enter()
        panel.editor.setPlainText('draft should stay private')
        original = w._file_export_dir
        with patch('text_mode.QFileDialog.getExistingDirectory', return_value=str(self.folder)):
            panel.browse.click()
        self.assertEqual(panel.folder, str(self.folder))
        self.assertEqual(w._file_export_dir, original)
        w._store_file_state()
        saved = w._ui_state_sections()
        self.assertEqual(saved['file_converter']['text_export_dir'], str(self.folder))
        self.assertNotIn('draft should stay private', str(saved))

    def test_long_text_keeps_words_and_hard_limits(self):
        from tts_runner import phrases
        for text in ('이것은 테스트 문장입니다. ' * 30, '한글문장' * 45, '하나.\n둘.\n  셋.', '中文。日本語！' * 40):
            chunks = list(phrases(text, 85))
            self.assertTrue(all(0 < len(part) <= 85 for part in chunks))
            self.assertEqual(''.join(''.join(chunks).split()), ''.join(text.split()))

    def test_generation_uses_file_model_not_hidden_queue_or_codec(self):
        w = self.window
        panel = self.enter()
        panel.editor.setPlainText('안녕하세요.')
        panel.set_folder(str(self.folder))
        panel.speed.set_value(1.2)
        w.file_list.addItem('untouched')
        w._file_row('ピッチ').set_value(4)
        w.file_noise_checks['dpdfnet_enabled'].setChecked(True)
        existing = self.folder / ('MeloTTS_' + w._selected_preset()['name'] + '.wav')
        existing.write_bytes(b'old')

        def fake(options, folder, abort, progress):
            progress(40)
            path = folder / 'speech.wav'
            path.write_bytes(b'audio')
            return path

        with patch('text_mode.runtime_paths'), patch('tts_bridge.synthesize', side_effect=fake) as synth:
            self.assertTrue(w.text_generate_button.isEnabled())
            w.text_generate_button.click()
            self.assertFalse(w.enter_file_mode())
            self.assertFalse(w.leave_file_mode())
            self.wait_for_text_job()
            options = synth.call_args.args[0]
        self.assertEqual(options['engine'], 'melo')
        self.assertEqual(options['text'], '안녕하세요.')
        self.assertAlmostEqual(options['speed'], 1.2)
        self.assertEqual(len(self.engine.calls), 1)
        job, settings = self.engine.calls[0]
        self.assertFalse(Path(job.source).exists())
        self.assertEqual(settings.model_path, str(self.model))
        self.assertEqual((settings.output_format, settings.resample_sr, settings.video_format), ('wav', 0, ''))
        self.assertFalse(settings.dpdfnet_enabled)
        self.assertEqual(settings.pitch, 4)
        self.assertEqual(existing.read_bytes(), b'old')
        self.assertEqual(Path(w._text_output).read_bytes(), b'converted')
        self.assertTrue(panel.open_button.isVisible())
        self.assertEqual(w.file_progress_bar.value(), 100)
        self.assertTrue(w.title_bar.file_button.isEnabled())
        self.assertEqual(w.file_list.item(0).text(), 'untouched')
        self.assertNotIn('안녕하세요.', str(w.ui_state))
        w.file_list.clear()
        self.assertTrue(w.enter_file_mode())
        self.assertFalse(panel.open_button.isVisible())

    def test_cancel_before_inference_releases_controls_and_temp(self):
        w = self.window
        panel = self.enter()
        panel.editor.setPlainText('cancel')
        panel.set_folder(str(self.folder))
        def wait(options, folder, abort, progress):
            abort.wait(3)
            return folder / 'speech.wav'
        with patch('text_mode.runtime_paths'), patch('tts_bridge.synthesize', side_effect=wait) as synth:
            w.text_generate_button.click()
            self.assertTrue(w.file_conversion.is_running)
            self.assertFalse(w.preset_column.isEnabled())
            self.assertFalse(panel.editor.isEnabled())
            self.assertFalse(panel.browse.isEnabled())
            self.assertTrue(panel.open_button.isEnabled())
            w.text_generate_button.click()
            self.wait_for_text_job()
            self.assertFalse(synth.call_args.args[1].exists())
        self.assertEqual(self.engine.calls, [])
        self.assertTrue(w.preset_column.isEnabled())
        self.assertTrue(panel.editor.isEnabled())
        self.assertFalse(panel.controls['voice'][1].isEnabled())
        self.assertTrue(w.text_generate_button.isEnabled())
        self.assertEqual(w._text_status, 'キャンセルしました')

    def test_melo_languages_and_speakers(self):
        panel = self.enter()
        languages = panel.controls['language'][1]
        voice = panel.controls['voice'][1]
        self.assertTrue(languages.isEnabled())
        self.assertEqual(panel.request()['language'], 'auto')
        self.assertFalse(voice.isEnabled())
        languages.setCurrentIndex(LANGUAGE_KEYS.index('en'))
        self.assertTrue(voice.isEnabled())
        self.assertEqual([voice.itemText(i) for i in range(voice.count())],
                         ['EN-Default', 'EN-US', 'EN-BR', 'EN_INDIA', 'EN-AU'])
        voice.setCurrentIndex(4)
        for lang, speaker in [('ko', 'KR'), ('ja', 'JP'), ('zh', 'ZH')]:
            languages.setCurrentIndex(LANGUAGE_KEYS.index(lang))
            self.assertFalse(voice.isEnabled())
            self.assertEqual(panel.request()['voice'], speaker)
            self.assertEqual(panel.request()['language'], lang)
        languages.setCurrentIndex(LANGUAGE_KEYS.index('en'))
        self.assertEqual(panel.request()['voice'], 'EN-AU')
        for idx in (1, 2):
            panel.engine.setCurrentIndex(idx)
            self.assertEqual(panel.request()['language'], 'auto')
            self.assertTrue(languages.isEnabled())
        panel.engine.setCurrentIndex(0)
        self.assertEqual(panel.request()['language'], 'en')
        self.assertEqual(panel.request()['voice'], 'EN-AU')

    def test_auto_sentence_languages_and_manual_override(self):
        from tts_runner import language_runs, speech_segments
        text = 'RVC 3.1.3입니다. 안녕하세요! Hello there! 今日は晴れ。你好。'
        self.assertEqual(list(language_runs(text, 'auto')), [
            ('ko', 'RVC 3.1.3입니다. 안녕하세요!'), ('en', 'Hello there!'),
            ('ja', '今日は晴れ。'), ('zh', '你好。')])
        self.assertEqual(list(language_runs(text, 'en')), [('en', text)])
        self.assertEqual(list(language_runs('東京', 'ja')), [('ja', '東京')])
        self.assertEqual(list(language_runs('Hello\n123\n日本語です。', 'auto')),
                         [('en', 'Hello'), ('en', '123'), ('ja', '日本語です。')])
        parts = list(speech_segments({'language': 'auto', 'text': '日本語文章' * 20 + 'です。'}, 34))
        self.assertTrue(len(parts) > 1)
        self.assertTrue(all(key == 'ja' and len(part) <= 34 for key, part in parts))

    def test_chinese_dictionary_offline_and_existing_mapping(self):
        from types import SimpleNamespace
        from tts_runner import ensure_chinese_dictionary
        converter = SimpleNamespace(word2cj={}, cj2word={})
        path = self.folder / 'Cangjie5_TC.json'
        path.write_text('["日\\ta", "曰\\ta", "昌\\taa"]', encoding='utf8')
        ensure_chinese_dictionary(converter, self.folder)
        self.assertEqual(converter.word2cj['日'], 'a')
        self.assertEqual(converter.cj2word['a'], ['日', '曰'])
        ensure_chinese_dictionary(converter, self.folder / 'unused')
        self.assertEqual(converter.cj2word['a'], ['日', '曰'])

    def test_melo_auto_loads_only_the_models_in_use(self):
        from tts_bridge import synthesize, SynthesisError
        from threading import Event
        request = {'text': '안녕하세요. Hello! 다시 봐요.', 'engine': 'melo', 'language': 'auto'}
        with patch('tts_bridge.runtime_paths', side_effect=[
                (self.folder, self.folder/'python.exe', self.folder/'ko'),
                SynthesisError('missing model')]) as lookup, patch('tts_bridge.subprocess.Popen') as proc:
            with self.assertRaises(SynthesisError):
                synthesize(request, self.folder, Event())
            self.assertEqual([args[0] for args in lookup.call_args_list], [('melo','ko'), ('melo','en')])
            proc.assert_not_called()

    def test_text_settings_inherit_file_then_realtime_and_save_separately(self):
        w = self.window
        pitch = next(row for row in w._model_slider_rows() if row.title == "ピッチ")
        pitch.set_value(5)
        w.on_save_preset_clicked()
        saved = deepcopy(w._selected_preset()['settings'])
        pitch.set_value(11)
        panel = self.enter()
        row = w._file_row('ピッチ')
        self.assertEqual(row.value_box.value(), 5)
        self.assertTrue(w.enter_file_mode())
        row.set_value(8)
        w.file_algorithm_radios['harvest'].click()
        w._file_row('音高の平滑化').set_value(2)
        w.on_save_preset_clicked()
        file_values = deepcopy(w._selected_preset()['file_settings'])
        row.set_value(12)
        self.assertTrue(w.enter_text_mode())
        self.assertEqual(row.value_box.value(), 8)
        self.assertEqual(w._file_algorithm(), 'harvest')
        self.assertEqual(w._file_row('音高の平滑化').value_box.value(), 2)
        panel.editor.setPlainText('private draft')
        row.set_value(-2)
        w.on_save_preset_clicked()
        current = w._selected_preset()
        self.assertEqual(current['file_settings'], file_values)
        self.assertEqual(current['settings'], saved)
        self.assertNotIn('private draft', str(current))
        self.assertNotIn('dpdfnet_enabled', current['text_settings']['values'])
        self.assertTrue(w.enter_file_mode())
        self.assertEqual(row.value_box.value(), 8)
        self.assertTrue(w.enter_text_mode())
        self.assertEqual(row.value_box.value(), -2)
        row.set_value(20)
        w.on_restore_settings_clicked()
        self.assertEqual(row.value_box.value(), -2)
        target = current['id']
        w.select_preset(w.presets[1]['id'])
        self.assertNotEqual(row.value_box.value(), -2)
        w.select_preset(target)
        self.assertEqual(row.value_box.value(), -2)
        current['text_settings'] = {'version': 1, 'values': {'parameters': {}}}
        w.on_restore_settings_clicked()
        self.assertEqual(row.value_box.value(), 8)

    def test_independent_open_folder_actions(self):
        w = self.window
        panel = self.enter()
        self.assertFalse(panel.open_button.isEnabled())
        panel.set_folder(str(self.folder))
        w._set_file_export_dir(str(self.folder.parent))
        with patch('file_mode.QDesktopServices.openUrl', return_value=True) as launch:
            panel.open_button.click()
            self.assertEqual(Path(launch.call_args.args[0].toLocalFile()), self.folder)
            self.assertTrue(w.enter_file_mode())
            w.file_open_button.click()
            self.assertEqual(Path(launch.call_args.args[0].toLocalFile()), self.folder.parent)
            self.assertEqual(launch.call_count, 2)
        self.assertEqual(panel.destination.field.height(), w.file_export_field.height())

    def test_click_fourth_item_selects_qwen17_and_passes_delivery(self):
        from PySide6.QtCore import Qt
        from tts_runner import voice_instruction
        panel = self.enter()
        panel.engine.setCurrentIndex(2)
        panel.engine.showPopup()
        QApplication.processEvents()
        view = panel.engine.view()
        rect = view.visualRect(panel.engine.model().index(3, 0))
        QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, rect.center())
        QApplication.processEvents()
        self.assertEqual(panel.engine.currentIndex(), 3)
        panel.controls['emotion'][1].setCurrentIndex(2)
        options = panel.request()
        self.assertEqual(options['engine'], 'qwen17')
        self.assertEqual(voice_instruction(options['delivery']), 'Sound happy.')
        panel.engine.setCurrentIndex(1)
        self.assertEqual(panel.request()['delivery'], {})

    def test_engine_options_and_deselection(self):
        w = self.window
        panel = self.enter()
        self.assertTrue(panel.engine.model().item(3).isEnabled())
        panel.editor.setPlainText('  ')
        self.assertFalse(w.text_generate_button.isEnabled())
        panel.editor.setPlainText('Hallo')
        panel.engine.setCurrentIndex(2)
        panel.controls['language'][1].setCurrentIndex(LANGUAGE_KEYS.index('en'))
        panel._set_reference('test.wav')
        panel.expression.set_value(.75)
        self.assertEqual(panel.request()['reference'], 'test.wav')
        self.assertEqual(panel.request()['expression'], .75)
        self.assertEqual(panel.request()['language'], 'en')
        panel.engine.setCurrentIndex(1)
        panel.controls['voice'][1].setCurrentIndex(2)
        panel.controls['language'][1].setCurrentIndex(LANGUAGE_KEYS.index('ja'))
        self.assertEqual(panel.request()['voice'], 'Serena')
        self.assertEqual(panel.request()['language'], 'ja')
        self.assertFalse(panel.request()['reference'])
        self.assertTrue(w.text_generate_button.isEnabled())
        w.clear_selected_preset()
        self.assertFalse(w.text_generate_button.isEnabled())

    def test_failure_is_not_a_file_queue_failure(self):
        import tts_bridge
        w = self.window
        panel = self.enter()
        panel.set_folder(str(self.folder))
        panel.editor.setPlainText('failed')
        with patch('text_mode.runtime_paths'), patch('text_mode.AppMessageDialog') as dialog, \
                patch('tts_bridge.synthesize', side_effect=tts_bridge.SynthesisError(tts_bridge.FAILED)):
            w.text_generate_button.click()
            self.wait_for_text_job()
            dialog.assert_called_once()
        self.assertEqual(w._text_status, 'エラー')
        self.assertTrue(panel.isEnabled())
        self.assertFalse(w.file_progress_label.isVisible())
        self.assertEqual(self.engine.calls, [])

    def test_languages_themes_and_screenshots(self):
        panel = self.enter()
        previews = Path(os.environ['RVC_TEST_PREVIEW_DIR'])
        for locale in SUPPORTED_LANGUAGES:
            set_language(locale)
            retranslate_tree(self.window)
            languages = panel.controls['language'][1]
            self.assertEqual([languages.itemText(i) for i in range(languages.count())],
                             [tr('自動検出'), '한국어', 'English', '日本語', '中文'])
            self.window._apply_mode_title()
            for dark in (False, True):
                set_dark(dark)
                for engine in range(4):
                    panel.engine.setCurrentIndex(engine)
                    QApplication.processEvents()
                    self.assertEqual(panel.editor.placeholderText(), tr('読み上げたい文章を入力してください。'))
                    def bottom(widget):
                        return widget.mapTo(self.window, QPoint(0, widget.height())).y()
                    self.assertEqual(bottom(panel.editor), bottom(self.window.preset_footer_buttons))
                    self.assertTrue(panel.rect().contains(panel.destination.geometry()))
                    self.assertTrue(panel.rect().contains(panel.top.geometry()))
                    self.assertTrue(panel.top.rect().contains(panel.editor.geometry()))
                    if engine < 3:
                        self.assertLessEqual(abs(bottom(panel.engine) - bottom(self.window.file_algorithm_combo)), 2)
                        self.assertLessEqual(abs(bottom(panel.browse) - bottom(self.window._file_rows()[-1].value_box)), 4)
                    if engine == 2:
                        self.assertLess(bottom(panel.reference), bottom(panel.browse) - panel.browse.height())
                    if locale in ('ko_KR', 'en_US'):
                        self.window.grab().save(str(previews / f'text-{locale}-{dark}-{engine}.png'))
        set_language('ja_JP')
        set_dark(False)


if __name__ == '__main__':
    unittest.main()
