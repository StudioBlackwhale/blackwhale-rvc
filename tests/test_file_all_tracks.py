"""All-track media and independent file presets, with no live device/model access."""
from copy import deepcopy
from fractions import Fraction
import os
from pathlib import Path
import tempfile
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

import av
import numpy as np
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QLabel
import file_media as media
import file_conversion as conversion
import test_model_settings as fixtures
from test_file_media import make_video, packet_bytes
from theme_manager import set_dark
from ui_i18n import set_language, retranslate_tree, tr


class AllTrackMediaTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / 'source.mp4'
        make_video(self.source, audio_tracks=3, offset=Fraction(1, 4))

    def engine(self):
        engine = conversion.FileConversionEngine()
        engine._infer_audio = MagicMock(side_effect=lambda audio, source, settings:
                                       (np.full(len(audio) * 3, 2000, dtype='int16'), 48000))
        return engine

    def test_all_tracks_checked_and_only_supported_video_formats_returned(self):
        result = media.preflight(self.source, 'm4a', video_format='mp4', track='all')
        self.assertFalse(result.error, result.error)
        self.assertEqual(result.track, 'all')
        self.assertIn('mp4', result.video_formats)
        self.assertIn('mkv', result.video_formats)
        self.assertNotIn('webm', result.video_formats)
        with patch.object(media, 'decode', wraps=media.decode) as decoder:
            media.preflight(self.source, 'wav', track='all')
            self.assertEqual([call.args[1] for call in decoder.call_args_list], [0, 1, 2])

    def test_video_replaces_every_track_preserves_video_timestamps_and_count(self):
        engine = self.engine()
        target = self.root / 'out.mkv'
        engine.convert(conversion.FileJob(str(self.source), str(target), 'all'),
                       conversion.FileSettings('fake', output_format='flac', video_format='mkv'))
        self.assertEqual(engine._infer_audio.call_count, 3)
        source, output = media.probe(self.source), media.probe(target)
        self.assertEqual(len(output.tracks), 3)
        self.assertEqual([t.codec for t in output.tracks], ['flac'] * 3)
        for i in range(3):
            self.assertAlmostEqual(float(source.tracks[i].start), float(output.tracks[i].start), delta=.002)
            self.assertGreater(float(np.mean(media.decode(target, i))), .05)
        self.assertEqual([x[0] for x in packet_bytes(self.source, 'video')],
                         [x[0] for x in packet_bytes(target, 'video')])
        self.assertFalse(list(self.root.glob('.rvc-tracks-*')))

    def test_audio_only_splits_tracks_and_never_overwrites(self):
        engine = self.engine()
        target = self.root / 'out.wav'
        existing = self.root / 'out_track2.wav'
        existing.write_bytes(b'keep')
        paths = engine.convert(conversion.FileJob(str(self.source), str(target), 'all'),
                               conversion.FileSettings('fake')).splitlines()
        self.assertEqual(len(paths), 3)
        self.assertEqual(existing.read_bytes(), b'keep')
        self.assertIn('out_track2 (2).wav', [Path(p).name for p in paths])
        for p in paths:
            self.assertEqual(len(media.probe(p).tracks), 1)

    def test_single_audio_uses_one_original_target_even_with_video_batch_choice(self):
        import soundfile as sf
        source, target = self.root / 'input.wav', self.root / 'output.wav'
        sf.write(str(source), np.ones(1600) * .1, 16000)
        engine = self.engine()
        result = engine.convert(conversion.FileJob(str(source), str(target), 'all'),
                                conversion.FileSettings('fake', video_format='mp4'))
        self.assertEqual(result, str(target))
        self.assertEqual(engine._infer_audio.call_count, 1)
        self.assertFalse(media.probe(target).video_codecs)

    def test_incompatible_video_rejected_before_inference(self):
        engine = self.engine()
        with self.assertRaises(conversion.FileConversionError):
            engine.convert(conversion.FileJob(str(self.source), str(self.root / 'out.webm'), 'all'),
                           conversion.FileSettings('fake', output_format='opus', video_format='webm'))
        engine._infer_audio.assert_not_called()

    def test_final_mux_failure_recovers_all_tracks(self):
        engine = self.engine()
        original = conversion.write_result
        def fail_video(*args, **kwargs):
            if len(args) > 6 and args[6]:
                raise OSError('test mux failure')
            return original(*args, **kwargs)
        with patch.object(conversion, 'write_result', side_effect=fail_video):
            with self.assertRaisesRegex(conversion.FileConversionError, 'test mux failure'):
                engine.convert(conversion.FileJob(str(self.source), str(self.root / 'out.mkv'), 'all'),
                               conversion.FileSettings('fake', output_format='flac', video_format='mkv'))
        self.assertEqual(len(list(self.root.glob('*recovered_track*.wav'))), 3)
        self.assertEqual(engine._infer_audio.call_count, 3)

    def test_inference_arguments_and_cache_cleanup_are_unchanged(self):
        engine = conversion.FileConversionEngine()
        engine.prepare = MagicMock()
        engine.hubert, engine.net_g, engine.target_sr = 'hubert', 'voice', 40000
        engine.pipeline = MagicMock()
        expected = np.zeros(40000, dtype='int16')
        engine.pipeline.pipeline.return_value = expected
        module = types.ModuleType('infer.modules.vc')
        module.pipeline = types.SimpleNamespace(input_audio_path2wav={}, cache_harvest_f0=MagicMock())
        settings = conversion.FileSettings('model', pitch=5, index_rate=.7, rms_mix_rate=.8, protect=.2)
        with patch.dict(sys.modules, {'infer.modules.vc': module}):
            result, rate = engine._infer_audio(np.ones(16000, dtype='float32') * .1, 'input', settings)
        self.assertIs(result, expected)
        self.assertEqual(rate, 40000)
        args = engine.pipeline.pipeline.call_args.args
        self.assertEqual(args[:3], ('hubert', 'voice', 0))
        # filter_radius: the FileSettings default (smoothing off since 0e0cc59).
        self.assertEqual(args[5:], ([0, 0, 0], 5, 'rmvpe', '', 0.0, 1, 0, 40000, 0, .8, 'v2', .2, None))
        module.pipeline.cache_harvest_f0.cache_clear.assert_called_once()
        disabled = conversion.FileSettings('model', index_path='missing.index', index_rate=0)
        with patch.dict(sys.modules, {'infer.modules.vc': module}):
            engine._infer_audio(np.ones(300, dtype='float32'), 'input', disabled)
        self.assertEqual(engine.pipeline.pipeline.call_args.args[8:10], ('', 0.0))


class FileUiRevisionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.addCleanup(set_dark, False)
        self.w, self.app = self.fixture.window, self.fixture.app
        self.w.show()
        self.w.resize(1020, 820)
        self.app.processEvents()

    def enter(self):
        self.w.enter_file_mode()
        self.addCleanup(self.w.shutdown_file_conversion)
        self.app.processEvents()

    def test_file_presets_separate_from_realtime_models_restore_and_restart(self):
        w = self.w
        self.fixture.general_row().value_box.setValue(4)
        w.on_save_preset_clicked()
        real = deepcopy(w.presets[0]['settings'])
        self.enter()
        self.assertTrue(w.save_settings_button.isEnabled())
        w._file_row('ピッチ').value_box.setValue(12)
        w.file_algorithm_combo.setCurrentText('harvest')
        w._file_row('子音・息の保護').value_box.setValue(70)
        w.backend_controller.reset_mock()
        w.on_save_preset_clicked()
        w.backend_controller.update.assert_not_called()
        self.assertEqual(w.presets[0]['settings'], real)
        w.select_preset('b')
        w._file_row('ピッチ').value_box.setValue(-5)
        w.on_save_preset_clicked()
        w.select_preset('a')
        self.assertEqual(w._file_row('ピッチ').value_box.value(), 12)
        self.assertEqual(w._file_row('子音・息の保護').value_box.value(), 70)
        w._file_row('ピッチ').value_box.setValue(20)
        w.on_restore_settings_clicked()
        self.assertEqual(w._file_row('ピッチ').value_box.value(), 12)
        w.select_preset('b')
        self.assertEqual(w._file_row('ピッチ').value_box.value(), -5)
        w._save_ui_state()
        other = self.fixture.create_window()
        other.enter_file_mode()
        self.addCleanup(other.shutdown_file_conversion)
        self.assertEqual(other._file_row('ピッチ').value_box.value(), -5)
        w.leave_file_mode()
        w.select_preset('a')
        self.assertEqual(self.fixture.general_row().value_box.value(), 4)

    def test_save_failure_keeps_snapshot_and_invalid_fields_restore_safely(self):
        self.enter()
        w = self.w
        w.on_save_preset_clicked()
        before = deepcopy(w.presets)
        w._file_row('ピッチ').value_box.setValue(10)
        with patch.object(fixtures.main_window, '_atomic_write_json', side_effect=OSError('full')), \
                patch.object(fixtures.main_window.AppMessageDialog, 'exec', return_value=0):
            w.on_save_preset_clicked()
        self.assertEqual(w.presets, before)
        w.presets[0]['file_settings']['values']['parameters']['ピッチ'] = float('inf')
        w.on_restore_settings_clicked()
        self.assertEqual(w._file_row('ピッチ').value_box.value(), 0)

    def test_compatible_menu_intersection_and_removed_track_control(self):
        self.enter()
        w = self.w
        self.assertFalse(hasattr(w, 'file_track_combo'))
        info = media.MediaInfo('a.mp4', (1, 1), (), ('h264',), 1)
        w._file_inspections = {
            'a.mp4': media.Inspection(info, 'all', video_formats=('', 'mp4', 'mkv')),
            'b.mp4': media.Inspection(info, 'all', video_formats=('', 'mkv')),
        }
        w._refresh_file_formats()
        self.assertEqual([w.file_video_combo.itemData(i) for i in range(w.file_video_combo.count())], ['', 'mkv'])

    def test_sample_rate_source_in_settings_without_numeric_rate_dropdown(self):
        w = self.w
        output_y = w.audio_output_combo.mapTo(w, QPoint()).y()
        monitor_y = w.audio_monitor_combo.mapTo(w, QPoint()).y()
        self.assertLess(output_y, monitor_y)
        self.assertFalse(w.sample_model_rate_radio.isVisible())
        from program_settings import ProgramSettingsDialog
        dialog = ProgramSettingsDialog(w)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(hasattr(dialog, 'sample_rate_combo'))
        self.assertTrue(dialog.tabs.widget(1).isAncestorOf(dialog.sample_model_rate_radio))
        dialog.sample_device_rate_radio.click()
        dialog.accept()
        self.assertEqual(w._collect_runtime_state()['sample_rate_mode'], 'device')

    def test_layout_localization_and_captures(self):
        w = self.w
        self.enter()
        for language in ('ko_KR', 'en_US', 'ja_JP'):
            for dark in (False, True):
                set_dark(dark)
                set_language(language)
                retranslate_tree(w)
                self.app.processEvents()
                heading = next(x for x in w.file_card_frame.findChildren(QLabel) if x.text() == tr('ファイル'))
                count = w.file_count_label
                def text_baseline(widget):
                    rect, metrics = widget.contentsRect(), widget.fontMetrics()
                    return (widget.mapTo(w, QPoint()).y() + rect.y()
                            + (rect.height() - metrics.height()) // 2 + metrics.ascent())
                self.assertEqual(text_baseline(heading), text_baseline(count))
                self.assertLess(w.file_add_button.mapTo(w, QPoint()).y(),
                                w.file_video_combo.mapTo(w, QPoint()).y())
                self.assertLess(w.file_video_combo.mapTo(w, QPoint()).y(),
                                w.file_rate_combo.mapTo(w, QPoint()).y())
                self.assertFalse(w.file_inspection_label.isVisible())
                self.assertLessEqual(w.file_export_button.mapTo(w, QPoint()).y() + w.file_export_button.height(),
                                     w.file_card_frame.mapTo(w, QPoint()).y() + w.file_card_frame.height())
                folder = Path(os.environ['RVC_TEST_PREVIEW_DIR'])
                folder.mkdir(parents=True, exist_ok=True)
                w.grab().save(str(folder / f'file-{language}-{dark}.png'))
        w.leave_file_mode()
        set_language('ko_KR')
        retranslate_tree(w)
        self.app.processEvents()
        w.grab().save(str(folder / 'realtime.png'))
