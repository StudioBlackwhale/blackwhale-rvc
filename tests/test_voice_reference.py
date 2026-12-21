"""Text to RVC reference storage, capture, and audition without opening hardware."""
from contextlib import ExitStack, contextmanager
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
import soundfile as sf
from PySide6.QtCore import QSignalBlocker, QTimer
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QStyle, QStyleOptionButton

import reference_audio as audio
import reference_ui as ui
import test_text_mode as fixtures
from ui_i18n import SUPPORTED_LANGUAGES, retranslate_tree, set_language, tr


MIC = dict(name='Input', index=5, hostapi_name='Windows WASAPI')
PHONES = dict(name='Phones', index=7, hostapi_name='Windows WASAPI')
OUTPUT = dict(name='Broadcast', index=9, hostapi_name='Windows WASAPI')


@contextmanager
def mock_sounddevice(device):
    # A full sys.modules restore also unloads newly imported NumPy extensions.
    absent = object()
    previous = sys.modules.get('sounddevice', absent)
    sys.modules['sounddevice'] = device
    try:
        yield device
    finally:
        if previous is absent:
            sys.modules.pop('sounddevice', None)
        else:
            sys.modules['sounddevice'] = previous


def hardware():
    sd = MagicMock()
    sd.query_hostapis.return_value = dict(name='Windows WASAPI')
    sd.query_devices.side_effect = lambda i, kind: dict(
        name={5: 'Input', 7: 'Phones', 9: 'Broadcast'}[i], hostapi=1,
        max_input_channels=2, max_output_channels=2, default_samplerate=48000)
    sd.InputStream.return_value.__enter__.return_value.read.side_effect = (
        lambda n: (np.full((n, 2), .25, dtype='float32'), False))
    return sd


class VoiceTests(unittest.TestCase):
    def test_owned_only_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            lib = audio.ReferenceLibrary(td)
            outside = Path(td) / 'outside.wav'
            pcm = np.full(24000, .125, dtype='float32')
            sf.write(str(outside), pcm, audio.RATE)
            original = outside.read_bytes()
            path = lib.save(audio.load_reference(str(outside), None), '테스트')
            another = audio.ReferenceLibrary(td)
            self.assertEqual(another.presets(), {'테스트': path})
            got, rate = sf.read(path)
            self.assertEqual(rate, audio.RATE)
            np.testing.assert_array_equal(got, pcm)
            for name in ('', '     ', '테스트', '..', './hi', 'a:b', 'x\\y', 'abc.', 'a'*49):
                with self.assertRaises(audio.VoiceError):
                    lib.save(pcm, name)
            for action, args in ((lib.delete, (outside,)), (lib.rename, (outside, 'Bad'))):
                with self.assertRaises(audio.VoiceError):
                    action(*args)
            new = lib.rename(path, '声')
            self.assertFalse(Path(path).exists())
            self.assertEqual(another.presets(), {'声': new})
            lib.delete(new)
            self.assertFalse(lib.presets())
            self.assertEqual(outside.read_bytes(), original)

    def test_discard_replacement_and_silent_clip(self):
        lib = audio.ReferenceLibrary(None)
        self.addCleanup(lib.clear_session)
        first = lib.save(np.ones(50))
        self.assertTrue(Path(first).is_file())
        with self.assertRaises(audio.VoiceError):
            lib.save(np.zeros(50))
        self.assertEqual(lib.temporary, first)
        second = lib.save(np.ones(60))
        self.assertFalse(Path(first).exists())
        self.assertFalse(lib.presets())
        lib.clear_session()
        self.assertFalse(Path(second).exists())

    def test_hard_stop_and_overflow_no_playback(self):
        sd = hardware()
        with mock_sounddevice(sd):
            take = audio.Recording(MIC)
            samples = take.run(threading.Event())
            self.assertEqual(len(samples), 10*audio.RATE)
            self.assertEqual(take.peak, .25)
            self.assertEqual(sd.InputStream.call_args.kwargs['device'], MIC['index'])
            stream = sd.InputStream.return_value.__enter__.return_value
            stream.read.side_effect = lambda n: (np.ones((n, 2)), True)
            with self.assertRaises(audio.VoiceError):
                audio.Recording(MIC).run(threading.Event())
        sd.OutputStream.assert_not_called()

    def test_guard_mute_stale_endpoint_and_routes(self):
        sd = hardware()
        with mock_sounddevice(sd):
            for v in ({}, OUTPUT, dict(OUTPUT, index=7), dict(PHONES, missing=True),
                      dict(PHONES, hostapi_name='MME'), dict(PHONES, name='Replaced'),
                      dict(PHONES, name='CABLE In 16ch (VB-Audio Virtual Cable)')):
                with self.assertRaises(audio.VoiceError):
                    audio.play(np.ones(100), v, OUTPUT, 1., threading.Event())
            with self.assertRaises(audio.VoiceError):
                audio.play(np.ones(100), PHONES, OUTPUT, 0., threading.Event())
            stop = threading.Event()
            stop.set()
            audio.play(np.ones(100), PHONES, OUTPUT, 1., stop)
            sd.OutputStream.assert_not_called()
            audio.play(np.ones(audio.RATE, dtype='float32'), PHONES, OUTPUT, .5, threading.Event())
        options = sd.OutputStream.call_args.kwargs
        self.assertEqual(options['device'], PHONES['index'])
        self.assertEqual(options['samplerate'], 48000)
        writes = sd.OutputStream.return_value.__enter__.return_value.write.call_args_list
        frames = np.concatenate([call.args[0] for call in writes])
        self.assertEqual(frames.shape, (48000, 2))
        self.assertAlmostEqual(float(np.mean(frames)), .5, places=4)


class ReferenceUiTests(unittest.TestCase):
    def setUp(self):
        fixtures.TextModeTests.setUp(self)
        self.panel = fixtures.TextModeTests.enter(self)
        self.panel.library = audio.ReferenceLibrary(self.folder)
        self.addCleanup(self.panel.library.clear_session)
        self.panel.engine.setCurrentIndex(2)
        w = self.window
        w.audio_host_apis = [dict(name='Windows WASAPI', index=1)]
        w.audio_devices = [dict(MIC, max_input_channels=2, hostapi=1)]
        for combo, item in ((w.audio_input_combo, MIC), (w.audio_monitor_combo, PHONES),
                            (w.audio_output_combo, OUTPUT)):
            with QSignalBlocker(combo):
                combo.clear()
                combo.addItem(item['name'], item)
        w.monitor_mute_button.setChecked(False)
        self.sd = hardware()
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock_sounddevice(self.sd))
        stack.enter_context(patch.object(ui, 'notice'))

    def wait_until(self, ready):
        end = time.monotonic() + 6
        while not ready() and time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(.01)
        self.assertTrue(ready())
        QApplication.processEvents()

    def test_input_prompt_distinguishes_no_device_from_no_selection(self):
        with patch.object(self.window, '_combo_device_data', return_value={'missing': True}):
            d = ui.ReferenceDialog(self.panel)
            self.addCleanup(d.reject)
            self.assertEqual(d.status.text(), tr('入力デバイスを選択してください。'))
            self.assertFalse(d.record.isEnabled())
            d.device.setCurrentIndex(1)
            self.assertTrue(d.record.isEnabled())
            self.assertEqual(d.status.text(), tr('待機中'))
            d.device.setCurrentIndex(0)
            self.assertEqual(d.status.text(), tr('入力デバイスを選択してください。'))
            self.assertFalse(d.record.isEnabled())
        with patch.object(self.window, 'audio_devices', []):
            empty = ui.ReferenceDialog(self.panel)
            self.addCleanup(empty.reject)
            self.assertEqual(empty.status.text(), tr('入力デバイスが見つかりません'))
            self.assertFalse(empty.record.isEnabled())
        self.sd.InputStream.assert_not_called()

    def test_record_retake_recovery_and_import_fit_each_language(self):
        def check(dialog):
            QApplication.processEvents()
            for item in dialog.findChildren(QLabel) + dialog.findChildren(QPushButton):
                if not item.isVisible() or not item.text():
                    continue
                self.assertTrue(dialog.rect().contains(item.geometry()), item.text())
                space = item.contentsRect().width()
                if isinstance(item, QPushButton):
                    option = QStyleOptionButton()
                    item.initStyleOption(option)
                    space = item.style().subElementRect(QStyle.SE_PushButtonContents, option, item).width()
                    if not item.icon().isNull():
                        space -= item.iconSize().width() + 4
                self.assertGreaterEqual(space, item.fontMetrics().horizontalAdvance(item.text()), item.text())

        self.addCleanup(set_language, 'ja_JP')
        samples = np.full(audio.RATE, .2, dtype='float32')
        for locale in SUPPORTED_LANGUAGES:
            with self.subTest(locale=locale), patch.object(ui.AudioJob, 'start'):
                set_language(locale)
                with patch.object(self.window, '_combo_device_data', return_value={}):
                    d = ui.ReferenceDialog(self.panel)
                try:
                    d.show()
                    check(d)
                    d.device.setCurrentIndex(1)
                    d._completed(samples, '')
                    check(d)
                    d.record.click()
                    d._completed(None, audio.SILENT)
                    self.assertTrue(d.restore_take.isVisible())
                    check(d)
                    d.save_preset.setChecked(True)
                    check(d)
                finally:
                    d.reject()
                    d.deleteLater()
                imported = ui.ReferenceDialog(self.panel, 'sample.wav')
                try:
                    imported.show()
                    imported._completed(samples, '')
                    check(imported)
                    imported.save_preset.setChecked(True)
                    check(imported)
                finally:
                    imported.reject()
                    imported.deleteLater()
        self.sd.InputStream.assert_not_called()
        self.sd.OutputStream.assert_not_called()

    def test_save_mode_describes_what_is_kept_and_retains_draft(self):
        with patch.object(ui.AudioJob, 'start'):
            d = ui.ReferenceDialog(self.panel, 'sample.wav')
            self.addCleanup(d.reject)
            d.show()
            d._completed(np.ones(audio.RATE, dtype='float32'), '')
        height = d.height()
        self.assertFalse(d.name.isVisible())
        self.assertEqual(d.apply_button.text(), tr('一時使用'))
        self.assertTrue(d.apply_button.isEnabled())
        d.save_preset.setChecked(True)
        self.assertTrue(d.name.isVisible())
        self.assertGreater(d.height(), height)
        self.assertEqual(d.name.text(), 'sample')
        self.assertEqual(d.apply_button.text(), tr('保存して使用'))
        d.name.clear()
        self.assertFalse(d.apply_button.isEnabled())
        d.name.setText('draft')
        d.save_preset.setChecked(False)
        self.assertEqual(d.height(), height)
        self.assertEqual(d.apply_button.toolTip(), tr('一時使用'))
        self.assertFalse(d.name.isVisible())
        self.assertTrue(d.apply_button.isEnabled())
        d.save_preset.setChecked(True)
        self.assertEqual(d.name.text(), 'draft')
        d.save_preset.setChecked(False)
        d.apply_button.click()
        self.assertFalse(self.panel.library.presets())
        self.assertTrue(self.panel.library.temporary)

    def test_manager_distinguishes_renaming_from_selecting(self):
        p = self.panel
        saved = p.library.save(np.ones(audio.RATE), 'original')
        d = ui.PresetsDialog(p)
        self.addCleanup(d.reject)
        d.show()
        self.assertFalse(d.empty_hint.isVisible())
        self.assertEqual(d.cancel_button.text(), tr('閉じる'))
        self.assertEqual(d.apply_button.text(), tr('選択した音声を使用'))
        hint = d.change_hint.text()
        d.name.setText('draft')
        self.assertNotEqual(d.change_hint.text(), hint)
        d.apply_button.click()
        self.assertEqual(p.request()['reference'], saved)
        self.assertEqual(list(p.library.presets()), ['original'])

    def test_record_apply_recall_other_engines_and_language(self):
        p = self.panel
        self.assertFalse(p.voice_play.isEnabled())
        d = ui.ReferenceDialog(p)
        self.addCleanup(d.reject)
        d.show()
        self.assertEqual(d.device.currentData(), MIC)
        self.sd.InputStream.assert_not_called()
        self.assertFalse(d.apply_button.isEnabled())
        d.record.click()
        self.wait_until(lambda: d.job.result is None)
        self.assertEqual(len(d.samples), 10*audio.RATE)
        d.preview.click()
        self.wait_until(lambda: d.player.result is None)
        self.assertEqual(self.sd.OutputStream.call_args.kwargs['device'], PHONES['index'])
        d.save_preset.setChecked(True)
        self.assertFalse(d.apply_button.isEnabled())
        d.name.setText('브이')
        d.apply_button.click()
        voice = p.controls['voice'][1]
        saved = p.request()['reference']
        self.assertTrue(Path(saved).exists())
        self.assertEqual(voice.currentText(), '브이')
        self.assertTrue(p.voice_play.isEnabled())
        for idx in (0, 1, 3):
            p.engine.setCurrentIndex(idx)
            self.assertEqual(p.request()['reference'], '')
            self.assertFalse(p.record.isVisible())
            self.assertFalse(p.voice_play.isVisible())
        p.engine.setCurrentIndex(2)
        set_language('ko_KR')
        retranslate_tree(self.window)
        self.assertEqual(voice.currentText(), '브이')
        self.assertEqual(p.request()['reference'], saved)
        self.assertEqual(voice.itemText(0), '기본 음성')
        voice.setCurrentIndex(0)
        self.assertFalse(p.request()['reference'])
        self.assertFalse(p.voice_play.isEnabled())
        ui.notice.assert_not_called()

    def test_managed_rename_delete_confirmation(self):
        p = self.panel
        old = p.library.save(np.ones(24000), 'original')
        p._set_reference(old)
        dialog = ui.PresetsDialog(p)
        self.addCleanup(dialog.reject)
        dialog.show()
        dialog.name.setText('new')
        dialog.rename_button.click()
        self.assertFalse(Path(old).exists())
        new = p.request()['reference']
        self.assertTrue(Path(new).exists())
        self.assertEqual(dialog.items.currentItem().text(), 'new')
        with patch.object(ui, 'AppMessageDialog') as confirm:
            confirm.return_value.exec.return_value = False
            dialog.delete_button.click()
            self.assertEqual(p.request()['reference'], new)
            self.assertTrue(Path(new).exists())
            self.assertIn('new', confirm.call_args.args[1])
            self.assertEqual(confirm.call_args.kwargs['confirm_text'], '削除')
            confirm.return_value.exec.return_value = True
            dialog.delete_button.click()
            self.assertFalse(Path(new).exists())
        self.assertFalse(p.request()['reference'])
        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertFalse(dialog.apply_button.isVisible())
        self.assertFalse(dialog.name.isVisible())
        self.assertTrue(dialog.empty_hint.isVisible())
        self.assertTrue(dialog.cancel_button.isVisible())
        ui.notice.assert_not_called()

    def test_bad_retake_requires_explicit_restore_or_new_recording(self):
        d = ui.ReferenceDialog(self.panel)
        self.addCleanup(d.reject)
        d.show()
        first = np.full(audio.RATE, .2, dtype='float32')
        second = np.full(audio.RATE, .6, dtype='float32')
        def take():
            d.record.click()
            self.wait_until(lambda: d.job.result is None)
        with patch.object(audio.Recording, 'run', side_effect=[
                first, audio.VoiceError(audio.SILENT), None, None, second]):
            take()
            self.assertIs(d.samples, first)
            take()
            ui.notice.assert_called_once_with(d, audio.SILENT)
            self.assertIsNone(d.samples)
            self.assertFalse(d.apply_button.isEnabled())
            self.assertFalse(d.preview.isEnabled())
            self.assertTrue(d.restore_take.isVisible())
            with patch.object(self.panel.library, 'save') as save:
                d.apply()
                save.assert_not_called()
            take()  # Stop before any frames. Preserve only the recoverable take.
            self.assertIsNone(d.samples)
            self.assertFalse(d.apply_button.isEnabled())
            d.restore_take.click()
            self.assertIs(d.samples, first)
            self.assertTrue(d.apply_button.isEnabled())
            self.assertTrue(d.preview.isEnabled())
            self.assertFalse(d.restore_take.isVisible())
            take()
            take()
            self.assertIs(d.samples, second)
            self.assertIsNone(d.previous_take)
            self.assertFalse(d.restore_take.isVisible())
            self.assertTrue(d.apply_button.isEnabled())
        self.sd.InputStream.assert_not_called()
        self.sd.OutputStream.assert_not_called()

    def test_finish_early_and_cancel_during_retake(self):
        p = self.panel
        d = ui.ReferenceDialog(p)
        self.addCleanup(d.reject)
        stream = self.sd.InputStream.return_value.__enter__.return_value
        def read(size):
            time.sleep(.003)
            return np.full((size, 2), .25, dtype='float32'), False
        stream.read.side_effect = read
        d.show()
        d.record.click()
        self.wait_until(lambda: d.capture.frames >= 4800)
        d.record.click()
        self.wait_until(lambda: d.job.result is None)
        self.assertGreater(len(d.samples), 0)
        self.assertLess(len(d.samples), 10*audio.RATE)
        d.record.click()
        self.wait_until(lambda: d.capture.frames > 0)
        d.cancel_button.click()
        self.assertTrue(d.job.stop.is_set())
        self.assertFalse(d.job.thread.is_alive())
        self.assertFalse(p.reference_path)
        self.assertFalse(p.library.presets())
        self.assertFalse(p.library.temporary)
        self.sd.OutputStream.assert_not_called()
        ui.notice.assert_not_called()

    def test_real_buttons_open_modal_cancel_and_import(self):
        p = self.panel
        seen = []
        def cancel():
            d = QApplication.activeModalWidget()
            seen.append(type(d))
            d.reject()
        for action in (p.record, p.manage):
            QTimer.singleShot(50, cancel)
            action.click()
        self.assertEqual(seen, [ui.ReferenceDialog, ui.PresetsDialog])
        self.sd.InputStream.assert_not_called()
        src = str(self.folder / 'sample.wav')
        sf.write(src, np.ones(44100)*.25, 44100)
        def apply_voice():
            d = p._dialog
            if d.job.result is not None:
                QTimer.singleShot(20, apply_voice)
            elif d.apply_button.isEnabled():
                d.apply_button.click()
            else:
                d.reject()
        with patch('text_mode.QFileDialog.getOpenFileName', return_value=(src, '')):
            QTimer.singleShot(50, apply_voice)
            p.reference.click()
        tmp = p.request()['reference']
        self.assertTrue(tmp and Path(tmp).is_file())
        self.assertNotEqual(tmp, src)
        self.assertEqual(sf.info(tmp).samplerate, audio.RATE)
        p.voice_play.click()
        self.wait_until(lambda: p.player.result is None)
        self.assertEqual(self.sd.OutputStream.call_args.kwargs['device'], PHONES['index'])
        self.window.shutdown_file_conversion()
        self.assertFalse(Path(tmp).exists())
        self.assertTrue(Path(src).is_file())
        ui.notice.assert_not_called()

    def test_result_only_in_text_stop_on_switch(self):
        p = self.panel
        w = self.window
        out = str(self.folder / 'result.wav')
        sf.write(out, np.ones(24000)*.25, 24000)
        w._text_output = out
        w._text_status = '変換完了'
        w._render_file_status()
        self.assertTrue(w.text_result_button.isVisible())
        self.assertFalse(w.file_progress_label.isVisible())
        stream = self.sd.OutputStream.return_value.__enter__.return_value
        stream.write.side_effect = lambda data: time.sleep(.01)
        w.text_result_button.click()
        self.wait_until(lambda: stream.write.called)
        self.assertEqual(self.sd.OutputStream.call_args.kwargs['device'], PHONES['index'])
        self.assertTrue(w.enter_file_mode())
        self.assertFalse(w.text_result_button.isVisible())
        self.assertFalse(p.player.thread.is_alive())
        stream.abort.assert_called_once()
        self.assertTrue(w.leave_file_mode())
        self.assertFalse(w.text_result_button.isVisible())
        ui.notice.assert_not_called()
