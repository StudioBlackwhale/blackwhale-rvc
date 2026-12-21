"""Failure paths in offline media processing. All files and inputs are synthetic."""
from contextlib import nullcontext
from pathlib import Path
import os
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

import file_conversion as conversion
import file_media as media
from file_preflight import InspectionRequest
from test_file_media import make_video


class MediaRecoveryEdges(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.addCleanup(media._compatible_video_formats.cache_clear)

    def test_split_export_recovers_only_missing_tracks(self):
        source, target = self.root / 'source.mp4', self.root / 'out.wav'
        make_video(source, audio_tracks=3)
        engine = conversion.FileConversionEngine()
        engine._infer_audio = Mock(side_effect=[
            (np.full(16000, value, dtype=np.int16), 16000) for value in (1000, 2000, 3000)])
        write = conversion.write_result

        def interrupted(path, *args, **kwargs):
            if Path(path).name == 'out_track2.wav':
                raise OSError('test: second save failed')
            return write(path, *args, **kwargs)

        with patch.object(conversion, 'write_result', interrupted):
            with self.assertRaisesRegex(conversion.FileConversionError, 'second save failed') as failure:
                engine.convert(conversion.FileJob(str(source), str(target), 'all'),
                               conversion.FileSettings('fixture'))
        self.assertEqual(engine._infer_audio.call_count, 3)
        names = ['out_track1.wav', 'out_recovered_track2.wav', 'out_recovered_track3.wav']
        self.assertCountEqual([p.name for p in self.root.glob('*.wav')], names)
        for index, name in enumerate(names, 1):
            self.assertIn(name, str(failure.exception))
            samples = media.decode(self.root / name)
            self.assertAlmostEqual(float(samples.mean()), index * 1000 / 32768, places=5)

    def test_cancelled_probe_stops_at_first_format_and_rechecks_next_time(self):
        source = self.root / 'movie.mp4'
        make_video(source)
        stop = threading.Event()

        def cancel_first(*args, **kwargs):
            self.assertIs(kwargs['cancel'], stop)
            stop.set()

        with patch.object(media, 'mux', side_effect=cancel_first) as mux:
            with self.assertRaises(media.MediaCancelled):
                media.preflight(source, track='all', cancel=stop)
            self.assertEqual(mux.call_count, 1)
        first = media.preflight(source, track='all', cancel=threading.Event())
        self.assertFalse(first.error)
        self.assertIn('mkv', first.video_formats)
        with patch.object(media, 'video_muxer', side_effect=AssertionError('probe should be cached')):
            second = media.preflight(source, track='all', cancel=threading.Event())
        self.assertFalse(second.error)
        self.assertEqual(first.video_formats, second.video_formats)

    def test_audio_track_ignores_stale_video_option(self):
        source, target = self.root / 'input.wav', self.root / 'output.wav'
        media.write_result(source, np.zeros(16000), 16000, 'wav')
        request = InspectionRequest(str(source), 0, 'wav', 16000, 'mp4')
        self.assertEqual(request.for_media(media.probe(source)).video_format, '')
        engine = conversion.FileConversionEngine()
        engine._infer_audio = Mock(return_value=(np.ones(16003, dtype=np.int16), 16000))
        result = engine.convert(conversion.FileJob(str(source), str(target), 0),
                                conversion.FileSettings('fixture', video_format='mp4'))
        self.assertEqual(result, str(target))
        self.assertEqual(len(media.decode(target)), 16003)

    def test_cleanup_failure_does_not_mask_cancellation_or_encoder_error(self):
        target = self.root / ('a' * 150 + '.wav')
        for failure in (media.MediaCancelled(), media.MediaError('encoding failed')):
            with self.subTest(error=type(failure)), \
                    patch.object(media, 'mux', side_effect=failure) as mux, \
                    patch.object(media.os, 'unlink', side_effect=PermissionError('busy')), \
                    self.assertLogs(media.logger, 'WARNING'):
                with self.assertRaises(type(failure)) as caught:
                    media.write_result(target, np.zeros(128), 16000, 'wav')
                self.assertIs(caught.exception, failure)
                part = Path(mux.call_args.args[0])
                self.assertEqual(part.parent, self.root)
                self.assertLess(len(part.name), 40)
                self.assertFalse(target.exists())

    def test_missing_clock_reports_bad_timestamps_without_assuming_a_scale(self):
        stream = SimpleNamespace(start_time=None, duration=1, time_base=None,
                                 codec_context=SimpleNamespace())
        source = SimpleNamespace(streams=SimpleNamespace(audio=[stream]))
        with patch.object(media, 'fingerprint', return_value=(1,)), \
                patch.object(media, 'open_input', return_value=nullcontext(source)):
            check = media.preflight('bad-clock.wav')
        self.assertIn('タイムスタンプ', check.error)
        packet = SimpleNamespace(size=1, pts=10, dts=None, time_base=None)
        source = SimpleNamespace(demux=lambda streams: [packet], streams=[])
        with self.assertRaisesRegex(media.MediaError, 'タイムスタンプ'):
            next(media.copied_packets(source, {}, preview=True))

    def test_initialization_does_not_change_process_directory(self):
        engine = conversion.FileConversionEngine()
        fake = SimpleNamespace(Config=Mock())
        with patch.dict(sys.modules, {'configs.config': fake}), patch.object(os, 'chdir') as chdir:
            engine._ensure_runtime()
        chdir.assert_not_called()
        fake.Config.assert_called_once_with()