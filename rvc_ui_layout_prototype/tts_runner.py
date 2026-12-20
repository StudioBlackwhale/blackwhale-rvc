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
# Only the four languages installed in this client. Full stops in decimal
# numbers, filenames and URLs must not switch voices.
_BOUNDARY = re.compile(r"""(?:[。！？!?]+|[.]+(?=\s|$))["'”’」』）)]*\s*""")


def detect_language(text):
    """Prefer explicit script evidence over English names or acronyms."""
    kana = len(re.findall(r'[\u3041-\u3096\u30a1-\u30fa\uff66-\uff9d]', text))
    hangul = len(re.findall(r'[가-힣ㄱ-ㅎㅏ-ㅣ\u1100-\u11ff]', text))
    if hangul or kana:
        return 'ko' if hangul >= kana else 'ja'
    if re.search(r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]', text):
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
        for end in [m.end() for m in _BOUNDARY.finditer(line)] + [len(line)]:
            part = line[start:end]
            start = end
            if not part.strip():
                continue
            detected = detect_language(part)
            if active and detected and active != detected:
                yield active, ''.join(pending).strip()
                pending.clear()
            active = detected or active
            pending.append(part)
        if pending:
            previous = active or previous or 'ko'
            yield previous, ''.join(pending).strip()


def phrases(text, limit):
    """Keep short sentences together, split longer input at natural boundaries."""
    for paragraph in text.splitlines():
        remaining = paragraph.strip()
        while len(remaining) > limit:
            head = remaining[:limit]
            breaks = list(re.finditer(r'[.!?。！？](?=\s|$)|[。！？]', head))
            if not breaks or breaks[-1].end() < limit // 3:
                breaks = list(re.finditer(r'[\s,，、;；]', head))
            cut = breaks[-1].end() if breaks and breaks[-1].end() >= limit // 3 else limit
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
    if backend == 'auto':
        if not torch.cuda.is_available():
            return 'cpu'
    elif backend != 'cuda' or not torch.cuda.is_available():
        raise DeviceSelectionError('Selected TTS device is unavailable')
    gpu = selection.get('gpu')
    if gpu or torch.cuda.device_count() > 1:
        # Same selection rules as the RVC process, using this worker's
        # visible devices. Never import host packages into a separate venv.
        import runpy
        devices = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'configs' /
                                     'compute_backend.py'))
        if gpu:
            names = [torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())]
            index = devices['match_device'](names, gpu)
        else:
            index = devices['first_compatible_cuda'](torch.cuda)
        if index is None:
            raise DeviceSelectionError('Selected TTS GPU is unavailable')
        torch.cuda.set_device(index)
    return 'cuda'


def load(request):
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
        from chatterbox.mtl_tts import ChatterboxMultilingualTTS
        # Chatterbox 0.1.7 restores s3gen.pt and conds.pt to the GPU saved in
        # the checkpoint (cuda:0) unless from_local is explicitly given 'cpu'.
        # Resolve the worker's selected ordinal before loading any weights.
        target = f'cuda:{torch.cuda.current_device()}' if device == 'cuda' else 'cpu'
        model = ChatterboxMultilingualTTS.from_local(request['model'], 'cpu', t3_model='v3')
        if target != 'cpu':
            # The multilingual wrapper is not an nn.Module. Its default voice
            # and the device used for new reference tensors must move as well.
            model.ve.to(target)
            model.t3.to(target)
            model.s3gen.to(target)
            if model.conds is not None:
                model.conds.to(target)
            model.device = target
        if any(lang == 'zh' for lang, _ in language_runs(request['text'], request['language'])):
            ensure_chinese_dictionary(model.tokenizer.cangjie_converter, request['model'])
        if request['reference']:
            model.prepare_conditionals(request['reference'], exaggeration=request['expression'])

        def generate(text, language):
            wav = model.generate(text, language_id=language, exaggeration=request['expression'],
                                 cfg_weight=.5)
            return wav.detach().cpu().numpy(), model.sr
    else:
        raise ValueError('Unknown TTS engine')
    return generate


def synthesize(request, path):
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
    generate = load(request)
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


def parent_watch():
    # A closed pipe means Cancel or the parent app exiting. This also stops
    # the real interpreter behind Windows' virtualenv launcher.
    if os.name == 'nt':
        # A blocking CRT read on stdin can deadlock NumPy DLL loading on Windows.
        import ctypes
        import msvcrt
        import time
        handle = ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdin.fileno()))
        available = ctypes.c_ulong()
        while ctypes.windll.kernel32.PeekNamedPipe(handle, None, 0, None, ctypes.byref(available), None):
            time.sleep(.15)
    else:
        os.read(sys.stdin.fileno(), 1)
    os._exit(2)


def run_worker(request, path):
    try:
        synthesize(request, path)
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


if __name__ == '__main__':
    request = json.loads(sys.stdin.buffer.readline())
    threading.Thread(target=parent_watch, daemon=True).start()
    sys.exit(run_worker(request, sys.argv[1]))
