"""Offline conversion of recorded audio files with the original RVC file pipeline.

The realtime engine is not used here: a whole file goes through
infer.modules.vc.pipeline.Pipeline (the RVC WebUI "single inference" path).
Heavy imports (torch, HuBERT, the pipeline) happen on the worker thread the
first time a conversion runs, so opening the file mode stays instant.
"""
from dataclasses import dataclass
from math import gcd
import logging
import os
from pathlib import Path
import re
import threading
import tempfile

from PySide6.QtCore import QObject, QThread, Signal

from configs import compute_backend
from infer.lib.model_identity import model_file_signature

from file_media import (MediaCancelled, audio_formats, check_cancel, decode, fingerprint, input_suffixes,
                        output_suffix, preflight, validate_destination, write_result)

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
HUBERT_PATH = None  # Explicit override for the isolated hardware checker.

# The file pipeline implements these four; fcpe exists only in the realtime engine.
FILE_ALGORITHMS = ("rmvpe", "pm", "harvest", "crepe")
OUTPUT_FORMATS = tuple(spec.key for spec in audio_formats())
# 0 keeps the model's own rate (Pipeline only resamples when the rate differs and is >= 16000).
OUTPUT_SAMPLE_RATES = (0, 16000, 22050, 24000, 32000, 40000, 44100, 48000, 88200, 96000)
INPUT_SUFFIXES = input_suffixes()

# Slider rows for the file mode, same tuple layout as model_settings:
# (title, kind, minimum, maximum, step, default, suffix, decimals).
FILE_GENERAL_ROWS = (
    ("ピッチ", "int", -24, 24, 1, 0, "", 0),
    ("Index使用率", "float", 0.0, 1.0, 0.01, 0.3, "", 2),
    ("音量バランス", "float", 0.0, 1.0, 0.01, 1.0, "", 2),
)
# 子音・息の保護 is the last slider row, the same place as in the realtime general card.
FILE_PERFORMANCE_ROWS = (
    ("音高の平滑化", "int", 0, 3, 1, 0, "", 0),
    ("子音・息の保護", "int", 0, 100, 1, 0, "", 0),
)
FILTER_SIZES = (0, 3, 5, 7)


def protect_to_strength(value):
    """UI increases to the right; saved/engine values retain their old meaning."""
    return int(round((0.5 - max(0.0, min(0.5, float(value)))) * 200))


def strength_to_protect(value):
    return round(0.5 - max(0, min(100, int(value))) / 200.0, 3)
# Realtime model parameters that mean the same thing in the file pipeline.
SHARED_PARAMETERS = ("ピッチ", "Index使用率", "音量バランス")
MISSING_INDEX = 'Indexファイルが見つかりません。ファイルを選び直すか、Index使用率を0にしてください。'


class FileConversionError(Exception):
    pass


class ModelPreparationError(FileConversionError):
    pass


@dataclass(frozen=True)
class FileSettings:
    model_path: str
    index_path: str = ""
    pitch: int = 0
    f0method: str = "rmvpe"
    index_rate: float = 0.3
    rms_mix_rate: float = 1.0
    protect: float = 0.5
    filter_radius: int = 0
    resample_sr: int = 0
    output_format: str = "wav"
    video_format: str = ""
    dpdfnet_enabled: bool = False
    output_noise_cancel: bool = False


@dataclass(frozen=True)
class FileJob:
    source: str
    target: str
    audio_track: object = None
    # The UI planned the filename from this version of the source.
    source_stamp: tuple | None = None


def file_algorithm(name):
    """The realtime algorithm to use for files; fcpe (and anything unknown) becomes rmvpe."""
    return name if name in FILE_ALGORITHMS else "rmvpe"


_INVALID_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_name_part(text):
    cleaned = _INVALID_NAME.sub("_", str(text or "")).strip(" .")
    return cleaned[:60] or "converted"


def plan_targets(sources, export_dir, model_name, output_format, video_format="", video_sources=None):
    """One output path per source, never overwriting an existing file or each other."""
    export_dir = Path(export_dir)
    suffix = "_" + safe_name_part(model_name)
    taken = set()
    targets = []
    for source in sources:
        video = video_format if video_sources is None or source in video_sources else ''
        extension = output_suffix(source, output_format, video)
        stem = safe_name_part(Path(source).stem) + suffix
        candidate = export_dir / f"{stem}.{extension}"
        number = 2
        while candidate.exists() or os.path.normcase(str(candidate)) in taken:
            candidate = export_dir / f"{stem} ({number}).{extension}"
            number += 1
        taken.add(os.path.normcase(str(candidate)))
        targets.append(str(candidate))
    return targets


def plan_track_targets(target, count):
    if count == 1:
        return [str(target)]
    target = Path(target)
    return [_unused_track_path(target, i + 1) for i in range(count)]


def _unused_track_path(target, ordinal):
    stem = target.stem + '_track' + str(ordinal)
    candidate = target.with_name(stem + target.suffix)
    number = 2
    while candidate.exists():
        candidate = target.with_name(f'{stem} ({number}){target.suffix}')
        number += 1
    return str(candidate)


def _resample(audio, source_sr, target_sr):
    import numpy as np
    if source_sr == target_sr:
        return np.asarray(audio, dtype=np.float32)
    from scipy.signal import resample_poly
    divisor = gcd(int(source_sr), int(target_sr))
    return resample_poly(audio, target_sr // divisor, source_sr // divisor).astype(np.float32, copy=False)


def _decode_with_av(path, sr, cancel=None):
    return decode(path, rate=sr, cancel=cancel)


def _read_soundfile(path, cancel=None, seconds=10):
    """soundfile in ~10 s pieces so the quit signal is seen during a long read."""
    import numpy as np
    import soundfile as sf
    parts = []
    with sf.SoundFile(path) as source:
        source_sr = source.samplerate
        while True:
            check_cancel(cancel)
            block = source.read(int(source_sr * seconds), dtype="float32", always_2d=True)
            if not len(block):
                break
            parts.append(block.mean(axis=1))
    mono = np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)
    return mono, source_sr


def decode_audio(path, sr=16000, cancel=None):
    """Mono float32 audio at `sr`. soundfile first (WAV/FLAC/OGG...), then PyAV (MP3/M4A...).

    `cancel` is the quit signal only (MediaCancelled); plain 停止 still finishes the file.
    """
    import numpy as np
    try:
        mono, source_sr = _read_soundfile(path, cancel)
        audio = _resample(mono, source_sr, sr)
    except MediaCancelled:
        raise
    except Exception as first_error:
        try:
            audio = _decode_with_av(path, sr, cancel)
        except (FileConversionError, MediaCancelled):
            raise
        except Exception as second_error:
            raise FileConversionError(
                "音声ファイルを読み込めません: %s / %s" % (first_error, second_error)) from second_error
    if audio.size == 0 or not np.isfinite(audio).all():
        raise FileConversionError("音声データが空か、壊れています。")
    return audio


def write_audio(target, audio, sr, output_format):
    """Encode only to a new file; never overwrite a source or existing output."""
    write_result(target, audio, sr, output_format)


class FileConversionAborted(Exception):
    """The app is closing: the file being converted is dropped (nothing is written)."""


class FileConversionEngine:
    """Loads HuBERT, the voice model and the pipeline once and reuses them across files."""

    def __init__(self, *, windows_ml=None, winml_progress=None):
        # The app resolves its explicit device choice in prepare(), on the worker.
        # Diagnostics can also inject an isolated backend directly.
        self._injected_winml = windows_ml is not None
        self.prepare_cancel = None
        self.prepare_stage = None
        self.windows_ml = windows_ml
        self.winml_progress = winml_progress
        self._winml_pitch = None
        # Set by the worker while it runs. abort_event is set when the app quits; abort_check raises
        # FileConversionAborted then. 停止 can interrupt initial ONNX GPU preparation,
        # but once conversion starts it still finishes the current file.
        self.abort_check = None
        self.abort_event = None
        self.config = None
        self.hubert = None
        self.model_key = None
        self.net_g = None
        self.pipeline = None
        self.target_sr = None
        self.if_f0 = 1
        self.version = "v2"
        self._run = 0
        self.progress_callback = None
        self.dpdfnet_cpu_fallback = False
        self._track_index = 0
        self._track_count = 1

    def _progress(self, portion):
        if self.progress_callback:
            self.progress_callback(portion)

    def _track_progress(self, portion):
        # Decode occupies 10%, conversion 80%, final encoding and commit 10%.
        self._progress(.10 + .80 * (self._track_index + portion) / self._track_count)

    def _ensure_runtime(self):
        if self.config is not None:
            return
        from configs.config import Config
        self.config = Config()

    def _ensure_hubert(self):
        if self.hubert is not None:
            return
        from infer.lib.hubert import load_hubert
        self.hubert = load_hubert(self.config, HUBERT_PATH)

    def _ensure_model(self, model_path):
        path = Path(model_path)
        key = model_file_signature(path)
        if key is None:
            raise FileConversionError("モデルファイルが見つかりません。")
        if key == self.model_key:
            return
        import torch
        from infer.lib.infer_pack.models import (
            SynthesizerTrnMs256NSFsid, SynthesizerTrnMs256NSFsid_nono,
            SynthesizerTrnMs768NSFsid, SynthesizerTrnMs768NSFsid_nono)
        from infer.lib.path_compat import torch_load
        from infer.lib.model_identity import normalize_sample_rate
        from infer.modules.vc.pipeline import Pipeline
        # The previous model is dropped first (VRAM); forget its key too, so a failed load
        # never leaves "already loaded" pointing at a model that is gone.
        self.net_g = None
        self.model_key = None
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        checkpoint = torch_load(str(path), map_location="cpu")
        if model_file_signature(path) != key:
            raise FileConversionError("検査中に入力ファイルが変更されました。再検査してください。")
        config = list(checkpoint["config"])
        self.target_sr = config[-1] = normalize_sample_rate(config[-1])
        config[-3] = checkpoint["weight"]["emb_g.weight"].shape[0]
        self.if_f0 = checkpoint.get("f0", 1)
        self.version = checkpoint.get("version", "v1")
        synthesizer = {
            ("v1", 1): SynthesizerTrnMs256NSFsid, ("v1", 0): SynthesizerTrnMs256NSFsid_nono,
            ("v2", 1): SynthesizerTrnMs768NSFsid, ("v2", 0): SynthesizerTrnMs768NSFsid_nono,
        }.get((self.version, self.if_f0), SynthesizerTrnMs256NSFsid)
        net_g = synthesizer(*config, is_half=self.config.is_half)
        del net_g.enc_q
        net_g.load_state_dict(checkpoint["weight"], strict=False)
        net_g.eval().to(self.config.device)
        self.net_g = net_g.half() if self.config.is_half else net_g.float()
        previous = self.pipeline
        self.pipeline = Pipeline(self.target_sr, self.config)
        if previous is not None and hasattr(previous, "model_rmvpe"):
            self.pipeline.model_rmvpe = previous.model_rmvpe  # same pitch model for every voice model
        self.model_key = key

    def _prepare_windows_ml(self, settings):
        from concurrent.futures import CancelledError
        from infer.modules.vc.pipeline import Pipeline
        if settings.f0method != "rmvpe":
            raise FileConversionError(compute_backend.UNSUPPORTED_WINML)
        path = Path(settings.model_path).resolve(strict=True)
        key = model_file_signature(path)
        if key is None:
            raise FileConversionError("モデルファイルが見つかりません。")

        def cancelled():
            return ((self.abort_event is not None and self.abort_event.is_set())
                    or (self.prepare_cancel is not None and self.prepare_cancel.is_set()))

        def progress(stage):
            if self.winml_progress is not None:
                self.winml_progress(stage)
            if self.prepare_stage is not None:
                component = stage.partition("/")[0]
                self.prepare_stage(component)

        self._abort_point()
        if self.model_key == key:
            return  # Already prepared, so a regular stop still saves the current file.
        try:
            if cancelled():
                raise CancelledError()
            if self.hubert is None:
                self.config = self.windows_ml.file_config()
                self.hubert, self._winml_pitch = self.windows_ml.prepare_shared(
                    PROJECT_ROOT / "assets", cancel=cancelled, progress=progress)
            if cancelled():
                raise CancelledError()
            self.model_key = None
            if self.net_g is not None:
                self.net_g.close()
            self.net_g = self.pipeline = None
            voice = self.windows_ml.prepare_file(path, cancel=cancelled, progress=progress)
            try:
                if cancelled():
                    raise CancelledError()
                if model_file_signature(path) != key:
                    raise FileConversionError("検査中に入力ファイルが変更されました。再検査してください。")
                devices = [component.session.device for component in
                           (voice, self.hubert, self._winml_pitch)]
                if any(device != devices[0] for device in devices):
                    raise compute_backend.ComputeUnavailableError("ONNX GPU device changed. Reopen the engine.")
                pipeline = Pipeline(voice.sample_rate, self.config)
                pipeline.model_rmvpe = self._winml_pitch
            except BaseException:
                voice.close()
                raise
            self.target_sr, self.if_f0, self.version = voice.sample_rate, 1, "v2"
            self.net_g, self.pipeline, self.model_key = voice, pipeline, key
        except CancelledError as exc:
            raise FileConversionAborted() from exc
        finally:
            if self.prepare_stage is not None:
                self.prepare_stage("")

    def prepare(self, settings):
        try:
            if not self._injected_winml:
                compute_backend.require_algorithm(settings.f0method)
                if compute_backend.active_backend() == compute_backend.WINDOWS_ML:
                    from rvc_ui_layout_prototype.winml_selection import selected_windows_ml
                    from infer.modules.onnx.winml_session import device_info
                    # A controller survives multiple batches. Validate before any
                    # model-key shortcut, including the same DXGI slot after reset.
                    selected = selected_windows_ml()
                    if selected is None or (self.windows_ml is not None and self.windows_ml != selected):
                        raise compute_backend.ComputeUnavailableError(compute_backend.UNAVAILABLE)
                    if self.hubert is not None:
                        current = device_info(selected.device_id)["LUID"]
                        for component in (self.hubert, self._winml_pitch, self.net_g):
                            if component is not None and component.session.device.get("LUID") != current:
                                raise compute_backend.ComputeUnavailableError(compute_backend.UNAVAILABLE)
                    self.windows_ml = selected
                elif self.windows_ml is not None:
                    self.release()
            if self.windows_ml is not None:
                return self._prepare_windows_ml(settings)
        except compute_backend.ComputeUnavailableError:
            if self.windows_ml is not None:
                self.release()
            raise
        self._ensure_runtime()
        self._ensure_hubert()
        self._ensure_model(settings.model_path)

    def _abort_point(self):
        if self.abort_check is not None:
            self.abort_check()

    def _dpdfnet_fallback(self, reason):
        # Don't keep retrying a failed graph for every track in the same batch.
        self.dpdfnet_cpu_fallback = True
        logger.warning("DPDFNet continuing on CPU: %s", reason)

    def _prepare_input_audio(self, audio, rate, settings):
        if not settings.dpdfnet_enabled:
            return audio
        from file_denoise import denoise_input, INPUT_ERROR
        options = {}
        if (not self.dpdfnet_cpu_fallback and self.windows_ml is None
                and compute_backend.dpdfnet_cuda_requested()):
            # Denoising runs before model preparation, including on the first track.
            try:
                self._ensure_runtime()
            except Exception as exc:
                raise ModelPreparationError(str(exc)) from exc
            options.update(cuda_device=compute_backend.dpdfnet_cuda_device(self.config),
                           on_fallback=self._dpdfnet_fallback)
        try:
            enhanced = denoise_input(audio, rate,
                PROJECT_ROOT / 'assets' / 'dpdfnet' / 'dpdfnet2_48khz_hr.onnx', self._abort_point, **options)
        except (FileConversionAborted, MediaCancelled):
            raise
        except Exception as exc:
            raise FileConversionError(INPUT_ERROR.format(error=str(exc))) from exc
        from scipy.signal import resample_poly
        import numpy as np
        self._abort_point()
        divisor = gcd(int(rate), 16000)
        return np.asarray(resample_poly(enhanced, 16000 // divisor, int(rate) // divisor), dtype=np.float32)

    def convert(self, job, settings):
        try:
            self._track_index, self._track_count = 0, 1
            result = self._convert(job, settings)
            self._progress(1.0)
            return result
        except MediaCancelled as exc:  # only the quit signal is passed to file_media
            raise FileConversionAborted() from exc

    def _convert(self, job, settings):
        import numpy as np
        cancel = self.abort_event
        inspection = preflight(job.source, settings.output_format, settings.resample_sr,
                               settings.video_format, job.audio_track, cancel=cancel)
        if inspection.error:
            raise FileConversionError(inspection.error)
        if job.source_stamp is not None and job.source_stamp != inspection.info.stamp:
            raise FileConversionError("検査中に入力ファイルが変更されました。再検査してください。")
        if job.audio_track == 'all':
            return self._convert_all(job, settings, inspection.info)
        video = settings.video_format if inspection.info.video_codecs else ''
        self._progress(.03)
        # Decode the ENTIRE selected audio before loading HuBERT/the voice model.
        # Keep the established soundfile downmix/resampler for ordinary audio files.
        decode_rate = 48000 if settings.dpdfnet_enabled else 16000
        if not inspection.info.video_codecs and inspection.track == 0:
            audio = decode_audio(job.source, decode_rate, cancel=cancel)
        else:
            audio = decode(job.source, inspection.track, rate=decode_rate, cancel=cancel)
        self._abort_point()
        if fingerprint(job.source) != inspection.info.stamp:
            raise FileConversionError("検査中に入力ファイルが変更されました。再検査してください。")
        duration = len(audio) / decode_rate
        reserve = int(duration * 48000 * 8)
        if video:
            reserve += inspection.info.stamp[0]
        validate_destination(job.target, reserve)
        self._progress(.10)
        audio = self._prepare_input_audio(audio, decode_rate, settings)
        converted, output_sr = self._infer_audio(audio, job.source, settings)
        del audio
        self._progress(.90)
        self._abort_point()  # quit during the last segment: drop the result instead of saving it
        if video:
            count = round(duration * output_sr)
            converted = converted[:count] if len(converted) >= count else np.pad(converted, (0, count - len(converted)))
        try:
            if fingerprint(job.source) != inspection.info.stamp:
                raise FileConversionError("検査中に入力ファイルが変更されました。再検査してください。")
            write_result(job.target, converted, output_sr, settings.output_format,
                         job.source, inspection.track, video, cancel=cancel)
        except (FileConversionAborted, MediaCancelled):
            raise  # quitting: no recovery file
        except Exception as exc:
            self._abort_point()
            recovery = plan_targets([job.target], Path(job.target).parent, "recovered", "wav")[0]
            try:
                write_audio(recovery, converted, output_sr, "wav")
            except Exception as recovery_error:
                raise FileConversionError("保存に失敗しました。復旧用音声も保存できません: "
                                          + str(exc) + " / " + str(recovery_error)) from exc
            raise FileConversionError("保存に失敗しました。変換済み音声を保存しました: "
                                      + recovery + "\n" + str(exc)) from exc
        return job.target

    def _infer_audio(self, audio, source, settings):
        import numpy as np
        try:
            self._track_progress(.06)
            self.prepare(settings)
            self._track_progress(.16)
        except FileConversionAborted:
            raise
        except Exception as exc:
            raise ModelPreparationError(str(exc)) from exc
        if self.abort_check is not None:
            self.abort_check()
        from infer.modules.vc import pipeline as pipeline_module
        peak = np.abs(audio).max() / 0.95
        if peak > 1:
            audio = audio / peak
        self._run += 1
        # Harvest results are cached by this key; a unique key per run keeps an edited file fresh.
        cache_key = "%s#%d" % (source, self._run)
        # A preset without an Index may retain a nonzero slider default. Never
        # downgrade a requested Index to that mode if its file disappeared.
        index_rate = float(settings.index_rate) if settings.index_path else 0.0
        index_path = settings.index_path if index_rate > 0 else ""
        if index_path and not Path(index_path).is_file():
            raise FileConversionError(MISSING_INDEX)
        self.pipeline.progress_hook = lambda value: self._track_progress(.16 + .74 * value)
        self.pipeline.segment_hook = self.abort_check  # checked between inference segments
        try:
            converted = self.pipeline.pipeline(
                self.hubert, self.net_g, 0, audio, cache_key, [0, 0, 0],
                int(settings.pitch), file_algorithm(settings.f0method), index_path,
                index_rate, self.if_f0, int(settings.filter_radius),
                self.target_sr, int(settings.resample_sr), float(settings.rms_mix_rate),
                self.version, float(settings.protect), None, float_output=True)
        finally:
            self.pipeline.segment_hook = None
            self.pipeline.progress_hook = None
            pipeline_module.input_audio_path2wav.pop(cache_key, None)
            pipeline_module.cache_harvest_f0.cache_clear()
        # Reject bad synthesis before storing tracks or attempting a recovery WAV.
        if not np.size(converted) or not np.isfinite(converted).all():
            raise FileConversionError("音声データが空か、壊れています。")
        resample_sr = int(settings.resample_sr)
        output_sr = resample_sr if self.target_sr != resample_sr >= 16000 else self.target_sr
        self._track_progress(.90)
        if settings.output_noise_cancel:
            from file_denoise import denoise_output, OUTPUT_ERROR
            try:
                converted = denoise_output(converted, output_sr, self.config.device, self._abort_point)
            except (FileConversionAborted, MediaCancelled):
                raise
            except Exception as exc:
                raise FileConversionError(OUTPUT_ERROR.format(error=str(exc))) from exc
            # Keep the file pipeline's existing 0.99 peak ceiling after filtering.
            peak = float(np.max(np.abs(converted)))
            if peak > 0.99:
                converted *= 0.99 / peak
        return converted, output_sr

    def _convert_all(self, job, settings, info):
        """One inference per track, one shared model; disk-backed results limit RAM."""
        import numpy as np
        cancel = self.abort_event
        self._track_count = max(1, len(info.tracks))
        self._progress(.03)
        video = settings.video_format if info.video_codecs else ''
        targets = [job.target] if video else plan_track_targets(job.target, len(info.tracks))
        # Input and output .npy files remain on the destination volume during
        # muxing. Budget another float32 stream per track for the published files.
        decode_rate = 48000 if settings.dpdfnet_enabled else 16000
        output_rate = max(48000, int(settings.resample_sr))
        bytes_per_second = max(48000 * 12, 4 * (decode_rate + 2 * output_rate))
        reserve = int(max(info.duration, 1) * bytes_per_second * len(info.tracks))
        for target in targets:
            validate_destination(target, reserve + (info.stamp[0] if video else 0))
        results = {}
        published = {}
        with tempfile.TemporaryDirectory(prefix='.rvc-tracks-', dir=Path(job.target).parent) as folder:
            # Decode every track before loading models, including late decode failures.
            for i, track in enumerate(info.tracks):
                data = (decode_audio(job.source, decode_rate, cancel=cancel) if not info.video_codecs and track.ordinal == 0
                        else decode(job.source, track.ordinal, rate=decode_rate, cancel=cancel))
                np.save(Path(folder) / f'input-{track.ordinal}.npy', data)
                del data
                self._progress(.03 + .07 * (i + 1) / self._track_count)
                self._abort_point()
            try:
                for i, track in enumerate(info.tracks):
                    self._track_index = i
                    if fingerprint(job.source) != info.stamp:
                        raise FileConversionError('検査中に入力ファイルが変更されました。再検査してください。')
                    data = np.load(Path(folder) / f'input-{track.ordinal}.npy')
                    count = len(data)
                    data = self._prepare_input_audio(data, decode_rate, settings)
                    converted, output_sr = self._infer_audio(data, job.source, settings)
                    del data
                    self._abort_point()
                    if video:
                        count = round(count / decode_rate * output_sr)
                        converted = converted[:count] if len(converted) >= count else np.pad(converted, (0, count - len(converted)))
                    path = Path(folder) / f'output-{track.ordinal}.npy'
                    np.save(path, converted)
                    del converted
                    results[track.ordinal] = np.load(path, mmap_mode='r')
                    self._track_progress(1.0)
                if fingerprint(job.source) != info.stamp:
                    raise FileConversionError('検査中に入力ファイルが変更されました。再検査してください。')
                if video:
                    write_result(job.target, results, output_sr, settings.output_format,
                                 job.source, 'all', video, cancel=cancel)
                else:
                    for target, (ordinal, data) in zip(targets, results.items()):
                        self._abort_point()
                        write_result(target, data, output_sr, settings.output_format, cancel=cancel)
                        published[ordinal] = target
                        self._progress(.90 + .09 * len(published) / len(targets))
                return '\n'.join(targets)
            except (FileConversionAborted, MediaCancelled):
                # Each completed track is already public and may have been
                # replaced by the user. Only discard our private temporary files.
                raise
            except Exception as exc:
                # A failed video mux needs every track. A split audio export
                # needs only tracks that have not already been published.
                for ordinal, data in results.items():
                    self._abort_point()
                    if ordinal in published:
                        continue
                    try:
                        path = plan_targets([job.target], Path(job.target).parent,
                                            f'recovered_track{ordinal + 1}', 'wav')[0]
                        write_audio(path, data, output_sr, 'wav')
                        published[ordinal] = path
                    except Exception:
                        logger.exception('could not save recovered track')
                if published:
                    raise FileConversionError(str(exc) + '\n' + '\n'.join(published.values())) from exc
                raise
            finally:
                for data in results.values():
                    data._mmap.close()

    def release(self):
        had_windows_ml = self.windows_ml is not None
        if had_windows_ml:
            for component in (self.net_g, self._winml_pitch, self.hubert):
                if component is not None:
                    component.close()
            self._winml_pitch = self.config = None
            if not self._injected_winml:
                self.windows_ml = None
        self.hubert = self.net_g = self.pipeline = None
        self.model_key = None
        if had_windows_ml:
            return
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass


class FileConversionWorker(QThread):
    progress = Signal(int)
    preparing = Signal(str)
    started_file = Signal(int, int, str)   # index, total, source
    file_finished = Signal(int, str, str)  # index, target ("" on failure), error ("" on success)
    failed = Signal(str)                   # the model or runtime could not be loaded
    completed = Signal(bool)               # cancelled, before native thread.finished

    def __init__(self, engine, jobs, settings, cancel_event, abort_event=None):
        super().__init__()
        self.engine = engine
        self.jobs = list(jobs)
        self.settings = settings
        self.cancel_event = cancel_event
        self.abort_event = abort_event if abort_event is not None else threading.Event()

        self._start_percent = 0
        self._last_percent = -1

    def _emit_progress(self, percent):
        if percent > self._last_percent:
            self._last_percent = percent
            self.progress.emit(percent)

    def _abort_check(self):
        if self.abort_event.is_set():
            raise FileConversionAborted()

    def run(self):
        from error_text import describe_error
        self.engine.abort_check = self._abort_check
        self.engine.abort_event = self.abort_event
        if isinstance(self.engine, FileConversionEngine):
            self.engine.prepare_cancel = self.cancel_event
            self.engine.prepare_stage = self.preparing.emit
            self.engine.dpdfnet_cpu_fallback = False
        try:
            total = len(self.jobs)
            for index, job in enumerate(self.jobs):
                if self.cancel_event.is_set():
                    break
                self.started_file.emit(index, total, job.source)
                # Each file has equal weight in a batch. Reserve 100% until the
                # destination is committed, including the last track in a video.
                def report(portion, current=index):
                    fraction = (current + max(0.0, min(1.0, portion))) / total
                    self._emit_progress(int(self._start_percent + (100 - self._start_percent) * fraction))
                self.engine.progress_callback = report
                report(0)
                try:
                    target = self.engine.convert(job, self.settings)
                except FileConversionAborted:
                    logger.info("file conversion: cancelled during preparation or shutdown: %s", job.source)
                    break
                except ModelPreparationError as exc:
                    compute_backend.record_device_failure(exc.__cause__ or exc)
                    logger.exception("file conversion: model load failed")
                    self.failed.emit(describe_error(exc))
                    break
                except Exception as exc:
                    compute_backend.record_device_failure(exc)
                    logger.exception("file conversion failed: %s", job.source)
                    report(1)
                    self.file_finished.emit(index, "", describe_error(exc))
                else:
                    report(1)
                    self.file_finished.emit(index, target or job.target, "")
        finally:
            self.engine.progress_callback = None
            self.engine.abort_check = None
            self.engine.abort_event = None
            if isinstance(self.engine, FileConversionEngine):
                self.engine.prepare_cancel = self.engine.prepare_stage = None
            self.completed.emit(self.cancel_event.is_set())


class FileConversionController(QObject):
    """Owns one worker thread at a time; the engine (and its loaded models) is kept between runs."""
    progress = Signal(int)
    preparing = Signal(str)
    started_file = Signal(int, int, str)
    file_finished = Signal(int, str, str)
    failed = Signal(str)
    finished = Signal(bool)

    def __init__(self, parent=None, engine=None):
        super().__init__(parent)
        self.engine = engine if engine is not None else FileConversionEngine()
        self._thread = None
        self._worker = None
        self._cancel = threading.Event()
        self._abort = threading.Event()

    @property
    def is_running(self):
        return self._thread is not None

    def start(self, jobs, settings, *, worker_type=None):
        if self._thread is not None:
            return False
        self._cancel = threading.Event()
        self._abort = threading.Event()
        worker = (worker_type or FileConversionWorker)(self.engine, jobs, settings, self._cancel, self._abort)
        worker.progress.connect(self.progress)
        worker.preparing.connect(self.preparing)
        worker.started_file.connect(self.started_file)
        worker.file_finished.connect(self.file_finished)
        worker.failed.connect(self.failed)
        self._last_cancelled = False
        worker.completed.connect(self._remember_cancelled)
        # The native thread ends when run() returns; no queued quit or deletion of
        # a moved QObject is needed while the GUI may be waiting during shutdown.
        worker.finished.connect(self._on_thread_finished)
        self._thread = self._worker = worker
        worker.start()
        return True

    def _remember_cancelled(self, cancelled):
        self._last_cancelled = bool(cancelled)

    def _on_thread_finished(self):
        thread = self._thread
        self._thread = self._worker = None
        if thread is not None:
            # QThread.finished is emitted just before the native thread exits, and this worker has
            # no Qt parent: dropping the last Python reference deletes the C++ QThread at once.
            # Wait for the thread to end so it is never destroyed while still running.
            thread.wait()
            thread.deleteLater()
        self.finished.emit(self._last_cancelled)

    def cancel(self):
        """Stop model preparation, or finish and save a file already being converted."""
        self._cancel.set()

    def abort(self):
        """Closing the app: also drops the file being converted at the next inference segment."""
        self._cancel.set()
        self._abort.set()

    def wait(self, milliseconds=None):
        thread = self._thread
        if thread is None:
            return True
        return thread.wait() if milliseconds is None else thread.wait(milliseconds)

    def shutdown(self):
        self.abort()
        self.wait()
        self.engine.release()
