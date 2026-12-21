"""Run the bundled or development TTS worker and pass a private WAV to file RVC."""
import atexit
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading

from configs import compute_backend
from file_conversion import FileConversionAborted, FileConversionWorker, FileJob, decode_audio
from error_text import GPU_OUT_OF_MEMORY
from tts_runner import BUNDLE_ERROR, DEVICE_ERROR, GPU_MEMORY_ERROR, language_runs

ROOT = Path(__file__).resolve().parent.parent
ENGINE_KEYS = ('melo', 'qwen', 'chatterbox', 'qwen17')
UNAVAILABLE = 'TTSエンジンまたはモデルが見つかりません。開発環境の設定を確認してください。'
FAILED = '音声合成に失敗しました。テキストとTTSの設定を確認してください。'
BAD_REFERENCE = '参照音声を読み込めません。別の音声ファイルを選択してください。'
logger = logging.getLogger(__name__)


class SynthesisError(Exception):
    pass


# The installer includes only these files from the multilingual v3 snapshot.
# Hash the entire snapshot at build and upgrade time. At startup, checking sizes
# also catches partial extractions without reading 3 GB per synthesis request.
CHATTERBOX_WEIGHTS = {
    'Cangjie5_TC.json': 1920163,
    'conds.pt': 107374,
    'grapheme_mtl_merged_expanded_v1.json': 69989,
    's3gen.pt': 1057165844,
    't3_mtl23ls_v3.safetensors': 2143989928,
    've.pt': 5698626,
    'spacy_ontonotes/features.msgpack': 22685181,
    'spacy_ontonotes/weights.npz': 37508754,
}
# The separate installer owns its own uninstall directory. An incomplete
# add-on must not send users through a full uninstall of their RVC client.
ADDON_UNINSTALL = 'Blackwhale-Chatterbox-Uninstall'
BUNDLE_INCOMPLETE = 'Chatterboxのファイルが不足しているか、読み込めません。アプリを終了し、設定を残して本体をアンインストールしてから、統合版を再インストールしてください。'
ADDON_INCOMPLETE = 'Chatterboxのファイルが不足しているか、読み込めません。アプリを終了し、本体を残してChatterbox追加パックだけをアンインストールし、再インストールしてください。'
DEV_INCOMPLETE = '開発版のChatterboxを読み込めません。開発環境のモデルとライブラリを確認してください。'
DEVICE_UNAVAILABLE = 'TTSで選択したGPUを使用できません。設定で対応するGPUまたはCPUを選択してください。'
# Check offline dependencies without loading native libraries into the UI.
CHATTERBOX_DEPENDENCIES = tuple(name + '/__init__.py' for name in (
    'catalogue', 'chatterbox', 'conformer', 'diffusers', 'importlib_metadata',
    'lazy_importer', 'omegaconf', 'perth', 'pydub', 'pyloudnorm', 's3tokenizer',
    'spacy_pkuseg', 'srsly', 'zipp',
)) + ('chatterbox/mtl_tts.py', 'chatterbox/models/tokenizers/tokenizer.py',
      'perth/perth_net/pretrained/implicit/perth_net_250000.pth.tar')
# The Core wheel includes an empty package initializer. Do not reject it.
CHATTERBOX_JAPANESE_FILES = {
    'sudachidict_core/__init__.py': 0,
    'sudachidict_core/resources/system.dic': 202236003,
    'sudachipy/__init__.py': 1713,
    'sudachipy/config.py': 2857,
    'sudachipy/dictionary/__init__.py': 36,
    'sudachipy/errors.py': 737,
    'sudachipy/morpheme/__init__.py': 34,
    'sudachipy/morphemelist/__init__.py': 38,
    'sudachipy/pretokenizer/__init__.py': 1113,
    'sudachipy/resources/char.def': 5662,
    'sudachipy/resources/rewrite.def': 6448,
    'sudachipy/resources/sudachi.json': 1266,
    'sudachipy/resources/unk.def': 2035,
    'sudachipy/sudachipy.pyd': 3648000,
    'sudachipy/tokenizer/__init__.py': 35,
}


def repair_message():
    from rvc_ui_layout_prototype.app_environment import PROFILE
    if PROFILE.development:
        return DEV_INCOMPLETE
    return ADDON_INCOMPLETE if (ROOT / ADDON_UNINSTALL).is_dir() else BUNDLE_INCOMPLETE


def bundled_chatterbox():
    """Keep the panel available for repair instructions on partial installs."""
    return ((ROOT / ADDON_UNINSTALL).is_dir() or (ROOT / 'licenses/chatterbox').is_dir() or
            (ROOT / 'assets/chatterbox').exists() or
            (ROOT / 'runtime/Lib/site-packages/chatterbox').exists())


def _shared_chatterbox():
    from rvc_ui_layout_prototype.app_environment import PROFILE, LEGACY_DATA_NAME
    model = ROOT / 'assets/chatterbox'
    python = ROOT / 'runtime/python.exe'
    packages = ROOT / 'runtime/Lib/site-packages'
    try:
        # A development build can reuse the configured, already downloaded
        # snapshot. Release builds never need or read development paths.
        if PROFILE.development and not model.exists():
            config = json.loads((ROOT / 'rvc-build.json').read_text(encoding='utf-8-sig'))
            if config.get('channel') != 'development':
                raise ValueError('Unexpected profile')
            model = Path(config['tts_runtime']['models']['chatterbox'])
        if not (python.is_file() and model.is_absolute()
                and all((packages / name).is_file() and (packages / name).stat().st_size > 0
                        for name in CHATTERBOX_DEPENDENCIES)
                and all((packages / name).is_file() and (packages / name).stat().st_size == size
                        for name, size in CHATTERBOX_JAPANESE_FILES.items())
                and all((model / name).is_file() and (model / name).stat().st_size == size
                        for name, size in CHATTERBOX_WEIGHTS.items())):
            raise ValueError('Incomplete offline bundle')
        base = (PROFILE.cache_root if PROFILE.development else
                PROFILE.data_directory(Path(tempfile.gettempdir()) / LEGACY_DATA_NAME) / 'cache')
        return base / 'tts', python, model
    except (KeyError, AttributeError, ValueError, TypeError, OSError) as problem:
        raise SynthesisError(repair_message()) from problem


def runtime_paths(engine, language="ko"):
    if engine not in ENGINE_KEYS:
        raise SynthesisError(UNAVAILABLE)
    if engine == 'chatterbox' and bundled_chatterbox():
        return _shared_chatterbox()
    try:
        config = json.loads((ROOT/'rvc-build.json').read_text(encoding='utf-8-sig'))
        if config.get('channel') != 'development':
            raise SynthesisError(UNAVAILABLE)
        runtime = config['tts_runtime']
        root = Path(runtime['root'])
        key = 'melo_' + language if engine == 'melo' and language != 'ko' else engine
        model = Path(runtime['models'][key])
        environment = 'qwen' if engine == 'qwen17' else engine
        python = root / environment / 'Scripts' / 'python.exe'
        if engine == 'melo' and not all((model/f).is_file() for f in ('checkpoint.pth', 'config.json')):
            raise SynthesisError(UNAVAILABLE)
        if root.is_absolute() and model.is_absolute() and python.is_file() and model.is_dir():
            return root, python, model
    except (KeyError, AttributeError, ValueError, TypeError, OSError):
        pass
    raise SynthesisError(UNAVAILABLE)


def child_environment(root, folder):
    # Python is launched directly. Keep the RVC process and its restart state private.
    env = compute_backend.launch_environment()
    for key in ('PYTHONHOME', 'PYTHONPATH', 'VIRTUAL_ENV', 'PYTHONEXECUTABLE', '__PYVENV_LAUNCHER__'):
        env.pop(key, None)
    cache = root / 'cache'
    env.update(TEMP=str(folder), TMP=str(folder), HF_HOME=str(cache/'huggingface'),
               HF_HUB_CACHE=str(cache/'huggingface/hub'), HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
               TORCH_HOME=str(cache/'torch'), XDG_CACHE_HOME=str(cache), NLTK_DATA=str(cache/'nltk_data'),
               PKUSEG_HOME=str(cache/'pkuseg'), HF_HUB_DISABLE_TELEMETRY='1', DO_NOT_TRACK='1',
               TOKENIZERS_PARALLELISM='false', NUMBA_CACHE_DIR=str(cache/'numba'))
    return env


def synthesis_device():
    """Snapshot the host decision. The child resolves its own adapter index."""
    compute_backend.ensure_available()
    choice = compute_backend.request_from_environment()
    actual = compute_backend.actual_backend()
    cpu_tts = (compute_backend.CPU, compute_backend.WINDOWS_ML)
    if choice.backend in cpu_tts or actual in cpu_tts:
        return {'backend': 'cpu'}
    if choice.backend == compute_backend.CUDA or actual == compute_backend.CUDA:
        return {'backend': 'cuda', 'gpu': choice.gpu}
    return {'backend': 'auto'}  # Development scripts without an application startup plan.


WARM_IDLE_SECONDS = 90
_worker_lock = threading.Lock()
_worker = None


def _launch(python, root, folder, argument):
    # No user text in argv, logs, the project or the saved settings.
    command = [str(python), '-I', '-B', '-X', 'utf8', str(Path(__file__).with_name('tts_runner.py')), argument]
    return subprocess.Popen(command, cwd=folder, env=child_environment(root, folder), stdin=subprocess.PIPE,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


class _WarmWorker:
    def __init__(self, key, root, python):
        self.key = key
        self.timer = None
        self.busy = False
        # Never hold the job's temporary folder open between requests.
        self.folder = Path(tempfile.mkdtemp(prefix='tts-session-'))
        try:
            self.proc = _launch(python, root, self.folder, '--session')
        except Exception:
            shutil.rmtree(self.folder, ignore_errors=True)
            raise

    def close(self):
        if self.timer:
            self.timer.cancel()
        try:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait()
        finally:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            shutil.rmtree(self.folder, ignore_errors=True)

    def expire(self):
        global _worker
        with _worker_lock:
            # A cancelled timer may already be waiting for this lock.
            if _worker is self and self.timer is threading.current_thread() and not self.busy:
                _worker = None
                self.close()


def release_warm():
    """Dispose idle Chatterbox now, or drop a busy instance when its job finishes."""
    global _worker
    with _worker_lock:
        previous, _worker = _worker, None
        if previous is not None and not previous.busy:
            previous.close()


atexit.register(release_warm)


def _send_request(proc, payload, abort):
    # A long request can fill the pipe before the worker starts reading it.
    # Closing a buffered Python stream from another thread waits on its writer.
    # Stop the child instead, so Cancel and application shutdown can interrupt
    # a blocked write as well as a long inference.
    delivered = threading.Event()

    def watch_cancel():
        while not delivered.wait(.1):
            if abort.is_set():
                if proc.poll() is None:
                    proc.kill()
                return

    watcher = threading.Thread(target=watch_cancel, daemon=True)
    watcher.start()
    try:
        proc.stdin.write(payload)
        proc.stdin.flush()
    finally:
        delivered.set()
        watcher.join()


def _render(proc, request, target, abort, progress, warm=False):
    ready = target.with_name('ready')
    if warm:
        ready.unlink(missing_ok=True)
    packet = [str(target), request] if warm else request
    payload = json.dumps(packet, ensure_ascii=False).encode('utf-8') + b'\n'
    if abort.is_set():
        raise FileConversionAborted()
    try:
        _send_request(proc, payload, abort)
    except (OSError, ValueError):
        # A pipe may close just before Windows publishes the worker's status.
        # A failed flush cannot tell us whether the child accepted the packet.
        # Never submit this request a second time.
        if abort.is_set():
            raise FileConversionAborted()
        code = proc.poll()
        if code is None:
            try:
                code = proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
                code = proc.wait()
        if abort.is_set():
            raise FileConversionAborted()
        return code or 1
    if abort.is_set():
        raise FileConversionAborted()
    status = target.with_name('progress')
    last = 0
    while proc.poll() is None:
        if warm and ready.exists():
            return 0
        if progress is not None:
            try:
                update = status.read_bytes()
            except OSError:
                update = b''
            if len(update) == 1 and last < update[0] <= 100:
                last = update[0]
                progress(last)
        if abort.wait(.1):
            raise FileConversionAborted()
    return proc.returncode


def _warm_render(root, python, request, target, abort, progress):
    global _worker
    key = (root, python, request['model'], request['compute'], os.environ.get('CUDA_VISIBLE_DEVICES'))
    with _worker_lock:
        if _worker and _worker.busy:
            raise SynthesisError(FAILED)
        if _worker and (_worker.key != key or _worker.proc.poll() is not None):
            _worker.close()
            _worker = None
        if _worker is None:
            _worker = _WarmWorker(key, root, python)
        worker = _worker
        worker.busy = True
        if worker.timer:
            worker.timer.cancel()
    retain = False
    try:
        code = _render(worker.proc, request, target, abort, progress, warm=True)
        retain = (not code and not abort.is_set() and worker.proc.poll() is None
                  and target.is_file() and target.stat().st_size > 44)
        return code
    finally:
        with _worker_lock:
            worker.busy = False
            if retain and _worker is worker:
                worker.timer = threading.Timer(WARM_IDLE_SECONDS, worker.expire)
                worker.timer.daemon = True
                worker.timer.start()
            else:
                if _worker is worker:
                    _worker = None
                worker.close()


def synthesize(options, folder, abort, progress=None):
    target = folder/'speech.wav'
    request = dict(options, compute=synthesis_device())
    if options['engine'] == 'melo':
        languages = dict.fromkeys(lang for lang, _ in language_runs(options['text'], options['language']))
        if not languages:
            raise SynthesisError(FAILED)
        models = {}
        for lang in languages:
            root, python, model = runtime_paths('melo', lang)
            models[lang] = str(model)
        request.update(root=str(root), melo_models=models)
    else:
        root, python, model = runtime_paths(options['engine'])
        request['model'] = str(model)
    if request.get('reference'):
        try:
            import soundfile as sf
            audio = decode_audio(request['reference'], 24000, cancel=abort)
            request['reference'] = str(folder/'reference.wav')
            sf.write(request['reference'], audio, 24000, subtype='FLOAT')
        except Exception as exc:
            if abort.is_set():
                raise FileConversionAborted() from exc
            raise SynthesisError(BAD_REFERENCE) from exc
    if abort.is_set():
        raise FileConversionAborted()
    if request['engine'] == 'chatterbox' and request.get('keep_warm', False):
        code = _warm_render(root, python, request, target, abort, progress)
        return _result(request['engine'], target, code)
    release_warm()
    with _launch(python, root, folder, str(target)) as proc:
        try:
            code = _render(proc, request, target, abort, progress)
        finally:
            try:
                proc.stdin.close()
            except OSError:
                # Popen.__exit__ must not retry a failed close over the status.
                proc.stdin = None
            if proc.poll() is None:
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
    return _result(request['engine'], target, code)


def _result(engine, target, code):
    if code or not target.is_file() or target.stat().st_size <= 44:
        logger.warning('TTS %s exited with code %s', engine, code)
        if code == GPU_MEMORY_ERROR:
            raise SynthesisError(GPU_OUT_OF_MEMORY)
        if code == DEVICE_ERROR:
            raise SynthesisError(DEVICE_UNAVAILABLE)
        if code == BUNDLE_ERROR:
            raise SynthesisError(repair_message() if engine == 'chatterbox' else UNAVAILABLE)
        raise SynthesisError(FAILED)
    return target


class TextConversionWorker(FileConversionWorker):
    """One controller owns both stages, including cancellation and shutdown."""
    def __init__(self, *args, take=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.take = take

    def run(self):
        request, target = self.jobs[0]
        temp = None
        try:
            temp = Path(tempfile.mkdtemp(prefix='text-rvc-'))
            self._start_percent = 50 if target else 100
            source = synthesize(request, temp, self.abort_event,
                                lambda percent: self._emit_progress(percent * self._start_percent // 100))
            self._abort_check()
            # The UI owns the private take directory. Never retain request
            # files, reference recordings or progress files along with it.
            if self.take is not None:
                source = source.rename(self.take.path)
            self._emit_progress(self._start_percent)
        except FileConversionAborted:
            pass
        except Exception as exc:
            if not self.abort_event.is_set():
                logger.warning('TTS startup failed (%s)', type(exc).__name__)
                self.failed.emit(str(exc) if isinstance(exc, SynthesisError) else FAILED)
        else:
            if target:
                self.jobs = [FileJob(str(source), target)]
                return super().run()
        finally:
            if temp:
                shutil.rmtree(temp, ignore_errors=True)
        self.completed.emit(self.cancel_event.is_set())
