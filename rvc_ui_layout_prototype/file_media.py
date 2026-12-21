"""Offline media I/O and preflight. Never imports an RVC model or an audio device."""
from dataclasses import dataclass, field
from fractions import Fraction
from functools import lru_cache
import heapq
import itertools
import io
import logging
import os
from pathlib import Path
import shutil
import tempfile

import av
import numpy as np

from error_text import FILE_ACCESS_DENIED, FILE_NOT_FOUND, file_error_text

logger = logging.getLogger(__name__)


class MediaError(Exception):
    pass


class MediaCancelled(Exception):
    pass


def media_error_text(exc):
    """Only return catalog messages. The file list already identifies the source."""
    if isinstance(exc, MediaError):
        return str(exc)
    if isinstance(exc, (av.error.InvalidDataError, EOFError)):
        return '音声データが空か、壊れています。'
    message = file_error_text(exc)
    if message:
        # A path is already provided by the row tooltip, not part of the reason.
        return message.partition(': ')[0].removesuffix('。') + '。'
    if isinstance(exc, FileNotFoundError):
        return FILE_NOT_FOUND + '。'
    if isinstance(exc, PermissionError):
        return FILE_ACCESS_DENIED + '。'
    return '音声処理に失敗しました。詳細はログを確認してください。'


def check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise MediaCancelled()


def is_cover_art(stream, format_name):
    """Identify artwork without assuming that a missing frame rate means a still image."""
    disposition = getattr(stream, 'disposition', None)
    if disposition is not None:
        # PyAV 17.0 exposes Flag, newer versions use IntFlag.
        flags = getattr(disposition, 'value', disposition)
        return bool(flags & 0x0400)  # FFmpeg AV_DISPOSITION_ATTACHED_PIC
    # The bundled PyAV 10 does not expose disposition. These audio-only demuxers
    # create video streams for embedded pictures; the filename extension is irrelevant.
    if format_name in ('mp3', 'flac', 'aiff', 'ape', 'wavpack', 'tta', 'aac'):
        return True
    # FFmpeg's MOV reader creates a synthetic stream for a covr item (no track ID,
    # sample table, or codec tag). A timed JPEG/PNG track has a real track header.
    return ('mov' in format_name.split(',') and stream.id == 0 and stream.frames == 0
            and stream.codec_context.name in ('mjpeg', 'png', 'bmp')
            and stream.codec_context.codec_tag == '\x00' * 4)


@dataclass(frozen=True)
class AudioFormat:
    key: str
    label: str
    suffix: str
    muxer: str
    codec: str
    bitrate: int = 192000


# Explicit muxer/codec pairs, not a list of every codec name (many have no standalone format).
FORMAT_CANDIDATES = (
    AudioFormat('wav', 'WAV / PCM 16-bit', 'wav', 'wav', 'pcm_s16le'),
    AudioFormat('flac', 'FLAC', 'flac', 'flac', 'flac'),
    AudioFormat('wav24', 'WAV / PCM 24-bit', 'wav', 'wav', 'pcm_s24le'),
    AudioFormat('wavfloat', 'WAV / Float 32-bit', 'wav', 'wav', 'pcm_f32le'),
    AudioFormat('mp3', 'MP3', 'mp3', 'mp3', 'libmp3lame'),
    AudioFormat('m4a', 'M4A / AAC', 'm4a', 'ipod', 'aac'),
    AudioFormat('aac', 'AAC / ADTS', 'aac', 'adts', 'aac'),
    AudioFormat('alac', 'M4A / ALAC', 'm4a', 'ipod', 'alac'),
    AudioFormat('opus', 'Opus', 'opus', 'ogg', 'libopus', 96000),
    AudioFormat('ogg', 'OGG / Vorbis', 'ogg', 'ogg', 'libvorbis', 96000),
    AudioFormat('aiff', 'AIFF / PCM 16-bit', 'aiff', 'aiff', 'pcm_s16be'),
    AudioFormat('aiff24', 'AIFF / PCM 24-bit', 'aiff', 'aiff', 'pcm_s24be'),
    AudioFormat('caf', 'CAF / PCM', 'caf', 'caf', 'pcm_s16le'),
    AudioFormat('au', 'AU / PCM', 'au', 'au', 'pcm_s16be'),
    AudioFormat('w64', 'Wave64 / PCM', 'w64', 'w64', 'pcm_s16le'),
    AudioFormat('wma', 'WMA 2', 'wma', 'asf', 'wmav2', 128000),
    AudioFormat('ac3', 'AC-3', 'ac3', 'ac3', 'ac3'),
    AudioFormat('eac3', 'E-AC-3', 'eac3', 'eac3', 'eac3'),
    AudioFormat('mp2', 'MP2', 'mp2', 'mp2', 'mp2'),
    AudioFormat('wv', 'WavPack', 'wv', 'wv', 'wavpack'),
    AudioFormat('tta', 'TTA', 'tta', 'tta', 'tta'),
    AudioFormat('spx', 'Speex', 'spx', 'ogg', 'libspeex', 24000),
    AudioFormat('amr', 'AMR-NB', 'amr', 'amr', 'libopencore_amrnb', 12200),
    AudioFormat('amrwb', 'AMR-WB', 'awb', 'amr', 'libvo_amrwbenc', 23850),
    AudioFormat('gsm', 'GSM', 'gsm', 'gsm', 'libgsm', 13000),
)

VIDEO_FORMATS = ('', 'original', 'mp4', 'mkv', 'mov', 'webm', 'avi', 'ts')
VIDEO_MUXERS = {'mp4': 'mp4', 'mkv': 'matroska', 'mov': 'mov', 'webm': 'webm',
                'avi': 'avi', 'ts': 'mpegts', 'm4v': 'mp4', 'm2ts': 'mpegts'}


@lru_cache(maxsize=1)
def audio_formats():
    result = []
    for spec in FORMAT_CANDIDATES:
        try:
            codec = av.codec.Codec(spec.codec, 'w')
            if codec.type == 'audio' and av.format.ContainerFormat(spec.muxer).is_output:
                result.append(spec)
        except (ValueError, av.error.FFmpegError):
            pass
    return tuple(result)


def audio_format(key):
    for spec in audio_formats():
        if spec.key == key:
            return spec
    raise MediaError('出力音声形式に対応していません: ' + str(key))


def _allowed_audio_codec(muxer, codec):
    # Newer FFmpeg accepts PCM in MP4. Keep the same playback policy for the
    # menu, the preflight and final output, including retained audio tracks.
    return not (muxer == 'mp4' and codec.startswith('pcm_'))


@lru_cache(maxsize=16)
def container_audio_formats(muxer):
    """Ask the bundled muxer, without loading a model or touching source files.

    This filters the menu only. Preflight still checks the source video and all
    retained streams, actual sample rates, and encoded packets together.
    """
    result = []
    for spec in audio_formats():
        if not _allowed_audio_codec(muxer, spec.codec):
            continue
        try:
            with av.logging.Capture(), av.open(io.BytesIO(), mode='w', format=muxer) as output:
                add_audio(output, spec, 48000)
                output.start_encoding()
            result.append(spec)
        except (ValueError, av.error.FFmpegError):
            continue
    return tuple(result)


@lru_cache(maxsize=1)
def input_suffixes():
    # A filter is a convenience, never the compatibility decision. Keep an All files entry.
    extensions = set('wav flac ogg oga mp3 m4a aac opus aif aiff aifc alac wma ac3 eac3 '
                     'dts mka mp2 mp1 ape wv tta caf au snd w64 spx amr awb gsm voc '
                     'mp4 mkv mov webm avi ts mts m2ts m4v mpg mpeg vob flv ogv asf'.split())
    for name in av.formats_available:
        try:
            fmt = av.format.ContainerFormat(name)
            if fmt.is_input:
                extensions.update(ext for ext in fmt.extensions if ext.isalnum())
        except ValueError:
            pass
    return tuple('.' + ext for ext in sorted(extensions))


def fingerprint(path):
    stat = Path(path).stat()
    # Size is also used to reserve output space. File identity catches atomic replacement.
    return stat.st_size, stat.st_mtime_ns, stat.st_dev, stat.st_ino, stat.st_ctime_ns


@dataclass(frozen=True)
class AudioTrack:
    ordinal: int
    index: int
    codec: str
    rate: int
    channels: int
    title: str
    start: Fraction
    duration: float


@dataclass(frozen=True)
class MediaInfo:
    path: str
    stamp: tuple
    tracks: tuple
    video_codecs: tuple
    duration: float


@dataclass(frozen=True)
class Inspection:
    info: object
    track: object
    error: str = ''
    video_formats: object = None


def open_input(path):
    # Local files only; disable nested HTTP/network access in playlist/container inputs.
    if not Path(path).is_file():
        raise MediaError(FILE_NOT_FOUND + '。')
    return av.open(str(path), options={'protocol_whitelist': 'file,pipe', 'err_detect': 'explode'})


def _seconds(timestamp, time_base):
    # Never treat an unknown source clock as seconds. That could change
    # sync or turn a small gap into hours of silence.
    if time_base is None or time_base <= 0:
        raise MediaError('音声のタイムスタンプが不正です。')
    return timestamp * time_base


def _stream_start(stream):
    return _seconds(stream.start_time, stream.time_base) if stream.start_time is not None else Fraction(0)


def probe(path):
    stamp = fingerprint(path)
    try:
        with open_input(path) as source:
            tracks = []
            for ordinal, stream in enumerate(source.streams.audio):
                ctx = stream.codec_context
                start = _stream_start(stream)
                duration = float(_seconds(stream.duration, stream.time_base)) if stream.duration else 0.0
                tracks.append(AudioTrack(ordinal, stream.index, ctx.name, ctx.sample_rate or 0,
                                         ctx.channels, stream.metadata.get('title', ''), start, duration))
            videos = tuple(s.codec_context.name for s in source.streams.video
                           if not is_cover_art(s, source.format.name))
            if not tracks:
                raise MediaError('音声トラックがありません。')
            duration = max(0.0, float(source.duration or 0) / av.time_base)
            return MediaInfo(str(path), stamp, tuple(tracks), videos, duration)
    except MediaError:
        raise
    except Exception as exc:
        raise MediaError(media_error_text(exc)) from exc


def _matroska_opus(stream, format_name):
    return 'matroska' in format_name.split(',') and stream.codec_context.name == 'opus'


@lru_cache(maxsize=64)
def _opus_start(path, stamp, ordinal):
    # Some Matroska demuxers report the first encoded packet's PTS, including
    # Opus pre-skip. Use the actual decoded timestamp on both old and new builds.
    # Keep the packet-copy reader untouched. Cache across output format probes.
    with open_input(path) as source:
        stream = source.streams.audio[ordinal]
        frame = next(source.decode(stream), None)
        if frame is not None and frame.pts is not None:
            return _seconds(frame.pts, frame.time_base)
        return _stream_start(stream)


def decode(path, track=0, rate=16000, preview=False, cancel=None):
    """Decode before model preparation; preserve timestamp gaps instead of closing them."""
    check_cancel(cancel)
    chunks = []
    length = 0
    with open_input(path) as source:
        if not 0 <= track < len(source.streams.audio):
            raise MediaError('音声トラックがありません。')
        stream = source.streams.audio[track]
        stream.codec_context.thread_count = 1
        if stream.codec_context.channels in (1, 2) and not stream.codec_context.layout.channels:
            stream.codec_context.layout = 'mono' if stream.codec_context.channels == 1 else 'stereo'
        origin = _stream_start(stream) if stream.start_time is not None else None
        if _matroska_opus(stream, source.format.name):
            origin = None  # Do not insert pre-skip as silence before the first decoded sample.
        # Matroska usually timestamps each packet in milliseconds. Adjacent
        # rounded times can disagree by nearly one source tick even when the
        # samples are continuous. Keep measuring against the absolute origin
        # so small errors do not accumulate or hide a later discontinuity.
        tick = (stream.time_base or 0) * rate
        coarse_clock = (stream.time_base or 0) * (stream.codec_context.sample_rate or rate) > 1
        resampler = av.AudioResampler(format='flt', layout='mono', rate=rate)

        def append(frame):
            nonlocal length, origin
            data = frame.to_ndarray().reshape(-1)
            if not np.isfinite(data).all():
                raise MediaError('音声データが空か、壊れています。')
            # A short inspection must not allocate a long silent gap just to
            # validate a handful of samples. Full conversion retains the gaps.
            if not preview and frame.pts is not None:
                moment = _seconds(frame.pts, frame.time_base)
                if origin is None:
                    origin = moment
                position = round((moment - origin) * rate)
                if coarse_clock and abs(position - length) < tick:
                    position = length
                if position > length:
                    # Reject pathological timestamp jumps before allocating huge arrays.
                    if position - length > rate * 3600:
                        raise MediaError('音声のタイムスタンプが不正です。')
                    chunks.append(np.zeros(position - length, dtype=np.float32))
                    length = position
                elif position < length:
                    data = data[min(len(data), length - position):]
            chunks.append(data)
            length += len(data)

        for frame in source.decode(stream):
            check_cancel(cancel)
            if not frame.layout.channels and stream.codec_context.layout.channels:
                repaired = av.AudioFrame(format=frame.format.name,
                                         layout=stream.codec_context.layout.name, samples=frame.samples)
                for target, original in zip(repaired.planes, frame.planes):
                    target.update(bytes(original)[:target.buffer_size].ljust(target.buffer_size, b'\0'))
                repaired.sample_rate = frame.sample_rate
                repaired.pts = frame.pts
                if frame.time_base is not None:
                    repaired.time_base = frame.time_base
                frame = repaired
            # PyAV 10's resampler interprets input PTS in sample units, regardless of
            # the frame time base (MP3/ADTS use 1/14112000, MKV uses 1/1000).
            if frame.pts is not None:
                if not frame.sample_rate or frame.sample_rate < 0:
                    raise MediaError('音声のタイムスタンプが不正です。')
                frame.pts = round(_seconds(frame.pts, frame.time_base) * frame.sample_rate)
                frame.time_base = Fraction(1, frame.sample_rate)
            for item in resampler.resample(frame):
                append(item)
            if preview and length >= rate // 2:
                break
        if not preview:
            for item in resampler.resample(None):
                append(item)
    if not length:
        raise MediaError('音声データが空か、壊れています。')
    return np.concatenate(chunks).astype(np.float32, copy=False)


def video_muxer(source, video_format):
    key = Path(source).suffix.lower().lstrip('.') if video_format == 'original' else video_format
    if key not in VIDEO_MUXERS:
        raise MediaError('元の動画形式で保存できません。MP4 または MKV を選択してください。')
    return VIDEO_MUXERS[key], key


def output_suffix(source, audio_key, video_format=''):
    return video_muxer(source, video_format)[1] if video_format else audio_format(audio_key).suffix


def encoder_rate(spec, rate):
    if spec.key in ('amr', 'gsm'):
        return 8000
    if spec.key == 'amrwb':
        return 16000
    supported = av.codec.Codec(spec.codec, 'w').audio_rates
    if not supported or rate in supported:
        return rate
    return min(supported, key=lambda candidate: (abs(candidate - rate), -candidate))


def add_audio(output, spec, rate):
    rate = encoder_rate(spec, rate)
    stream = output.add_stream(spec.codec, rate=rate)
    stream.codec_context.thread_count = 1
    stream.layout = 'mono'
    if spec.codec == 'tta':
        stream.codec_context.format = 's16'
    if not spec.codec.startswith('pcm_') and spec.codec not in ('flac', 'alac', 'wavpack', 'tta'):
        stream.bit_rate = spec.bitrate
    stream.codec_context.open()
    return stream, rate


def audio_packets(stream, audio, source_rate, output_rate, start=Fraction(0), cancel=None):
    data = np.asarray(audio)
    resampler = av.AudioResampler(format=stream.codec_context.format.name, layout='mono', rate=output_rate)
    position = round(start * output_rate)
    for offset in range(0, len(data), 8192):
        check_cancel(cancel)
        chunk = data[offset:offset + 8192].astype(np.float32)
        if not np.isfinite(chunk).all():
            raise MediaError('音声データが空か、壊れています。')
        if np.issubdtype(data.dtype, np.integer):
            chunk /= 32768.0
        frame = av.AudioFrame.from_ndarray(chunk.reshape(1, -1), format='flt', layout='mono')
        frame.sample_rate = source_rate
        frame.pts, frame.time_base = offset, Fraction(1, source_rate)
        for converted in resampler.resample(frame):
            converted.pts, converted.time_base = position, Fraction(1, output_rate)
            position += converted.samples
            yield from stream.encode(converted)
    for converted in resampler.resample(None):
        converted.pts, converted.time_base = position, Fraction(1, output_rate)
        position += converted.samples
        yield from stream.encode(converted)
    yield from stream.encode(None)


def copied_packets(source, mapping, preview=False, cancel=None):
    first = None
    for packet in source.demux([s for s in source.streams if s.index in mapping]):
        check_cancel(cancel)
        # An empty packet flushes the decoder. Real H.264 keyframes at the
        # start of an MKV with B-frames can have a PTS but no DTS. Preserve
        # their decode order and let the muxer derive the missing DTS.
        if not packet.size:
            continue
        if preview:
            stamp = packet.dts if packet.dts is not None else packet.pts
            if stamp is not None:
                moment = _seconds(stamp, packet.time_base)
                if first is None:
                    first = moment
                if moment - first > 1:
                    break
        packet.stream = mapping[packet.stream.index]
        yield packet


def _copy_stream_properties(original, target):
    target.metadata.update(original.metadata)
    # The codec template and metadata dictionary omit playback flags, including
    # default audio, forced subtitles and attached pictures.
    disposition = getattr(original, 'disposition', None)
    if disposition is not None:
        target.disposition = int(getattr(disposition, 'value', disposition))


def mux(path, audio, rate, audio_key, source_path=None, track=0, video_format='', preview=False, cancel=None):
    """Copy video/subtitles; replace a selected track or all tracks. No video transcoding."""
    check_cancel(cancel)
    spec = audio_format(audio_key)
    fmt = video_muxer(source_path, video_format)[0] if video_format else spec.muxer
    if not _allowed_audio_codec(fmt, spec.codec):
        raise MediaError('出力音声形式に対応していません: ' + str(audio_key))
    source = open_input(source_path) if video_format else None
    try:
        with av.open(str(path), 'w', format=fmt) as output:
            mapping = {}
            replacements = []
            start = Fraction(0)
            actual_rate = encoder_rate(spec, rate)
            if source is not None:
                if not any(not is_cover_art(s, source.format.name) for s in source.streams.video):
                    raise MediaError('動画トラックがありません。音声のみを選択してください。')
                selected = {s.index: n for n, s in enumerate(source.streams.audio)
                            if track == 'all' or n == track}
                output.metadata.update(source.metadata)
                for original in source.streams:
                    check_cancel(cancel)
                    if original.index in selected:
                        replacement, actual_rate = add_audio(output, spec, rate)
                        _copy_stream_properties(original, replacement)
                        start = _stream_start(original)
                        if _matroska_opus(original, source.format.name):
                            start = _opus_start(str(source_path), fingerprint(source_path), selected[original.index])
                        data = audio[selected[original.index]] if track == 'all' else audio
                        replacements.append((replacement, data, actual_rate, start))
                    elif original.type in ('video', 'audio', 'subtitle'):
                        if original.type == 'audio' and not _allowed_audio_codec(fmt, original.codec_context.name):
                            raise MediaError('出力音声形式に対応していません: ' + original.codec_context.name)
                        if hasattr(output, 'add_stream_from_template'):
                            # PyAV otherwise looks up a video encoder even for packet copy.
                            # Keep the input codec context for audio, subtitles and video.
                            clone = output.add_stream_from_template(original, opaque=True)
                        else:  # PyAV 10
                            clone = output.add_stream(template=original)
                        _copy_stream_properties(original, clone)
                        mapping[original.index] = clone
                    else:
                        raise MediaError('この動画にはコピーできない追加ストリームがあります。音声のみを選択してください。')
            else:
                replacement, actual_rate = add_audio(output, spec, rate)
                replacements.append((replacement, audio, actual_rate, start))
            # Writes the container header now, before any RVC work in the preflight path.
            output.start_encoding()
            copied = copied_packets(source, mapping, preview, cancel) if mapping else iter(())
            streams = [copied] + [audio_packets(s, data, rate, sr, start, cancel)
                                  for s, data, sr, start in replacements]
            def timed(packets):
                # A missing DTS precedes the next known decode timestamp.
                # Do not sort B-frames by PTS or change the packet itself.
                moment = float('-inf')
                for packet in packets:
                    if packet.dts is not None:
                        moment = _seconds(packet.dts, packet.time_base)
                    elif packet.pts is not None:
                        _seconds(packet.pts, packet.time_base)  # validate but retain decode order
                    yield (moment, next(sequence), packet)
            sequence = itertools.count()
            for _, _, packet in heapq.merge(*(timed(packets) for packets in streams)):
                output.mux(packet)
    finally:
        if source is not None:
            source.close()


@dataclass(frozen=True)
class _FormatProbe:
    info: MediaInfo
    # The result belongs to the source (including its fingerprint), not to
    # this particular request. An interrupted probe must never be cached.
    cancel: object = field(compare=False, repr=False)


@lru_cache(maxsize=64)
def _compatible_video_formats(request):
    """Check actual muxers off the GUI thread, sharing only completed probes."""
    info, cancel = request.info, request.cancel
    path = info.path
    if not info.video_codecs:
        return ('',)
    allowed = ['']
    samples = {t.ordinal: np.zeros(12000, dtype=np.float32) for t in info.tracks}
    with tempfile.TemporaryDirectory(prefix='rvc-container-check-') as folder:
        for key in VIDEO_FORMATS[1:]:
            check_cancel(cancel)
            try:
                fmt, suffix = video_muxer(path, key)
                candidates = container_audio_formats(fmt)
                spec = next((s for k in ('m4a', 'flac', 'opus', 'wav')
                             for s in candidates if s.key == k), next(iter(candidates), None))
                if spec is None:
                    continue
                mux(Path(folder) / ('check.' + suffix), samples, 48000, spec.key,
                    path, 'all', key, preview=True, cancel=cancel)
                allowed.append(key)
            except (MediaError, ValueError, av.error.FFmpegError):
                continue
    check_cancel(cancel)
    return tuple(allowed)


def preflight(path, audio_key='wav', rate=0, video_format='', track=None, cancel=None):
    info = None
    chosen = track
    compatible = None
    testing_output = False
    try:
        check_cancel(cancel)
        info = probe(path)
        check_cancel(cancel)
        if not info.video_codecs:
            video_format = ''
        if track == 'all':
            compatible = _compatible_video_formats(_FormatProbe(info, cancel))
        if chosen is None:
            chosen = 1 if info.video_codecs and len(info.tracks) > 1 else 0
        for ordinal in (range(len(info.tracks)) if chosen == 'all' else (chosen,)):
            decode(path, ordinal, preview=True, cancel=cancel)
        check_cancel(cancel)
        # Model rate is not known until model loading; check all supported RVC model rates.
        rates = (rate,) if rate else (32000, 40000, 48000)
        with tempfile.TemporaryDirectory(prefix='rvc-media-check-') as folder:
            for source_rate in rates:
                check_cancel(cancel)
                sample = np.zeros(source_rate // 4, dtype=np.float32)
                if chosen == 'all' and video_format:
                    sample = {t.ordinal: sample for t in info.tracks}
                testing_output = True
                mux(Path(folder) / ('check.' + output_suffix(path, audio_key, video_format)),
                    sample, source_rate, audio_key, path, chosen,
                    video_format, preview=True, cancel=cancel)
                testing_output = False
        if fingerprint(path) != info.stamp:
            raise MediaError('検査中に入力ファイルが変更されました。再検査してください。')
        return Inspection(info, chosen, video_formats=compatible)
    except MediaCancelled:
        raise
    except Exception as exc:
        if not isinstance(exc, MediaError) or exc.__cause__:
            logger.warning('Media inspection failed for %s', path, exc_info=True)
        message = media_error_text(exc)
        # Input, permission and disk errors are not format incompatibilities.
        if testing_output and video_format and not isinstance(exc, OSError):
            message = ('この動画と出力形式の組み合わせでは保存できません。'
                       'MKV と FLAC、MP4 と AAC、または音声のみを選択して再検査してください。\n{error}').format(error=message)
        return Inspection(info, chosen or 0, message, compatible)


def validate_destination(path, required=0):
    parent = Path(path).parent
    parent.mkdir(parents=True, exist_ok=True)
    if Path(path).exists():
        raise MediaError('出力ファイルが既に存在します: ' + str(path))
    with tempfile.TemporaryFile(dir=parent):
        pass
    if shutil.disk_usage(parent).free < required + 16 * 1024 * 1024:
        raise MediaError('保存先の空き容量が不足しています。')


def write_result(target, audio, rate, audio_key, source_path=None, track=0, video_format='', cancel=None):
    target = Path(target)
    # Exclusive final publication: never replace an original or a concurrently created file.
    validate_destination(target)
    fd, temporary = tempfile.mkstemp(prefix='.rvc-', suffix=target.suffix, dir=target.parent)
    os.close(fd)
    try:
        mux(temporary, audio, rate, audio_key, source_path, track, video_format, cancel=cancel)
        check_cancel(cancel)
        if os.name == 'nt':
            os.rename(temporary, target)
            temporary = None
        else:
            os.link(temporary, target)
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            except OSError:
                # Preserve the original failure/cancellation or completed link.
                logger.warning('Could not clean up temporary output', exc_info=True)
