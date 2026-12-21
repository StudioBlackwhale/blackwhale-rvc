"""Check the generated wheel in a clean, non-installed directory on Windows."""
import argparse
import base64
import csv
import ctypes
from fractions import Fraction
import hashlib
import importlib
import importlib.metadata
import io
import json
import math
from pathlib import Path, PureWindowsPath
import re
import struct
import sys
import zipfile

VERSION = '17.0.1+blackwhale.lgpl1'
ABI = {'libavutil': (60, 8, 100), 'libavcodec': (62, 11, 100),
       'libavformat': (62, 3, 100), 'libavdevice': (62, 1, 100),
       'libavfilter': (11, 4, 100), 'libswscale': (9, 1, 100),
       'libswresample': (6, 1, 100)}
AUDIO = [
    ('wav', 'pcm_s16le'), ('flac', 'flac'), ('wav', 'pcm_s24le'),
    ('wav', 'pcm_f32le'), ('mp3', 'libmp3lame'), ('ipod', 'aac'),
    ('adts', 'aac'), ('ipod', 'alac'), ('ogg', 'libopus'),
    ('ogg', 'libvorbis'), ('aiff', 'pcm_s16be'), ('aiff', 'pcm_s24be'),
    ('caf', 'pcm_s16le'), ('au', 'pcm_s16be'), ('w64', 'pcm_s16le'),
    ('asf', 'wmav2'), ('ac3', 'ac3'), ('eac3', 'eac3'),
    ('mp2', 'mp2'), ('wv', 'wavpack'), ('tta', 'tta'),
    ('ogg', 'libspeex'), ('amr', 'libopencore_amrnb'),
]


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def verify_and_extract(wheel, dest):
    require(wheel.name == f'av-{VERSION}-cp311-abi3-win_amd64.whl', 'Unexpected wheel filename')
    manifest = json.loads((wheel.parent / 'wheel.json').read_bytes())
    require(hashlib.sha256(wheel.read_bytes()).hexdigest() == manifest['sha256'], 'Bad wheel digest')
    dist_info = f'av-{VERSION}.dist-info'
    with zipfile.ZipFile(wheel) as z:
        names = z.namelist()
        require(len(names) == len(set(n.casefold() for n in names)), 'Duplicate path')
        record = dist_info + '/RECORD'
        rows = list(csv.reader(io.StringIO(z.read(record).decode())))
        require(len(rows) == len(names) and {r[0] for r in rows} == set(names), 'RECORD path mismatch')
        require(rows[-1] == [record, '', ''], 'Unexpected RECORD self-hash')
        for name, digest, length in rows:
            p = PureWindowsPath(name)
            require(not p.anchor and '..' not in p.parts and ':' not in name and '\\' not in name
                    and p.parts[0] in {'av', 'av.libs', dist_info}, f'Bad wheel path {name}')
            if name != record:
                data = z.read(name)
                h = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip('=')
                require((digest, length) == ('sha256=' + h, str(len(data))), f'Invalid RECORD for {name}')
        for n in ('COPYING.GPLv3', 'COPYING.LGPLv3', 'LICENSE.md', 'README.txt'):
            require(z.getinfo(f'{dist_info}/licenses/ffmpeg/{n}').file_size > 100, f'Missing {n}')
        require(z.getinfo(f'{dist_info}/licenses/LICENSE.txt').file_size > 100, 'Missing PyAV license')
        dest.mkdir(exist_ok=False, parents=True)
        z.extractall(dest)
    return manifest


def dll_path(name):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    get_handle = kernel.GetModuleHandleW
    get_handle.argtypes = [ctypes.c_wchar_p]
    get_handle.restype = ctypes.c_void_p
    handle = get_handle(name)
    if handle is None:
        return None
    get_path = kernel.GetModuleFileNameW
    get_path.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32]
    get_path.restype = ctypes.c_uint32
    buf = ctypes.create_unicode_buffer(32768)
    require(0 < get_path(handle, buf, len(buf)) < len(buf), f'Cannot resolve {name}')
    return Path(buf.value).resolve()


def check_runtime(dest, manifest):
    sys.path.insert(0, str(dest))
    import av
    require(Path(av.__file__).resolve().is_relative_to(dest), 'Incorrect PyAV selected')
    require(av.__version__ == importlib.metadata.version('av') == VERSION, 'Version conflict')
    require(av.library_versions == ABI and av.ffmpeg_version_info == '8.0.1', 'Unexpected FFmpeg ABI')
    for lib, meta in av._core.library_meta.items():
        require('LGPL version 3' in meta['license'], f'{lib} has unexpected license')
        require(not re.search(r'--enable-(?:gpl|nonfree|libx264|libx265|libopenh264)\b',
                              meta['configuration']), f'Forbidden configuration for {lib}')
    require(not ({'libx264', 'libx264rgb', 'libx265', 'libopenh264'} & av.codecs_available),
            'Forbidden encoder found')
    for codec in ('h264', 'hevc', 'vp9', 'av1', 'mjpeg', 'png'):
        require(av.Codec(codec, 'r').is_decoder, f'No decoder for {codec}')
    modules = sorted((dest/'av').rglob('*.pyd'))
    require(len(modules) == 50, 'Missing PyAV extensions')
    for path in modules:
        name = '.'.join(path.relative_to(dest).with_suffix('').parts)
        selected = importlib.import_module(name)
        require(Path(selected.__file__).resolve() == path, f'Wrong extension loaded for {name}')
    for name in manifest['libraries']:
        require(dll_path(name) == (dest/'av.libs'/name).resolve(), f'{name} loaded from {dll_path(name)}')
    return av


def encode_audio(av, container, codec):
    rate = 8000 if codec == 'libopencore_amrnb' else 48000
    supported = av.Codec(codec, 'w').audio_rates
    if supported and rate not in supported:
        rate = min(supported, key=lambda r: (abs(r - rate), -r))
    duration = rate // 2
    samples = [round(12000 * math.sin(2 * math.pi * 440 * i / rate)) for i in range(duration)]
    src = av.AudioFrame('s16', layout='mono', samples=duration)
    src.planes[0].update(struct.pack('<' + 'h' * duration, *samples))
    src.sample_rate = rate
    src.pts = 0
    src.time_base = Fraction(1, rate)
    target = io.BytesIO()
    with av.open(target, 'w', format=container) as dest:
        track = dest.add_stream(codec, rate=rate)
        track.layout = 'mono'
        track.codec_context.thread_count = 1
        if codec == 'tta':
            track.codec_context.format = 's16'
        if not codec.startswith('pcm_') and codec not in ('flac', 'alac', 'wavpack', 'tta'):
            track.bit_rate = {'libopencore_amrnb': 12200, 'libspeex': 24000, 'wmav2': 128000,
                              'libopus': 96000, 'libvorbis': 96000}.get(codec, 192000)
        track.codec_context.open()
        for frame in (src, None):
            for pkt in track.encode(frame):
                dest.mux(pkt)
    return target.getvalue(), rate


def decode_audio(av, payload, rate):
    duration = rate // 2
    n = 0
    energy = 0.0
    decoded = bytearray()
    with av.open(io.BytesIO(payload), 'r') as inp:
        rs = av.AudioResampler(format='s16', layout='mono', rate=rate)
        for frame in inp.decode(audio=0):
            for block in rs.resample(frame):
                n += block.samples
                raw = bytes(block.planes[0])[:2 * block.samples]
                decoded.extend(raw)
                energy += sum(x ** 2 for x in memoryview(raw).cast('h'))
    require(duration * .7 < n < duration * 1.4 and energy / n > 1000.0,
            f'Audio check failed: {n} samples')
    return bytes(decoded)


def roundtrip(av, container, codec):
    payload, rate = encode_audio(av, container, codec)
    pcm = decode_audio(av, payload, rate)
    return {'container': container, 'codec': codec, 'bytes': len(payload), 'samples': len(pcm) // 2,
            'sample_rate': rate, 'decoded_pcm_sha256': hashlib.sha256(pcm).hexdigest()}


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('wheel', type=Path)
    p.add_argument('target', type=Path, help='New directory for test extraction')
    p.add_argument('--report', type=Path)
    p.add_argument('--reference-site', action='store_true', help='Treat wheel argument as an existing original PyAV site-packages; no extraction')
    args = p.parse_args()
    target = args.target.resolve()
    if args.reference_site:
        site = args.wheel.resolve(strict=True)
        sys.path.insert(0, str(site))
        import av
        require(Path(av.__file__).resolve().is_relative_to(site) and av.__version__ == '17.0.1',
                'Expected original PyAV 17.0.1')
        baseline = [roundtrip(av, fmt, codec) for fmt, codec in AUDIO]
        with target.open('x', encoding='utf-8') as fp:
            json.dump(baseline, fp, indent=2, sort_keys=True)
        print(f'PASS {len(baseline)} source-wheel audio controls')
        raise SystemExit(0)
    manifest = verify_and_extract(args.wheel, target)
    av = check_runtime(target, manifest)
    audio = [roundtrip(av, fmt, codec) for fmt, codec in AUDIO]
    result = {'version': av.__version__, 'python': list(sys.version_info[:3]),
              'wheel_sha256': manifest['sha256'], 'abi': av.library_versions,
              'origin_checked_dlls': sorted(manifest['libraries']),
              'extension_imports': manifest['extension_count'], 'audio': audio}
    if args.report:
        with args.report.open('x', encoding='utf-8') as stream:
            json.dump(result, stream, indent=2, sort_keys=True)
    print(f'PASS PyAV {av.__version__} on Python {sys.version.split()[0]}, FFmpeg {av.ffmpeg_version_info}')
    print(f"{len(result['origin_checked_dlls'])} loaded DLLs, {result['extension_imports']} extensions, {len(audio)} audio checks")
