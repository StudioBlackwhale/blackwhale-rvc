"""Run one offline TTS environment at a time and pass a private WAV to file RVC."""
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from file_conversion import FileConversionAborted, FileConversionWorker, FileJob, decode_audio
from tts_runner import language_runs

ROOT = Path(__file__).resolve().parent.parent
ENGINE_KEYS = ('melo', 'qwen', 'chatterbox', 'qwen17')
UNAVAILABLE = 'TTSエンジンまたはモデルが見つかりません。開発環境の設定を確認してください。'
FAILED = '音声合成に失敗しました。テキストとTTSの設定を確認してください。'
BAD_REFERENCE = '参照音声を読み込めません。別の音声ファイルを選択してください。'
logger = logging.getLogger(__name__)


class SynthesisError(Exception):
    pass


def runtime_paths(engine, language="ko"):
    if engine not in ENGINE_KEYS:
        raise SynthesisError(UNAVAILABLE)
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
    env = os.environ.copy()
    for key in ('PYTHONHOME', 'PYTHONPATH', 'VIRTUAL_ENV', 'PYTHONEXECUTABLE', '__PYVENV_LAUNCHER__'):
        env.pop(key, None)
    cache = root / 'cache'
    env.update(TEMP=str(folder), TMP=str(folder), HF_HOME=str(cache/'huggingface'),
               HF_HUB_CACHE=str(cache/'huggingface/hub'), HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
               TORCH_HOME=str(cache/'torch'), XDG_CACHE_HOME=str(cache), NLTK_DATA=str(cache/'nltk_data'),
               PKUSEG_HOME=str(cache/'pkuseg'), HF_HUB_DISABLE_TELEMETRY='1', DO_NOT_TRACK='1',
               TOKENIZERS_PARALLELISM='false', NUMBA_CACHE_DIR=str(cache/'numba'))
    return env


def synthesize(options, folder, abort, progress=None):
    target = folder/'speech.wav'
    request = dict(options)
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
            raise SynthesisError(BAD_REFERENCE) from exc
    if abort.is_set():
        raise FileConversionAborted()
    # No user text in argv, logs, the project or the saved settings.
    command = [str(python), '-I', '-B', '-X', 'utf8', str(Path(__file__).with_name('tts_runner.py')), str(target)]
    with subprocess.Popen(command, cwd=folder, env=child_environment(root, folder), stdin=subprocess.PIPE,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as proc:
        try:
            proc.stdin.write(json.dumps(request, ensure_ascii=False).encode('utf-8') + b'\n')
            proc.stdin.flush()
            status = folder/'progress'
            last = 0
            while proc.poll() is None:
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
        finally:
            try:
                proc.stdin.close()
            except BrokenPipeError:
                pass
            if proc.poll() is None:
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
    if proc.returncode or not target.is_file() or target.stat().st_size <= 44:
        logger.warning('TTS %s exited with code %s', options['engine'], proc.returncode)
        raise SynthesisError(FAILED)
    return target


class TextConversionWorker(FileConversionWorker):
    """One controller owns both stages, including cancellation and shutdown."""
    def run(self):
        request, target = self.jobs[0]
        temp = None
        try:
            temp = Path(tempfile.mkdtemp(prefix='text-rvc-'))
            source = synthesize(request, temp, self.abort_event,
                                lambda percent: self._emit_progress(percent // 2))
            self._start_percent = 50
            self._emit_progress(50)
            self._abort_check()
        except FileConversionAborted:
            pass
        except Exception as exc:
            if not self.abort_event.is_set():
                logger.warning('TTS startup failed (%s)', type(exc).__name__)
                self.failed.emit(str(exc) if isinstance(exc, SynthesisError) else FAILED)
        else:
            self.jobs = [FileJob(str(source), target)]
            return super().run()
        finally:
            if temp:
                shutil.rmtree(temp, ignore_errors=True)
        self.completed.emit(self.cancel_event.is_set())
