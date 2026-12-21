"""Session-only Chatterbox speech and current RVC settings, with no sound devices."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np
import soundfile as sf
from PySide6.QtWidgets import QApplication

from configs import compute_backend
from tts_options import TtsOptions
from tts_take import SpeechTake
import tts_bridge
import test_text_mode as fixtures


def speech(request, folder, abort, progress):
    path = folder / 'speech.wav'
    wave = np.tile(np.array([0, .2, -.4, .5, -.1, 1.02], dtype='float32'), 12500)
    sf.write(path, wave, 24000, subtype='FLOAT')
    progress(99)
    return path


class OriginalTests(unittest.TestCase):
    def setUp(self):
        self.panel = fixtures.BundledTextModeTests.open_panel(self, development=True)
        self.panel.editor.setPlainText('今日は雨です。')
        self.panel.advanced = TtsOptions(.65, True, '今日は = きょうは')
        self.addCleanup(self.panel.replace_take, None)
        checked = patch('text_mode.runtime_paths')
        checked.start()
        self.addCleanup(checked.stop)
        mock = patch('tts_bridge.synthesize', side_effect=speech)
        self.synth = mock.start()
        self.addCleanup(mock.stop)

    def wait(self):
        fixtures.TextModeTests.wait_for_text_job(self)

    def generate(self):
        self.panel.make_take.click()
        self.assertEqual(self.window._text_job_mode, 'preview')
        self.assertNotIn('/ 2', self.window.file_progress_label.text())
        self.wait()
        self.assertIsNotNone(self.panel.take)
        self.assertTrue(self.panel.take.path.is_file())
        return self.panel.take.path

    def test_tts_and_conversion_actions_have_distinct_localized_hover_help(self):
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QHelpEvent
        from PySide6.QtWidgets import QToolTip
        from ui_i18n import SUPPORTED_LANGUAGES, retranslate_tree, set_language
        w, panel = self.window, self.panel
        app = QApplication.instance()
        old = app.property('tooltipsEnabled')
        self.addCleanup(app.setProperty, 'tooltipsEnabled', old)
        app.setProperty('tooltipsEnabled', True)
        for language in SUPPORTED_LANGUAGES:
            set_language(language)
            retranslate_tree(w)
            w._sync_text_button()
            QApplication.processEvents()
            buttons = (*panel.take_controls, w.text_generate_button)
            self.assertEqual(len(set(b.toolTip() for b in buttons)), len(buttons))
            with patch.object(QToolTip, 'showText') as show:
                for control in buttons:
                    self.assertTrue(control.isVisible())
                    self.assertGreater(len(control.toolTip()), len(control.text()))
                    point = control.rect().center()
                    event = QHelpEvent(QEvent.ToolTip, point, control.mapToGlobal(point))
                    QApplication.sendEvent(control, event)
                    self.assertIs(show.call_args.args[2], control)
                    self.assertTrue(show.call_args.args[1])
                    show.reset_mock()
            if language == 'ko_KR':
                self.assertEqual(panel.take_heading.text(), 'TTS 음성 (변환 전)')
                self.assertEqual([b.text() for b in buttons],
                                 ['생성', '듣기', '저장', 'RVC 변환', 'TTS 생성 + RVC 변환'])
                self.assertIn('다시 읽지', panel.reconvert.toolTip())
                self.assertIn('새로 읽고', w.text_generate_button.toolTip())
                self.assertEqual(w.text_footer_group.layout().count(), 1)
                self.assertEqual(panel.editor.placeholderText(), '읽을 문장을 입력해 주세요.')

    def test_previous_take_tracks_speech_edits_and_reverts(self):
        from ui_i18n import tr
        panel, w = self.panel, self.window
        original = self.generate()
        language = panel.controls['language'][1]
        initial = panel.advanced

        def check(stale):
            self.assertEqual(panel.using_previous_take, stale)
            self.assertEqual(panel.take_heading.text(), tr('前回のTTS音声' if stale else 'TTS音声（変換前）'))
            self.assertEqual(panel.make_take.text(), tr('再生成' if stale else '生成'))
            self.assertEqual(w.footer_status_label.text(), tr('入力を変更しました' if stale else 'TTS音声を生成しました'))
            self.assertEqual(panel.take.path, original)
            self.assertTrue(panel.play_take.isEnabled())
            self.assertTrue(panel.save_take.isEnabled())
            self.assertTrue(panel.reconvert.isEnabled())

        def options(value):
            with patch('text_mode.edit_options', return_value=value):
                panel.edit_advanced.click()

        w._file_row('ピッチ').set_value(10)
        panel.set_folder(str(self.folder))
        options(TtsOptions(initial.cfg, False, initial.dictionary))
        check(False)
        panel.editor.setPlainText('新しい文章')
        check(True)
        panel.editor.setPlainText('今日は雨です。')
        check(False)
        language.setCurrentIndex(language.findData('fr'))
        check(True)
        language.setCurrentIndex(language.findData('auto'))
        check(False)
        panel.expression.set_value(.75)
        check(True)
        panel.expression.set_value(.50)
        check(False)
        panel._set_reference('another.wav')
        check(True)
        panel._set_reference('')
        check(False)
        options(TtsOptions(.4, True, initial.dictionary))
        check(True)
        options(initial)
        check(False)
        options(TtsOptions(initial.cfg, True, '今日は = こんにちは'))
        check(True)
        options(initial)
        check(False)
        self.assertEqual(self.synth.call_count, 1)

    def test_voice_file_reused_under_the_same_name_marks_the_take_stale(self):
        panel = self.panel
        voice = panel.library.save(np.ones(24000, dtype='float32') * .1, 'Test')
        panel._set_reference(voice)
        original = self.generate()
        self.assertFalse(panel.using_previous_take)
        panel.library.delete(voice)
        panel._set_reference('')
        self.assertTrue(panel.using_previous_take)
        new_voice = panel.library.save(np.ones(36000, dtype='float32') * .2, 'Test')
        self.assertEqual(new_voice, voice)
        panel._set_reference(new_voice)
        self.assertTrue(panel.using_previous_take)
        self.assertEqual(panel.take.path, original)
        self.assertEqual(self.synth.call_count, 1)

    def test_previous_take_in_each_locale_and_regenerate(self):
        from ui_i18n import SUPPORTED_LANGUAGES, retranslate_tree, set_language, tr
        panel, w = self.panel, self.window
        original = self.generate()
        panel.editor.setPlainText('새 문장입니다.')
        for code in SUPPORTED_LANGUAGES:
            with self.subTest(code=code):
                set_language(code)
                retranslate_tree(w)
                QApplication.processEvents()
                self.assertEqual(panel.take_heading.text(), tr('前回のTTS音声'))
                self.assertEqual(panel.make_take.text(), tr('再生成'))
                self.assertIn('RVC', panel.take_heading.toolTip())
                self.assertTrue(panel.reconvert.isEnabled())
                for control in (panel.take_heading, panel.make_take):
                    self.assertLessEqual(control.fontMetrics().horizontalAdvance(control.text()),
                                         control.contentsRect().width())
        panel.engine.setCurrentIndex(0)
        self.assertFalse(panel.make_take.isVisible())
        panel.engine.setCurrentIndex(2)
        self.assertTrue(panel.using_previous_take)
        self.assertTrue(w.enter_file_mode())
        self.assertTrue(w.enter_text_mode())
        self.assertTrue(panel.using_previous_take)
        self.assertEqual(self.synth.call_count, 1)
        self.assertNotEqual(self.generate(), original)
        self.assertFalse(panel.using_previous_take)
        self.assertEqual(panel.make_take.text(), tr('生成'))
        self.assertEqual(self.synth.call_args.args[0]['text'], '새 문장입니다.')

    def test_preview_without_model_or_destination_and_reconvert_with_current_preset(self):
        w, panel = self.window, self.panel
        w.clear_selected_preset()
        self.assertFalse(w.text_generate_button.isEnabled())
        self.assertTrue(panel.make_take.isEnabled())
        with patch('text_mode.QFileDialog.getExistingDirectory', side_effect=AssertionError):
            source = self.generate()
        from ui_i18n import tr
        self.assertEqual(w.footer_status_label.text(), tr('TTS音声を生成しました'))
        request = self.synth.call_args.args[0]
        self.assertEqual(request['text'], 'きょうは雨です。')
        self.assertEqual(request['cfg'], .65)
        self.assertTrue(request['keep_warm'])
        self.assertEqual(panel.editor.toPlainText(), '今日は雨です。')
        self.assertFalse(panel.reconvert.isEnabled())
        self.assertFalse(self.engine.calls)
        with patch.object(panel.player, 'toggle') as play:
            panel.play_take.click()
            play.assert_called_once_with(panel.play_take, str(source))
        panel.set_folder(str(self.folder))
        w.select_preset(w.presets[0]['id'])
        panel.editor.clear()
        w._file_row('ピッチ').set_value(14)
        self.assertTrue(panel.reconvert.isEnabled())
        panel.reconvert.click()
        self.assertNotIn('/ 2', w.file_progress_label.text())
        self.wait()
        w._file_row('ピッチ').set_value(9)
        panel.reconvert.click()
        self.wait()
        self.assertEqual([s.pitch for _, s in self.engine.calls], [14, 9])
        self.assertTrue(all(j.source == str(source) for j, _ in self.engine.calls))
        self.assertNotEqual(self.engine.calls[0][0].target, self.engine.calls[1][0].target)
        self.assertEqual(self.synth.call_count, 1)
        self.assertNotIn('きょうは雨です', str(w.ui_state))
        self.assertTrue(w.text_result_button.isVisible())

    def test_full_conversion_then_export_and_replace(self):
        w, panel = self.window, self.panel
        panel.set_folder(str(self.folder))
        w.text_generate_button.click()
        self.wait()
        path = panel.take.path
        self.assertEqual(self.engine.calls[0][0].source, str(path))
        original = path.read_bytes()
        for _ in range(2):
            panel.save_take.click()
        exported = sorted(self.folder.glob('*_TTS*.wav'))
        self.assertEqual(len(exported), 2)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(sf.info(exported[0]).subtype, 'PCM_16')
        data, rate = sf.read(exported[0])
        self.assertEqual((rate, len(data)), (24000, 75000))
        self.assertAlmostEqual(data[3], .5/1.02, places=4)
        self.assertLess(max(data), 1.)
        with self.assertRaises(FileExistsError):
            panel.take.export(exported[0])
        new_path = self.generate()
        self.assertNotEqual(path, new_path)
        self.assertFalse(path.exists())
        w.shutdown_file_conversion()
        self.assertFalse(new_path.exists())
        self.assertTrue(exported[0].exists())

    def test_failed_or_cancelled_synthesis_keeps_previous_original_and_no_pending_file(self):
        w, panel = self.window, self.panel
        path = self.generate()
        panel.editor.setPlainText('Another sentence.')
        with patch('text_mode.AppMessageDialog'):
            self.synth.side_effect = tts_bridge.SynthesisError(tts_bridge.FAILED)
            panel.make_take.click()
            self.wait()
        self.assertEqual(path, panel.take.path)
        def waiting(request, folder, abort, progress):
            abort.wait(2)
            return speech(request, folder, abort, progress)
        self.synth.side_effect = waiting
        panel.make_take.click()
        self.assertFalse(panel.edit_advanced.isEnabled())
        self.assertFalse(panel.play_take.isEnabled())
        pending = w._pending_take.path
        w.text_generate_button.click()
        self.wait()
        self.assertTrue(path.exists())
        self.assertEqual(path, panel.take.path)
        self.assertFalse(pending.parent.exists())
        self.assertTrue(panel.using_previous_take)
        self.assertTrue(panel.play_take.isEnabled())
        self.assertTrue(panel.edit_advanced.isEnabled())
        self.assertEqual(w._text_status, 'キャンセルしました')

    def test_failed_rvc_keeps_synthesis_and_retries_only_conversion(self):
        w, panel = self.window, self.panel
        panel.set_folder(str(self.folder))
        self.engine.fail_names.add('speech.wav')
        with patch('text_mode.AppMessageDialog'):
            w.text_generate_button.click()
            self.wait()
        self.assertFalse(w._text_output)
        self.assertTrue(panel.reconvert.isEnabled())
        self.engine.fail_names.clear()
        panel.reconvert.click()
        self.wait()
        self.assertTrue(Path(w._text_output).exists())
        self.assertEqual(self.synth.call_count, 1)

    def test_release_and_advanced_settings_are_chatterbox_only(self):
        w, panel = self.window, self.panel
        with patch.dict(os.environ, {compute_backend.ENV_BLOCKED:'1'}):
            w._sync_text_button()
            self.assertFalse(panel.make_take.isEnabled())
        w._sync_text_button()
        with patch('tts_bridge.release_warm') as stop, patch('text_mode.edit_options', return_value=TtsOptions()):
            panel.edit_advanced.click()
            self.assertEqual(panel.advanced.cfg, .5)
            stop.assert_called_once()
            panel.engine.setCurrentIndex(0)
            self.assertFalse(panel.make_take.isVisible())
            self.assertFalse(panel.edit_advanced.isVisible())
            self.assertNotIn('cfg', panel.request())
            self.assertEqual(stop.call_count, 2)
            panel.engine.setCurrentIndex(2)
            self.assertTrue(w.enter_file_mode())
            self.assertGreaterEqual(stop.call_count, 3)
        QApplication.processEvents()

    def test_committed_output_keeps_corresponding_take_on_late_cancel(self):
        w, panel = self.window, self.panel
        previous = self.generate()
        candidate = SpeechTake()
        candidate.path.write_bytes(previous.read_bytes())
        w._pending_take = candidate
        w._text_output = str(self.folder/'completed.wav')
        w._text_job_mode = 'full'
        w._on_file_conversion_finished(True)
        self.assertFalse(previous.exists())
        self.assertIs(panel.take, candidate)

    def test_incomplete_wav_is_not_published(self):
        source = self.generate()
        path = self.folder/'original.wav'
        with patch('soundfile.info', side_effect=OSError):
            with self.assertRaises(OSError):
                self.panel.take.export(path)
        self.assertFalse(path.exists())
        self.assertFalse(list(self.folder.glob('.tts-*.wav')))
        self.assertTrue(source.exists())
