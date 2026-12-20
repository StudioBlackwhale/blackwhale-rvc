"""Real Matroska timestamps and H.264 packet order, without loading a voice model."""
from fractions import Fraction
from pathlib import Path
import tempfile
import unittest

import av
import numpy as np

import file_media as media


def _movie(path):
    with av.open(str(path), 'w') as output:
        video = output.add_stream('libx264', rate=30)
        video.codec_context.thread_count = 1
        video.width = video.height = 64
        video.pix_fmt = 'yuv420p'
        video.options = {'bf': '3', 'g': '90'}
        packets = []
        for i in range(60):
            picture = np.full((64, 64, 3), i * 3, dtype='uint8')
            frame = av.VideoFrame.from_ndarray(picture, format='rgb24')
            frame.pts = i
            packets.extend(video.encode(frame))
        packets.extend(video.encode(None))
        audio, rate = media.add_audio(output, media.audio_format('m4a'), 48000)
        tone = (np.sin(np.arange(96000) * 2 * np.pi * 440 / 48000) * .2).astype('float32')
        packets.extend(media.audio_packets(audio, tone, 48000, rate))
        for packet in sorted(packets, key=lambda p: (p.dts or 0) * p.time_base):
            output.mux(packet)


def _packets(path):
    with media.open_input(path) as source:
        # Include real packets lacking a DTS, even if the implementation omits them.
        return [(bytes(p), p.pts * p.time_base, p.is_keyframe)
                for p in source.demux(video=0) if p.size]


def _continuous_audio(path, rate):
    # This particular fixture is continuous. Use decoder sample order as ground truth.
    resampler = av.AudioResampler(format='flt', layout='mono', rate=rate)
    chunks = []
    with media.open_input(path) as source:
        for frame in source.decode(audio=0):
            frame.pts = None
            chunks.extend(item.to_ndarray().ravel() for item in resampler.resample(frame))
        chunks.extend(item.to_ndarray().ravel() for item in resampler.resample(None))
    return np.concatenate(chunks)


class MatroskaTimingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name)
        cls.source = cls.root / 'bframes.mkv'
        _movie(cls.source)

    def test_remux_keeps_first_keyframe_and_every_real_packet(self):
        original = _packets(self.source)
        self.assertEqual(len(original), 60)
        with media.open_input(self.source) as source:
            first = next(source.demux(video=0))
            self.assertTrue(first.is_keyframe and first.size)
            self.assertIsNone(first.dts)
        with media.open_input(self.source) as source:
            audio = source.streams.audio[0]
            source_start = audio.start_time * audio.time_base
        expected_onset = source_start + Fraction(1, 4) - original[0][1]
        for ext, key in (('mkv', 'flac'), ('mkv', 'm4a'), ('mp4', 'm4a')):
            with self.subTest(container=ext, key=key):
                checked = media.preflight(self.source, key, video_format=ext, track='all')
                self.assertFalse(checked.error, checked.error)
                self.assertIn(ext, checked.video_formats)
                target = self.root / (key + '.' + ext)
                converted = {0: np.zeros(96000, dtype='float32')}
                converted[0][12000:14400] = .5 * np.sin(np.arange(2400) * 2 * np.pi * 1000 / 48000)
                media.write_result(target, converted, 48000, key, self.source, 'all', ext)
                with media.open_input(target) as saved:
                    self.assertEqual(sum(1 for _ in saved.decode(video=0)), 60)
                copied = _packets(target)
                self.assertEqual([p[0] for p in copied], [p[0] for p in original])
                self.assertTrue(copied[0][2])
                # Muxers may shift both streams together when the input has
                # negative timestamps. Check frame spacing and actual A/V sync.
                for before, after in zip(original, copied):
                    self.assertAlmostEqual(float(before[1] - original[0][1]),
                                           float(after[1] - copied[0][1]), delta=.001)
                with media.open_input(target) as saved:
                    audio = saved.streams.audio[0]
                    start = audio.start_time * audio.time_base
                signal = media.decode(target, rate=48000)
                marker = np.flatnonzero(np.abs(signal) > .25)[0]
                onset = float(start - copied[0][1]) + marker / 48000
                self.assertAlmostEqual(onset, float(expected_onset), delta=.002)

    def test_preview_stops_early_without_throwing_away_the_keyframe(self):
        with media.open_input(self.source) as source:
            video = source.streams.video[0]
            preview = list(media.copied_packets(source, {video.index: video}, preview=True))
            self.assertTrue(preview[0].is_keyframe)
            self.assertTrue(24 <= len(preview) < 40)
            self.assertTrue(all(p.size for p in preview))

    def test_millisecond_rounding_neither_inserts_silence_nor_cuts_aac(self):
        for rate in (16000, 48000):
            with self.subTest(rate=rate):
                expected = _continuous_audio(self.source, rate)
                np.testing.assert_array_equal(media.decode(self.source, rate=rate), expected)

    def test_real_gap_with_rounded_packet_times_is_kept_once(self):
        path = self.root / 'gap.mka'
        with av.open(str(path), 'w') as output:
            stream, _ = media.add_audio(output, media.audio_format('wav'), 48000)
            samples = np.full((1, 1024), 2048, dtype='int16')
            # Six frames last exactly 128 ms. Each 1024-sample frame is 21 1/3 ms.
            for i in range(12):
                frame = av.AudioFrame.from_ndarray(samples, format='s16', layout='mono')
                frame.sample_rate = 48000
                frame.time_base = Fraction(1, 48000)
                frame.pts = i * 1024 + (12000 if i >= 6 else 0)
                for packet in stream.encode(frame):
                    output.mux(packet)
            for packet in stream.encode(None):
                output.mux(packet)
        decoded = media.decode(path, rate=48000)
        np.testing.assert_array_equal(decoded, np.r_[np.full(6144, 1/16), np.zeros(12000),
                                                     np.full(6144, 1/16)])
        self.assertEqual(len(media.decode(path, rate=48000, preview=True)), 12288)
