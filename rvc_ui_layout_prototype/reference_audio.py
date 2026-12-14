"""Local Chatterbox references and device-bound auditions. No Qt, no realtime stream."""
from pathlib import Path
import os
import re
import tempfile
import unicodedata

import numpy as np

from file_conversion import _resample, decode_audio


RATE = 24000
SECONDS = 10
DEVICE_ERROR = 'オーディオデバイスを確認してください。'
MONITOR_ERROR = 'リアルタイム画面で出力とは別のモニタデバイスを選択してください。'
SILENT = '音声が検出されませんでした。録音またはファイルを確認してください。'
INVALID_NAME = '別のプリセット名を入力してください。'
INVALID_AUDIO = '参照音声を読み込めません。'
STORAGE_ERROR = 'プリセットを変更できません。保存先を確認してください。'


class VoiceError(Exception):
    """A localized message safe to display without exposing a path or traceback."""


def validate_audio(samples):
    if not len(samples) or not np.isfinite(samples).all() or not np.any(samples):
        raise VoiceError(SILENT)
    return samples


def load_reference(path, cancel):
    try:
        samples = decode_audio(path, RATE, cancel=cancel)
    except Exception as exc:
        raise VoiceError(INVALID_AUDIO) from exc
    return validate_audio(samples)


class ReferenceLibrary:
    """Only manage our own WAVs. External files never become rename/delete targets."""
    prefix = 'voice-'

    def __init__(self, data_root):
        self.root = Path(data_root) / 'voice_presets' if data_root else None
        self._session = None

    def presets(self):
        if not self.root:
            return {}
        return {p.stem[len(self.prefix):]: str(p)
                for p in sorted(self.root.glob(self.prefix + '*.wav'), key=lambda p: p.name.casefold())
                if p.is_file() and not p.is_symlink() and p.stem.startswith(self.prefix)}

    def _target(self, name):
        name = unicodedata.normalize('NFC', name.strip())
        if (not name or len(name) > 48 or name.endswith('.') or
                re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or
                name.casefold() in {n.casefold() for n in self.presets()}):
            raise VoiceError(INVALID_NAME)
        if not self.root:
            raise VoiceError(STORAGE_ERROR)
        self.root.mkdir(parents=True, exist_ok=True)
        return self.root / (self.prefix + name + '.wav')

    def _owned(self, path):
        if str(path) not in self.presets().values():
            raise VoiceError(STORAGE_ERROR)
        return Path(path)

    def rename(self, path, name):
        old = self._owned(path)
        target = self._target(name)
        # On Windows rename also fails if another window created the target.
        old.rename(target)
        return str(target)

    def delete(self, path):
        self._owned(path).unlink()

    def save(self, samples, name=None):
        import soundfile as sf
        validate_audio(samples)
        if name is None:
            session = tempfile.TemporaryDirectory(prefix='tts-reference-')
            path = Path(session.name) / 'reference.wav'
            try:
                sf.write(str(path), samples, RATE, subtype='FLOAT')
            except Exception:
                session.cleanup()
                raise
            self.clear_session()
            self._session = session
        else:
            path = self._target(name)
            # A partial write must not appear as a usable preset.
            fd, stage = tempfile.mkstemp(dir=self.root, suffix='.tmp')
            os.close(fd)
            try:
                sf.write(stage, samples, RATE, format='WAV', subtype='FLOAT')
                os.rename(stage, path)
            finally:
                Path(stage).unlink(missing_ok=True)
        return str(path)

    @property
    def temporary(self):
        return str(Path(self._session.name) / 'reference.wav') if self._session else ''

    def clear_session(self):
        if self._session:
            self._session.cleanup()
            self._session = None


def _device(sd, selected, direction):
    index = selected.get('index')
    if index is None or index < 0 or selected.get('missing'):
        raise VoiceError(DEVICE_ERROR)
    info = sd.query_devices(index, direction)
    host = sd.query_hostapis(info['hostapi'])['name']
    channels = min(2, int(info['max_' + direction + '_channels']))
    rate = int(round(info['default_samplerate']))
    if (channels < 1 or rate < 1 or info['name'].strip() != selected['name'].strip()
            or selected.get('hostapi_name') != host):
        raise VoiceError(DEVICE_ERROR)
    return dict(device=index, channels=channels, samplerate=rate, dtype='float32')


def check_monitor(monitor, output):
    """Don't silently send previews to PortAudio's default or the broadcast endpoint."""
    name = str(monitor.get('name') or '').strip().casefold()
    other = str(output.get('name') or '').strip().casefold()
    if (monitor.get('missing') or monitor.get('index') is None or not name
            or monitor['index'] == output.get('index') or name == other
            or (other and min(len(name), len(other)) >= 30 and name[:30] == other[:30])
            or any(alias in name for alias in ('sound mapper', 'primary sound driver',
                                                'vb-audio virtual cable', 'blackwhale output',
                                                'blackwhale 16ch', 'cable input', 'cable in 16ch'))):
        raise VoiceError(MONITOR_ERROR)


class Recording:
    """Only the worker writes samples. Qt reads the published prefix to draw the waveform."""
    def __init__(self, device):
        self.device = device
        self.rate = 0
        self.samples = None
        self.frames = 0
        self.peak = 0.

    def run(self, stop):
        import sounddevice as sd
        options = _device(sd, self.device, 'input')
        self.rate = options['samplerate']
        self.samples = np.empty(self.rate * SECONDS, dtype=np.float32)
        if stop.is_set():
            return None
        with sd.InputStream(**options) as stream:
            while self.frames < len(self.samples) and not stop.is_set():
                size = min(max(1, self.rate // 50), len(self.samples) - self.frames)
                data, overflow = stream.read(size)
                if overflow or len(data) != size:
                    raise VoiceError('録音が途切れました。もう一度録音してください。')
                mono = data.mean(axis=1)
                self.samples[self.frames:self.frames + size] = mono
                self.peak = max(self.peak, float(np.abs(data).max()))
                self.frames += size
        return _resample(validate_audio(self.samples[:self.frames]), self.rate, RATE)


def play(source, monitor, output, gain, stop):
    """Play one mono clip using only the explicitly selected monitor's native rate."""
    import sounddevice as sd
    check_monitor(monitor, output)
    if gain <= 0:
        raise VoiceError('モニタのミュートを解除してください。')
    options = _device(sd, monitor, 'output')
    rate = options['samplerate']
    if isinstance(source, np.ndarray):
        mono = _resample(source, RATE, rate)
    else:
        try:
            mono = decode_audio(source, rate, cancel=stop)
        except Exception as exc:
            raise VoiceError('音声ファイルを再生できません。') from exc
    if stop.is_set():
        return
    with sd.OutputStream(**options) as stream:
        step = max(1, rate // 50)
        for start in range(0, len(mono), step):
            if stop.is_set():
                stream.abort()
                break
            block = np.clip(mono[start:start + step] * gain, -1., 1.)
            stream.write(np.repeat(block[:, None], options['channels'], axis=1))
