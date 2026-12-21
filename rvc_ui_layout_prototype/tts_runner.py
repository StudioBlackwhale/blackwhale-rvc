"""Offline TTS child. Run only in the selected engine's isolated environment."""
import json
import os
from pathlib import Path
import re
import sys
import threading

LANGUAGES = {'ko': 'Korean', 'en': 'English', 'ja': 'Japanese', 'zh': 'Chinese'}
MELO_LANGUAGES = {'ko': 'KR', 'en': 'EN', 'ja': 'JP', 'zh': 'ZH'}
MELO_ENGLISH = ('EN-Default', 'EN-US', 'EN-BR', 'EN_INDIA', 'EN-AU')

# Keep the original choices in their existing order. Speech IDs are separate
# from the application locale and use the engine's ISO codes without regions.
BASIC_LANGUAGES = {'auto': '自動検出', 'ko': '한국어', 'en': 'English', 'ja': '日本語', 'zh': '中文'}
CHATTERBOX_LANGUAGES = {
    **BASIC_LANGUAGES,
    'es': 'Español', 'pt': 'Português', 'ru': 'Русский', 'fr': 'Français', 'de': 'Deutsch',
    'ar': 'العربية', 'da': 'Dansk', 'el': 'Ελληνικά', 'fi': 'Suomi', 'he': 'עברית',
    'hi': 'हिन्दी', 'it': 'Italiano', 'ms': 'Bahasa Melayu', 'nl': 'Nederlands',
    'no': 'Norsk', 'pl': 'Polski', 'sv': 'Svenska', 'sw': 'Kiswahili', 'tr': 'Türkçe',
}

# Auto-detection covers only ko/en/ja/zh. Consume URLs as a unit so
# a query string cannot trigger a language switch. Include the closing quote
# in the preceding sentence, even when the period comes before the quote.
_BOUNDARY = re.compile(
    r'''(?P<url>(?i:https?://|www\.)[^\s。！？"“”‘’「」『』（）]*[\w/#%=-])'''
    r'''|(?:[。！？!?؟।]+|\.(?=["'”’」』）)\]\s]|$))["'”’」』）)\]]*''')
_HAN = r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]'
# A short Han heading has no kana of its own. Only borrow the next sentence's
# language at the start of a line, and keep clear Chinese cues in Chinese.
_HEADING = re.compile(_HAN + r'{1,4}。')
_CHINESE_CUE = re.compile(r'[你您们們吗嗎呢吧这這谢謝请請汉语欢说听见]|中文|早上好|[早晚]安|再見|今天')
# Match ASCII versions and filenames separately from surrounding CJK text.
_DOTTED = re.compile(r'[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)+')


def detect_language(text):
    """Prefer explicit script evidence over English names or acronyms."""
    kana = len(re.findall(r'[\u3041-\u3096\u30a1-\u30fa\uff66-\uff9d]', text))
    hangul = len(re.findall(r'[가-힣ㄱ-ㅎㅏ-ㅣ\u1100-\u11ff]', text))
    if hangul or kana:
        return 'ko' if hangul >= kana else 'ja'
    if re.search(_HAN, text):
        return 'zh'
    if re.search(r'[a-zA-Z]', text):
        return 'en'
    return None


def language_runs(text, language):
    """Choose once per sentence before length splitting. Keep adjacent
    sentences together so monolingual narration retains its original pacing."""
    if language != 'auto':
        yield language, text
        return
    previous = None
    for line in text.splitlines():
        pending = []
        active = None
        start = 0
        ends = [m.end() for m in _BOUNDARY.finditer(line) if not m.lastgroup]
        ends.append(len(line))
        for i, end in enumerate(ends):
            part = line[start:end]
            start = end
            if not part.strip():
                continue
            detected = detect_language(part)
            if (i == 0 and i + 1 < len(ends) and _HEADING.fullmatch(part.strip())
                    and not _CHINESE_CUE.search(part)
                    and detect_language(line[end:ends[i + 1]]) == 'ja'):
                detected = 'ja'
            if active and detected and active != detected:
                yield active, ''.join(pending).strip()
                pending.clear()
            active = detected or active
            pending.append(part)
        if pending:
            previous = active or previous or 'ko'
            yield previous, ''.join(pending).strip()


def _phrase_cut(text, limit):
    # Look beyond the limit so "3." at the edge of a window is not mistaken
    # for a complete sentence when the next character is a digit.
    window = text[:limit * 2 + 1]
    sentence = 0
    edge = limit
    for match in _BOUNDARY.finditer(window):
        if match.lastgroup == 'url':
            if match.start() < limit < match.end():
                edge = match.start() or limit
        elif match.end() <= limit:
            sentence = match.end()
    if sentence and sentence >= limit // 3:
        return sentence
    for token in _DOTTED.finditer(window):
        if 0 < token.start() < edge < token.end():
            edge = token.start()
            break
    breaks = list(re.finditer(r'[\s,，、;；،؛]', text[:edge]))
    return breaks[-1].end() if breaks and breaks[-1].end() >= limit // 3 else edge


def phrases(text, limit):
    """Keep short sentences together, split longer input at natural boundaries."""
    if limit < 1:
        raise ValueError('Phrase length must be positive')
    for paragraph in text.splitlines():
        remaining = paragraph.strip()
        while len(remaining) > limit:
            cut = _phrase_cut(remaining, limit)
            yield remaining[:cut].strip()
            remaining = remaining[cut:].strip()
        if remaining:
            yield remaining


def ensure_chinese_dictionary(converter, directory):
    # Chatterbox 0.1.7 uses its snapshot directory as a second Hub cache.
    # Offline this silently leaves both lookup tables empty.
    if converter.word2cj:
        return
    entries = json.loads((Path(directory)/'Cangjie5_TC.json').read_text(encoding='utf-8'))
    for row in entries:
        char, code = row.split('\t')[:2]
        converter.word2cj[char] = code
        converter.cj2word.setdefault(code, []).append(char)
    if not converter.word2cj:
        raise ValueError('Empty Cangjie mapping')


def speech_segments(request, limit):
    for language, line in language_runs(request['text'], request['language']):
        for part in phrases(line, limit):
            yield language, part


def voice_instruction(settings):
    # Only the 1.7B CustomVoice checkpoint accepts delivery instructions.
    options = {
        'style': ('', 'Use a conversational tone.', 'Read as a narrator.'),
        'emotion': ('', 'Speak calmly.', 'Sound happy.', 'Sound sad.', 'Sound angry.'),
        'intonation': ('', 'Use a soft intonation.', 'Use lively intonation.'),
        'tempo': ('', 'Speak slowly.', 'Speak quickly.'),
    }
    hints = [values[settings.get(key, 0)] for key, values in options.items()]
    return ' '.join(hint for hint in hints if hint)


# Only opaque status values cross the process boundary. Never include text,
# voice names, paths or library tracebacks in the error channel.
BUNDLE_ERROR = 72
DEVICE_ERROR = 73
GPU_MEMORY_ERROR = 74


class DeviceSelectionError(RuntimeError):
    pass


def select_device(torch, selection):
    backend = selection.get('backend', 'auto')
    if backend == 'cpu':
        return 'cpu'
    gpu = selection.get('gpu')
    if backend not in ('auto', 'cuda') or not torch.cuda.is_available():
        # Only a development script without a device selection may default to CPU.
        if backend == 'auto' and not gpu:
            return 'cpu'
        raise DeviceSelectionError('Selected TTS device is unavailable')

    # The child may see a different CUDA mask or wheel from the RVC process.
    # Load just its standard-library helper, even in an isolated external venv.
    import runpy
    devices = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'configs' /
                                 'compute_backend.py'))
    cuda = torch.cuda
    if gpu:
        names = [cuda.get_device_name(i) for i in range(cuda.device_count())]
        index = devices['match_device'](names, gpu)
        if index is not None:
            try:
                arches = cuda.get_arch_list()
            except (AttributeError, RuntimeError, OSError):
                arches = []  # No architecture metadata. Defer to the driver.
            if not devices['cuda_arch_supported'](cuda.get_device_capability(index), arches):
                index = None
    else:
        # Check single GPUs too. CUDA availability alone does not imply support.
        index = devices['first_compatible_cuda'](cuda)
    if index is None:
        raise DeviceSelectionError('Selected TTS GPU is unavailable')
    cuda.set_device(index)
    return 'cuda'


class _ChatterboxSession:
    """Keep weights in the child, never a job closure, text, or reference."""
    model = None

    def get(self, directory, target):
        if self.model is None:
            self.model = _load_chatterbox(directory, target)
            self.default = self.model.conds
            self.key = (directory, target)
        elif self.key != (directory, target):
            raise DeviceSelectionError('Worker configuration changed')
        # generate() writes emotion and token embeddings back to the live
        # conditionals. Isolate the containers without copying weight tensors.
        if self.default is not None:
            from copy import copy
            current = copy(self.default)
            current.t3 = copy(self.default.t3)
            current.gen = self.default.gen.copy()
            self.model.conds = current
        return self.model

    def reset(self):
        self.model.conds = self.default
        if self.model.device == 'cpu':
            return True
        import torch
        # Prefer returning all of the model's VRAM to the subsequent RVC
        # stage over retaining a worker on a busy or smaller adapter.
        try:
            torch.cuda.empty_cache()
            free, _ = torch.cuda.mem_get_info()
            return free >= 4 * 1024**3
        except (RuntimeError, OSError):
            return False


def _load_chatterbox(directory, target):
    from chatterbox.mtl_tts import ChatterboxMultilingualTTS
    # Chatterbox 0.1.7 restores checkpoint tensors to cuda:0 unless
    # from_local is explicitly given 'cpu'. Move all pieces together.
    model = ChatterboxMultilingualTTS.from_local(directory, 'cpu', t3_model='v3')
    if target != 'cpu':
        model.ve.to(target)
        model.t3.to(target)
        model.s3gen.to(target)
        if model.conds is not None:
            model.conds.to(target)
        model.device = target
    return model


def load(request, session=None):
    import torch
    torch.set_num_threads(4)
    engine = request['engine']
    device = select_device(torch, request.get('compute', {}))
    if engine == 'melo':
        # Keep the Korean dictionary separate from Japanese MeCab on Windows.
        sys.path.insert(0, str(Path(request['root']) / 'melo-korean-backend'))
        import mecab
        from g2pkk import G2p
        G2p.check_mecab = lambda self: None
        G2p.get_mecab = lambda self: mecab.MeCab()
        from melo.api import TTS
        # A previously running development client may still send the Korean-only request.
        paths = request.get('melo_models') or {'ko': request['model']}
        voices = {}

        def generate(text, language):
            code = MELO_LANGUAGES[language]
            if language not in voices:
                folder = Path(paths[language])
                voices[language] = TTS(language=code, device=device, config_path=str(folder/'config.json'),
                                       ckpt_path=str(folder/'checkpoint.pth'))
            voice = voices[language]
            speaker = code
            if language == 'en':
                speaker = request['voice'] if request['voice'] in MELO_ENGLISH else MELO_ENGLISH[0]
            return voice.tts_to_file(text, voice.hps.data.spk2id[speaker],
                                     speed=request['speed'], quiet=True), voice.hps.data.sampling_rate
    elif engine in ('qwen', 'qwen17'):
        from qwen_tts import Qwen3TTSModel
        dtype = torch.bfloat16 if device == 'cuda' and torch.cuda.is_bf16_supported() else torch.float32
        model = Qwen3TTSModel.from_pretrained(request['model'], device_map=f'cuda:{torch.cuda.current_device()}' if device == 'cuda' else 'cpu',
                                              dtype=dtype, attn_implementation='sdpa')

        instruct = voice_instruction(request['delivery']) if engine == 'qwen17' else ''

        def generate(text, language):
            mode = 'Auto' if request['language'] == 'auto' else LANGUAGES[language]
            wavs, rate = model.generate_custom_voice(text=text, language=mode,
                                                     speaker=request['voice'], instruct=instruct or None,
                                                     max_new_tokens=1024)
            return wavs[0], rate
    elif engine == 'chatterbox':
        target = f'cuda:{torch.cuda.current_device()}' if device == 'cuda' else 'cpu'
        model = (session.get(request['model'], target) if session is not None else
                 _load_chatterbox(request['model'], target))
        strength = float(request.get('expression', .5))
        cfg = float(request.get('cfg', .5))
        if not 0 <= strength <= 2 or not 0 <= cfg <= 1:
            raise ValueError('Invalid Chatterbox settings')
        if any(lang == 'zh' for lang, _ in language_runs(request['text'], request['language'])):
            ensure_chinese_dictionary(model.tokenizer.cangjie_converter, request['model'])
        if request['reference']:
            model.prepare_conditionals(request['reference'], exaggeration=strength)

        def generate(text, language):
            wav = model.generate(text, language_id=language, exaggeration=strength,
                                 cfg_weight=cfg)
            return wav.detach().cpu().numpy(), model.sr
    else:
        raise ValueError('Unknown TTS engine')
    return generate


def synthesize(request, path, session=None):
    status = Path(path).with_name('progress')

    def report(value):
        # No text or paths are copied to the progress channel.
        try:
            status.write_bytes(bytes([value]))
        except OSError:
            pass  # a concurrent read must never interrupt synthesis

    report(2)
    import numpy as np
    import soundfile as sf
    import torch
    report(10)
    generate = load(request) if session is None else load(request, session)
    report(25)
    # Avoid truncation in engines with a fixed output token budget. Stream
    # finished segments to disk instead of growing a list of GPU tensors.
    limit = {'melo': 220, 'qwen': 160, 'qwen17': 160, 'chatterbox': 85}[request['engine']]
    stream = None
    try:
        with torch.inference_mode():
            segments = list(speech_segments(request, limit))
            for index, (language, text) in enumerate(segments, 1):
                wave, rate = generate(text, language)
                wave = np.asarray(wave, dtype='float32').reshape(-1)
                if not wave.size or not np.isfinite(wave).all() or np.max(np.abs(wave)) < 1e-5:
                    raise ValueError('Invalid synthesized audio')
                if stream is None:
                    stream = sf.SoundFile(path, 'w', samplerate=int(rate), channels=1, subtype='FLOAT')
                else:
                    if stream.samplerate != rate:
                        raise ValueError('Inconsistent sample rate')
                    stream.write(np.zeros(int(.16 * rate), dtype='float32'))
                stream.write(wave)
                report(25 + 74 * index // len(segments))
        if stream is None:
            raise ValueError('Missing text')
    finally:
        if stream is not None:
            stream.close()


def parent_watch(session=False):
    # A closed pipe means Cancel or the parent app exiting. This also stops
    # the real interpreter behind Windows' virtualenv launcher.
    if os.name == 'nt':
        # A blocking CRT read on stdin can deadlock NumPy DLL loading on Windows.
        import ctypes
        import msvcrt
        import time
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL('kernel32')
        file_type = kernel32.GetFileType
        file_type.argtypes = (wintypes.HANDLE,)
        file_type.restype = wintypes.DWORD
        handle = msvcrt.get_osfhandle(sys.stdin.fileno())
        if file_type(handle) != 3:  # FILE_TYPE_PIPE
            return  # Redirected input files do not monitor a parent process.
        peek = kernel32.PeekNamedPipe
        peek.argtypes = (wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                         wintypes.LPDWORD, wintypes.LPDWORD, wintypes.LPDWORD)
        peek.restype = wintypes.BOOL
        available = wintypes.DWORD()
        while peek(handle, None, 0, None, ctypes.byref(available), None):
            time.sleep(.15)
    elif session:
        # Only watch for EOF. The main thread owns every request byte.
        import select
        monitor = select.poll()
        monitor.register(sys.stdin.fileno(), select.POLLHUP | select.POLLERR)
        monitor.poll()
    else:
        os.read(sys.stdin.fileno(), 1)
    os._exit(2)


def run_worker(request, path, session=None):
    try:
        synthesize(request, path, session)
    except DeviceSelectionError:
        return DEVICE_ERROR
    except RuntimeError as exc:
        # Keep library details private, including paths or text in the traceback.
        detail = str(exc).casefold()
        if (type(exc).__name__ == 'OutOfMemoryError' or 'cuda out of memory' in detail
                or 'cuda error: out of memory' in detail):
            return GPU_MEMORY_ERROR
        if type(exc).__name__ == 'AcceleratorError' or any(marker in detail for marker in (
                'cuda error:', 'cuda driver', 'cuda is not available', 'no nvidia driver',
                'cublas_status_', 'cudnn_status_')):
            return DEVICE_ERROR
        raise
    except ImportError:
        return BUNDLE_ERROR
    except FileNotFoundError as exc:
        # A missing user recording or output directory isn't a broken bundle.
        if exc.filename:
            file = Path(exc.filename).resolve()
            for root in (request.get('model'), sys.prefix):
                if root and file.is_relative_to(Path(root).resolve()):
                    return BUNDLE_ERROR
        raise
    return 0


def _run_session():
    session = _ChatterboxSession()
    while True:
        packet = sys.stdin.buffer.readline()
        if not packet:
            return 0
        target, request = json.loads(packet)
        if request.get('engine') != 'chatterbox':
            return 1
        code = run_worker(request, target, session)
        if code or not session.reset():
            return code  # process exit also signals a completed, cold result
        del packet, request
        # stdout/stderr belong to third-party libraries. Signal only *after*
        # the WAV is closed and the current reference has been discarded.
        Path(target).with_name('ready').touch()
        del target


if __name__ == '__main__':
    if sys.argv[1] == '--session':
        threading.Thread(target=parent_watch, args=(True,), daemon=True).start()
        sys.exit(_run_session())
    request = json.loads(sys.stdin.buffer.readline())
    threading.Thread(target=parent_watch, daemon=True).start()
    sys.exit(run_worker(request, sys.argv[1]))
