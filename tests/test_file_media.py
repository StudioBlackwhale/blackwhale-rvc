"""Real PyAV media tests, with RVC replaced only at the inference boundary."""
from fractions import Fraction
import hashlib
import io
import sys
import tempfile
import threading
import types
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

import av
import numpy as np
import soundfile as sf

import file_media as media
import file_conversion as conversion
from video_fixtures import video_packets


def make_video(path, audio=True, offset=Fraction(0), audio_key='m4a', video_codec='mpeg4', audio_tracks=2,
               playback_flags=False):
    with av.open(str(path), 'w') as out:
        packets = video_packets(out, video_codec)
        if audio:
            for index in range(audio_tracks):
                stream, rate = media.add_audio(out, media.audio_format(audio_key), 48000)
                stream.metadata['title'] = 'silence' if index == 0 else 'voice'
                if playback_flags:
                    stream.disposition = int(index == 1)  # the second audio track is default
                data = np.zeros(48000, dtype='float32') if index == 0 else (
                    np.sin(np.arange(48000) * 2 * np.pi * 440 / 48000) * .2).astype('float32')
                packets.extend(media.audio_packets(stream, data, 48000, rate, offset))
        if playback_flags:
            text = b'1\n00:00:00,150 --> 00:00:00,900\nTEXT\n\n'
            with av.open(io.BytesIO(text), format='srt') as subs:
                stream = out.add_stream_from_template(subs.streams[0])
                stream.disposition = 0x40  # forced subtitle
                for packet in subs.demux(subs.streams[0]):
                    if packet.size:
                        packet.stream = stream
                        packets.append(packet)
        packets.sort(key=lambda p: Fraction(p.dts or 0) * p.time_base)
        for packet in packets:
            out.mux(packet)


def packet_bytes(path, kind, ordinal=0):
    with media.open_input(path) as source:
        stream = [s for s in source.streams if s.type == kind][ordinal]
        return [(hashlib.sha256(bytes(p)).hexdigest(), float(p.pts * p.time_base))
                for p in source.demux(stream) if p.size]


def attach_test_cover(path, audio_key):
    """Add a 2x2 RGB PNG to the real file using its native picture tag."""
    png = bytes.fromhex('89504e470d0a1a0a0000000d4948445200000002000000020802000000fdd49a73'
                        '0000001649444154789c635476ab6060606062606060606000000a6100e5ba7518e2'
                        '0000000049454e44ae426082')
    data = path.read_bytes()
    if audio_key == 'mp3':
        picture = b'\x00image/png\x00\x03\x00' + png
        frame = b'APIC' + len(picture).to_bytes(4, 'big') + bytes(2) + picture
        assert len(frame) < 128  # fits in the last byte of the syncsafe ID3 tag size
        data = b'ID3\x03\x00\x00' + bytes(3) + bytes([len(frame)]) + frame + data
    elif audio_key == 'flac':
        import struct
        picture = (struct.pack('>II', 3, 9) + b'image/png'
                   + struct.pack('>IIIIII', 0, 2, 2, 24, 0, len(png)) + png)
        # Insert a PICTURE metadata block after STREAMINFO, before the remaining metadata.
        assert data[:5] == b'fLaC\x00'
        pos = 8 + int.from_bytes(data[5:8], 'big')
        data = data[:pos] + b'\x06' + len(picture).to_bytes(3, 'big') + picture + data[pos:]
    else:
        def atom(kind, body):
            return (8 + len(body)).to_bytes(4, 'big') + kind + body
        picture = atom(b'covr', atom(b'data', (14).to_bytes(4, 'big') + bytes(4) + png))
        handler = atom(b'hdlr', bytes(8) + b'mdirappl' + bytes(9))
        metadata = atom(b'udta', atom(b'meta', bytes(4) + handler + atom(b'ilst', picture)))
        pos = data.index(b'moov') - 4
        assert int.from_bytes(data[pos:pos + 4], 'big') == len(data) - pos
        data = data[:pos] + atom(b'moov', data[pos + 8:] + metadata)
    path.write_bytes(data)


class MediaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_every_advertised_output_encodes_and_decodes_at_all_model_rates(self):
        for spec in media.audio_formats():
            for rate in (32000, 40000, 44100, 48000):
                with self.subTest(format=spec.key, rate=rate):
                    path = self.root / ('sample-' + str(rate) + '.' + spec.suffix)
                    tone = (np.sin(np.arange(rate) * .05) * .15).astype('float32')
                    media.mux(path, tone, rate, spec.key)
                    decoded = media.decode(path)
                    self.assertTrue(14000 <= len(decoded) <= 19000, (spec.key, len(decoded)))
                    self.assertGreater(np.std(decoded), .01)
                    self.assertFalse(media.preflight(path, spec.key).error)

    def test_input_filter_has_audio_and_video_not_only_original_extensions(self):
        for suffix in ('.wma', '.mka', '.ape', '.wav', '.opus', '.mp4', '.webm', '.mkv', '.aiff', '.amr'):
            self.assertIn(suffix, conversion.INPUT_SUFFIXES)

    def test_extension_is_not_used_to_detect_media(self):
        path = self.root / '한글 日本語 misleading.mp4'
        sf.write(str(path), np.ones(1600) * .1, 16000, format='WAV')
        result = media.preflight(path, 'mp3')
        self.assertFalse(result.error)
        self.assertFalse(result.info.video_codecs)

    def test_video_without_audio_rejected(self):
        path = self.root / 'silent.mp4'
        make_video(path, audio=False)
        self.assertIn('音声トラック', media.preflight(path).error)

    def test_video_defaults_to_second_audio_track_and_can_select_first(self):
        path = self.root / 'two.mp4'
        make_video(path)
        inspected = media.preflight(path)
        self.assertFalse(inspected.error)
        self.assertEqual(inspected.track, 1)
        self.assertEqual(len(inspected.info.tracks), 2)
        self.assertLess(np.max(np.abs(media.decode(path, 0))), .001)
        self.assertGreater(np.std(media.decode(path, inspected.track)), .1)
        self.assertEqual(media.preflight(path, track=0).track, 0)

    def test_video_copy_preserves_video_and_unselected_audio_bytes(self):
        source, target = self.root / 'in.mp4', self.root / 'out.mkv'
        make_video(source, offset=Fraction(1, 4))
        result = media.preflight(source, 'flac', video_format='mkv')
        self.assertFalse(result.error, result.error)
        media.write_result(target, np.zeros(48000, dtype='int16'), 48000, 'flac', source, 1, 'mkv')
        for kind in ('video', 'audio'):
            original = packet_bytes(source, kind)
            copied = packet_bytes(target, kind)
            self.assertEqual([v[0] for v in original], [v[0] for v in copied])
            self.assertTrue(all(abs(a[1] - b[1]) <= .002 for a, b in zip(original, copied)))
        result = media.probe(target)
        self.assertEqual(len(result.tracks), 2)
        self.assertEqual(result.tracks[1].codec, 'flac')
        self.assertAlmostEqual(float(result.tracks[1].start), float(media.probe(source).tracks[1].start), delta=.002)
        self.assertEqual(len(media.decode(target, 1)), 16000)
        self.assertLess(np.max(np.abs(media.decode(target, 1))), .001)

    def test_mp4_aac_works_but_webm_mpeg4_and_mp4_pcm_fail_preflight(self):
        source = self.root / 'in.mp4'
        make_video(source)
        self.assertEqual(media.preflight(source, 'm4a', video_format='mp4').error, '')
        self.assertTrue(media.preflight(source, 'opus', video_format='webm').error)
        self.assertTrue(media.preflight(source, 'wav', video_format='mp4').error)

    def test_mp4_pcm_policy_covers_menu_selected_and_retained_tracks(self):
        source = self.root / 'pcm.mkv'
        make_video(source, audio_key='wav')
        self.assertFalse(any(s.codec.startswith('pcm_') for s in media.container_audio_formats('mp4')))
        self.assertIn('wav', {s.key for s in media.container_audio_formats('mov')})
        for key in ('wav', 'wav24', 'wavfloat'):
            with self.subTest(key=key):
                result = media.preflight(source, key, video_format='mp4', track='all')
                self.assertTrue(result.error)
        # A single AAC replacement would still leave PCM in the other track.
        self.assertTrue(media.preflight(source, 'm4a', video_format='mp4', track=1).error)
        self.assertFalse(media.preflight(source, 'm4a', video_format='mp4', track='all').error)
        self.assertFalse(media.preflight(source, 'wav', video_format='mov', track='all').error)

    def test_webm_vp8_opus_preserves_video_and_replaces_audio(self):
        source, target = self.root / 'in.webm', self.root / 'out.webm'
        # A positive offset avoids the legacy muxer's negative-PTS compensation.
        make_video(source, offset=Fraction(1, 8), audio_tracks=1, audio_key='opus',
                   video_codec='vp8')
        result = media.preflight(source, 'opus', video_format='webm')
        self.assertFalse(result.error, result.error)
        tone = (np.sin(np.arange(48000) * .04) * .15).astype('float32')
        media.write_result(target, tone, 48000, 'opus', source, 0, 'webm')
        self.assertEqual(packet_bytes(source, 'video'), packet_bytes(target, 'video'))
        self.assertGreater(np.std(media.decode(target)), .05)

    def test_webm_opus_does_not_count_decoder_pre_skip_as_silence_or_audio_offset(self):
        for offset in (Fraction(0), Fraction(1, 8)):
            with self.subTest(offset=offset):
                source = self.root / 'source.webm'
                make_video(source, offset=offset, audio_tracks=1, audio_key='opus',
                           video_codec='vp8')
                with media.open_input(source) as src:
                    first = next(src.decode(audio=0))
                    audible_start = first.pts * first.time_base
                audio = media.decode(source, rate=48000)
                # Matroska timecodes are quantized to milliseconds.
                self.assertAlmostEqual(len(audio), 48000, delta=48)
                with patch.object(media, 'audio_packets', wraps=media.audio_packets) as encoder:
                    media.mux(self.root / 'out.webm', audio, 48000, 'opus', source, 0, 'webm')
                self.assertEqual(encoder.call_args.args[4], audible_start)

    def test_h264_mp4_copy_remains_decodable_and_preserves_packets(self):
        self.check_mp4_video_copy('h264')

    def test_hevc_mp4_copy_remains_decodable_and_preserves_packets(self):
        self.check_mp4_video_copy('hevc')

    def check_mp4_video_copy(self, codec):
        source = self.root / (codec + '.mp4')
        make_video(source, video_codec=codec)
        self.assertEqual(media.probe(source).video_codecs, (codec,))
        original = packet_bytes(source, 'video')
        self.assertEqual(len(original), 60)
        # B-frames require decode order to differ from presentation order.
        pts = [p[1] for p in original]
        self.assertNotEqual(pts, sorted(pts))

        def decoded_frames(path):
            with media.open_input(path) as movie:
                return [hashlib.sha256(frame.to_ndarray(format='rgb24')).digest()
                        for frame in movie.decode(video=0)]

        frames = decoded_frames(source)
        self.assertEqual(len(frames), 60)
        for fmt in ('mp4', 'mov', 'mkv', 'ts'):
            with self.subTest(container=fmt):
                target = self.root / ('output.' + fmt)
                checked = media.preflight(source, 'm4a', video_format=fmt)
                self.assertFalse(checked.error, checked.error)
                media.write_result(target, np.zeros(48000, dtype='int16'), 48000, 'm4a', source, 1, fmt)
                # TS changes packet framing (Annex B), MKV rounds to ms. In all
                # cases compare decoded images and presentation order/timing.
                copied = packet_bytes(target, 'video')
                self.assertEqual(len(copied), len(original))
                self.assertEqual(decoded_frames(target), frames)
                for (_, before), (_, after) in zip(original, copied):
                    self.assertAlmostEqual(before - pts[0], after - copied[0][1], delta=.001)
                if fmt in ('mp4', 'mov'):
                    self.assertEqual(original, copied)
                    self.assertEqual(packet_bytes(source, 'audio'), packet_bytes(target, 'audio'))
                self.assertLess(np.max(np.abs(media.decode(target, 1))), .001)

    def test_av1_decoder_only_stream_can_be_copied_without_encoder_lookup(self):
        # libdav1d has no encoder. A template opened for encoding would fail
        # despite all three containers accepting this original AV1 stream.
        source = self.root / 'av1.mp4'
        make_video(source, video_codec='av1', audio_tracks=1)
        original = packet_bytes(source, 'video')
        self.assertEqual(len(original), 24)
        for fmt, audio in (('mp4', 'm4a'), ('mkv', 'flac'), ('webm', 'opus')):
            with self.subTest(container=fmt):
                target = self.root / ('output.' + fmt)
                checked = media.preflight(source, audio, video_format=fmt)
                self.assertFalse(checked.error, checked.error)
                data = (np.sin(np.arange(48000) * .04) * .15).astype('float32')
                media.write_result(target, data, 48000, audio, source, 0, fmt)
                copied = packet_bytes(target, 'video')
                self.assertEqual([p[0] for p in original], [p[0] for p in copied])
                for (_, before), (_, after) in zip(original, copied):
                    self.assertAlmostEqual(before - original[0][1], after - copied[0][1], delta=.001)
                with media.open_input(target) as saved:
                    self.assertEqual(sum(1 for _ in saved.decode(video=0)), 24)
                self.assertGreater(np.std(media.decode(target)), .05)

    def test_decode_keeps_real_timestamp_gaps(self):
        source = self.root / 'gap.mka'
        with av.open(str(source), 'w') as out:
            stream, _ = media.add_audio(out, media.audio_format('wav'), 16000)
            for start in (0, 16000):
                frame = av.AudioFrame.from_ndarray(np.full((1, 1600), 1000, dtype='int16'),
                                                   format='s16', layout='mono')
                frame.sample_rate = 16000
                frame.pts, frame.time_base = start, Fraction(1, 16000)
                for packet in stream.encode(frame):
                    out.mux(packet)
            for packet in stream.encode():
                out.mux(packet)
        audio = media.decode(source)
        self.assertEqual(len(audio), 17600)
        self.assertTrue(np.all(audio[1600:16000] == 0))
        self.assertGreater(np.min(audio[:1600]), .02)
        self.assertGreater(np.min(audio[16000:]), .02)
        self.assertEqual(len(media.decode(source, preview=True)), 3200)

    def test_explicit_attached_picture_disposition_takes_precedence(self):
        stream = types.SimpleNamespace(disposition=0x401)
        self.assertTrue(media.is_cover_art(stream, 'matroska,webm'))
        stream.disposition = types.SimpleNamespace(value=0x400)  # PyAV 17.0 Flag
        self.assertTrue(media.is_cover_art(stream, 'matroska,webm'))
        stream.disposition = 1  # default video, no attached-picture bit
        self.assertFalse(media.is_cover_art(stream, 'mp3'))

    def test_audio_files_with_embedded_cover_art_stay_audio(self):
        samples = np.zeros(16000, dtype='float32')
        for audio_key in ('mp3', 'flac', 'm4a'):
            with self.subTest(audio_key):
                path = self.root / ('album.' + audio_key)
                media.mux(path, samples, 16000, audio_key)
                attach_test_cover(path, audio_key)
                with media.open_input(path) as src:
                    self.assertEqual([s.codec_context.name for s in src.streams.video], ['png'])
                self.assertEqual(media.probe(path).video_codecs, ())
                self.assertEqual(media.preflight(path, 'wav', track='all').video_formats, ('',))
                with self.assertRaisesRegex(media.MediaError, '動画トラック'):
                    media.mux(self.root / 'out.mkv', samples, 16000, 'flac', path, 0, 'mkv')

    def test_mjpeg_video_without_average_frame_rate_stays_video(self):
        path = self.root / 'timed.mkv'
        make_video(path, audio_key='flac', video_codec='mjpeg', audio_tracks=1)
        # Omit Matroska's optional DefaultDuration while preserving all element sizes.
        duration_id = bytes.fromhex('23 e3 83')
        data = path.read_bytes()
        # A template-based mux may already omit it. Verify the demuxed result below.
        if duration_id in data:
            path.write_bytes(data.replace(duration_id, bytes.fromhex('23 e3 84'), 1))
        with media.open_input(path) as src:
            # FFmpeg's unknown 0/0 rate is exposed as None or AVRational.
            rate = src.streams.video[0].average_rate
            if rate is not None:
                self.assertEqual((rate.numerator, rate.denominator), (0, 0))
        self.assertEqual(media.probe(path).video_codecs, ('mjpeg',))
        self.assertFalse(media.preflight(path, 'flac', video_format='mkv').error)

    def test_original_video_format_uses_source_suffix_not_audio_suffix(self):
        targets = conversion.plan_targets(['clip.mkv'], self.root, 'A', 'flac', 'original')
        self.assertEqual(Path(targets[0]).name, 'clip_A.mkv')
        self.assertEqual(Path(conversion.plan_targets(['clip.mp4'], self.root, 'A', 'alac')[0]).suffix, '.m4a')

    def test_malformed_media_and_unavailable_encoder_rejected(self):
        source = self.root / 'bad.wav'
        source.write_bytes(b'bad audio')
        self.assertTrue(media.preflight(source).error)
        sf.write(str(source), np.zeros(1600), 16000)
        self.assertTrue(media.preflight(source, 'made-up').error)

    def test_changed_input_is_rejected(self):
        source = self.root / 'in.wav'
        sf.write(str(source), np.zeros(1600), 16000)
        with patch.object(media, 'fingerprint', side_effect=[(1, 1), (1, 2)]):
            self.assertIn('変更', media.preflight(source).error)

    def test_default_audio_and_forced_subtitle_survive_track_replacement(self):
        source = self.root / 'flags.mkv'
        make_video(source, audio_key='flac', playback_flags=True)
        target = self.root / 'out.mkv'
        data = {i: np.zeros(48000, dtype='float32') for i in range(2)}
        media.write_result(target, data, 48000, 'flac', source, 'all', 'mkv')
        for path in (source, target):
            with media.open_input(path) as container:
                self.assertEqual([s.disposition.value & 1 for s in container.streams.audio], [0, 1])
                self.assertTrue(container.streams.subtitles[0].disposition.value & 0x40)

    def test_nonfinite_audio_rejected_before_publication(self):
        source = np.zeros(16000, dtype='float32')
        target = self.root / 'out.wav'
        for value in (np.nan, np.inf, -np.inf):
            source[-1] = value  # already encoded one chunk before finding a bad sample
            with self.assertRaises(media.MediaError):
                media.write_result(target, source, 16000, 'wavfloat')
            self.assertEqual(list(self.root.iterdir()), [])

    def test_cancel_and_write_failure_leave_no_partial_or_overwritten_file(self):
        target = self.root / 'out.wav'
        target.write_bytes(b'original')
        with self.assertRaises(media.MediaError):
            media.write_result(target, np.zeros(1600), 16000, 'wav')
        self.assertEqual(target.read_bytes(), b'original')
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(media.MediaCancelled):
            media.write_result(self.root / 'cancel.wav', np.zeros(1600), 16000, 'wav', cancel=cancel)
        with self.assertRaises(Exception):
            media.write_result(self.root / 'bad.mp4', np.zeros(1600), 16000, 'unknown')
        self.assertEqual([p.name for p in self.root.iterdir()], ['out.wav'])

    def test_preflight_does_not_import_rvc_or_torch(self):
        import ast
        tree = ast.parse(Path(media.__file__).read_text(encoding='utf-8'))
        imports = [node.module or '' for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
        imports += [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
        self.assertFalse(any(name.startswith(('torch', 'infer', 'fairseq')) for name in imports))


class PreparationOrderTests(unittest.TestCase):
    setUp = MediaTests.setUp
    def test_incompatible_or_broken_media_never_loads_the_model(self):
        engine = conversion.FileConversionEngine()
        engine.prepare = MagicMock()
        source = self.root / 'bad.wav'
        source.write_bytes(b'invalid')
        with self.assertRaises(conversion.FileConversionError):
            engine.convert(conversion.FileJob(str(source), str(self.root / 'out.wav')),
                           conversion.FileSettings('fake'))
        source = self.root / 'video.mp4'
        make_video(source)
        with self.assertRaises(conversion.FileConversionError):
            engine.convert(conversion.FileJob(str(source), str(self.root / 'out.webm')),
                           conversion.FileSettings('fake', output_format='opus', video_format='webm'))
        engine.prepare.assert_not_called()

    def test_waiting_job_rejects_source_replaced_after_output_was_planned(self):
        source = self.root / 'pending.mkv'
        make_video(source, audio_tracks=1, audio_key='flac')
        prior = media.probe(source)
        target = self.root / 'out.mkv'
        job = conversion.FileJob(str(source), str(target), 'all', source_stamp=prior.stamp)
        # Replace video with a playable audio-only file after the UI chose MKV.
        replacement = self.root / 'new.flac'
        sf.write(str(replacement), np.zeros(16000), 16000)
        replacement.replace(source)
        engine = conversion.FileConversionEngine()
        engine.prepare = MagicMock()
        with self.assertRaisesRegex(conversion.FileConversionError, '再検査'):
            engine.convert(job, conversion.FileSettings('fake', video_format='mkv', output_format='flac'))
        engine.prepare.assert_not_called()
        self.assertFalse(target.exists())

    def test_bad_synthesis_result_is_not_saved_or_recovered(self):
        source = self.root / 'source.wav'
        sf.write(str(source), np.zeros(16000), 16000)
        module = types.ModuleType('infer.modules.vc')
        module.pipeline = types.SimpleNamespace(input_audio_path2wav={}, cache_harvest_f0=MagicMock())
        engine = conversion.FileConversionEngine()
        engine.prepare = MagicMock()
        engine.target_sr = 48000
        engine.pipeline = MagicMock()
        bad = np.zeros(48000, dtype='float32')
        bad[20] = np.nan
        engine.pipeline.pipeline.return_value = bad
        with patch.dict(sys.modules, {'infer.modules.vc': module}):
            for track in ('all', 0):
                job = conversion.FileJob(str(source), str(self.root / 'out.wav'), track)
                with self.assertRaisesRegex(conversion.FileConversionError, '音声データ'):
                    engine.convert(job, conversion.FileSettings('mock', output_format='wavfloat'))
                self.assertEqual(list(self.root.iterdir()), [source])

    def test_full_decode_failure_after_short_preview_prevents_model_loading(self):
        source = self.root / 'in.wav'
        sf.write(str(source), np.zeros(1600), 16000)
        engine = conversion.FileConversionEngine()
        engine.prepare = MagicMock()
        with patch.object(conversion, 'decode_audio', side_effect=conversion.FileConversionError('late damaged audio')):
            with self.assertRaisesRegex(conversion.FileConversionError, 'late damaged audio'):
                engine.convert(conversion.FileJob(str(source), str(self.root / 'out.wav')), conversion.FileSettings('fake'))
        engine.prepare.assert_not_called()

    def test_destination_failure_prevents_model_loading(self):
        source = self.root / 'in.wav'
        sf.write(str(source), np.zeros(1600), 16000)
        engine = conversion.FileConversionEngine()
        engine.prepare = MagicMock()
        with patch.object(conversion, 'validate_destination', side_effect=OSError('disk full')):
            with self.assertRaisesRegex(OSError, 'disk full'):
                engine.convert(conversion.FileJob(str(source), str(self.root / 'out.wav')), conversion.FileSettings('fake'))
        engine.prepare.assert_not_called()

    def test_late_mux_failure_retains_converted_audio_without_second_inference(self):
        source = self.root / 'in.mp4'
        make_video(source)
        fake_module = types.ModuleType('infer.modules.vc.pipeline')
        fake_module.input_audio_path2wav = {}
        fake_module.cache_harvest_f0 = MagicMock()
        engine = conversion.FileConversionEngine()
        engine.prepare = MagicMock()
        engine.target_sr = 48000
        engine.pipeline = MagicMock()
        engine.pipeline.pipeline.return_value = np.ones(48000, dtype='int16') * 1000
        original_write = conversion.write_result
        def failing_video(target, audio, rate, key, *args):
            if args:
                raise OSError('late video packet failure')
            return original_write(target, audio, rate, key)
        with patch.dict(sys.modules, {'infer.modules.vc.pipeline': fake_module}), \
                patch.object(conversion, 'write_result', side_effect=failing_video):
            with self.assertRaisesRegex(conversion.FileConversionError, '変換済み音声'):
                engine.convert(conversion.FileJob(str(source), str(self.root / 'out.mkv')),
                               conversion.FileSettings('fake', output_format='flac', video_format='mkv'))
        engine.pipeline.pipeline.assert_called_once()
        recovered = list(self.root.glob('*recovered*.wav'))
        self.assertEqual(len(recovered), 1)
        self.assertGreater(np.mean(sf.read(str(recovered[0]))[0]), .02)
        self.assertFalse((self.root / 'out.mkv').exists())
