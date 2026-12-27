"""Headless realtime backend bridge for newRVCv2.

This module keeps the PySide UI separated from the old FreeSimpleGUI runtime
while reusing the same realtime RVC processing chain.
"""

from __future__ import annotations

import multiprocessing
import gc
import logging
import math
import os
import sys
import tempfile
import threading
import time
import traceback
import copy
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from multiprocessing import Queue, cpu_count
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, QTimer, Signal


PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from rvc_ui_layout_prototype.app_environment import PROFILE

from rvc_ui_layout_prototype.device_selection import match_device
from rvc_ui_layout_prototype.wasapi_rate import check_endpoint
from configs import compute_backend
from infer.lib.model_identity import model_file_signature
from rvc_ui_layout_prototype.model_settings import max_processes
from rvc_ui_layout_prototype.realtime_timing import (
    FADE_KEY, LOOKAHEAD_KEY, RealtimeTiming, timing_seconds,
    DEFAULT_MONITOR_DELAY_MS, monitor_delay_ms,
)
from rvc_ui_layout_prototype.error_text import audio_error_text, describe_error
from rvc_ui_layout_prototype.startup_diagnostics import diagnostic_event, diagnostic_request_id, get_diagnostics

os.environ.setdefault("OMP_NUM_THREADS", "4")
if sys.platform == "darwin":
    os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")


np = None
torch = None
F = None
tat = None
sd = None
rvc_for_realtime = None
Config = None
create_realtime_denoiser = None
create_dpdfnet_input_enhancer = None
DPDFNET_MODEL_SHA256 = None
run_cuda_graph = None
get_cuda_graph_stats = None
_VoiceIndexError = ()  # Lazy import with the rest of the inference modules.
_runtime_loaded = False
_runtime_lock = threading.Lock()
REALTIME_DEBUG = os.environ.get("RVC_REALTIME_DEBUG") == "1"


def _app_data_dir() -> Path:
    return PROFILE.data_directory(PROJECT_ROOT)


_backend_data_dir = _app_data_dir()
try:
    (_backend_data_dir / "logs").mkdir(parents=True, exist_ok=True)
except OSError:
    if PROFILE.development:
        raise  # Do not write development logs into release or shared fallback data.
    _backend_data_dir = Path(tempfile.gettempdir()) / "NewRVCv2 Realtime Client"
    (_backend_data_dir / "logs").mkdir(parents=True, exist_ok=True)
BACKEND_LOG_PATH = _backend_data_dir / "logs" / "realtime_backend.log"
_logger = logging.getLogger("newrvcv2.realtime")
if not _logger.handlers:
    _logger.setLevel(logging.INFO)
    _logger.propagate = False
    handler = RotatingFileHandler(
        BACKEND_LOG_PATH,
        maxBytes=2 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    _logger.addHandler(handler)


class BackendError(RuntimeError):
    pass


class _CallbackTimingStats:
    def __init__(self, window_size: int = 4096):
        self._values = deque(maxlen=max(32, int(window_size)))
        self._count = 0
        self._total_ms = 0.0
        self._max_ms = 0.0
        self._budget_ms = 0.0
        self._deadline_misses = 0

    def reset(self, budget_ms: float) -> None:
        self._values.clear()
        self._count = 0
        self._total_ms = 0.0
        self._max_ms = 0.0
        self._budget_ms = max(0.0, float(budget_ms))
        self._deadline_misses = 0

    def record(self, elapsed_ms: float) -> None:
        value = max(0.0, float(elapsed_ms))
        self._values.append(value)
        self._count += 1
        self._total_ms += value
        self._max_ms = max(self._max_ms, value)
        if self._budget_ms and value > self._budget_ms:
            self._deadline_misses += 1

    @staticmethod
    def _percentile(values, fraction: float) -> float:
        if not values:
            return 0.0
        ordered = sorted(values)
        index = min(len(ordered) - 1, int(round((len(ordered) - 1) * fraction)))
        return float(ordered[index])

    def snapshot(self) -> dict:
        values = list(self._values)
        return {
            "callbacks": self._count,
            "window_callbacks": len(values),
            "average_ms": self._total_ms / self._count if self._count else 0.0,
            "p95_ms": self._percentile(values, 0.95),
            "p99_ms": self._percentile(values, 0.99),
            "max_ms": self._max_ms,
            "budget_ms": self._budget_ms,
            "deadline_misses": self._deadline_misses,
        }


def _load_runtime_modules() -> None:
    global np, torch, F, tat, sd, rvc_for_realtime, Config
    global create_realtime_denoiser, create_dpdfnet_input_enhancer
    global DPDFNET_MODEL_SHA256, run_cuda_graph, get_cuda_graph_stats
    global _runtime_loaded, _VoiceIndexError
    if _runtime_loaded:
        return
    with _runtime_lock:
        if _runtime_loaded:
            return
        import numpy as _np
        import sounddevice as _sd
        import torch as _torch
        import torch.nn.functional as _F
        import torchaudio.transforms as _tat

        from configs.config import Config as _Config
        from infer.lib import rtrvc as _rvc_for_realtime
        from infer.lib.index_blend import VoiceIndexError as _VoiceIndexError
        from tools.dpdfnet_stream import (
            DPDFNET_MODEL_SHA256 as _DPDFNET_MODEL_SHA256,
            create_dpdfnet_input_enhancer as _create_input_enhancer,
        )
        from tools.realtime_denoise import create_realtime_denoiser as _create_denoiser
        from tools.cuda_graph import (
            get_cuda_graph_stats as _get_cuda_graph_stats,
            run_cuda_graph as _run_cuda_graph,
        )

        np = _np
        torch = _torch
        F = _F
        tat = _tat
        sd = _sd
        Config = _Config
        rvc_for_realtime = _rvc_for_realtime
        create_realtime_denoiser = _create_denoiser
        create_dpdfnet_input_enhancer = _create_input_enhancer
        DPDFNET_MODEL_SHA256 = _DPDFNET_MODEL_SHA256
        run_cuda_graph = _run_cuda_graph
        get_cuda_graph_stats = _get_cuda_graph_stats
        multiprocessing.freeze_support()
        _runtime_loaded = True


def _debug(message: str, *args) -> None:
    _logger.info(message, *args)
    if REALTIME_DEBUG:
        print("[newRVCv2 backend] " + (message % args if args else message), flush=True)


def _normalize_lookup(value: str) -> str:
    return "".join(ch for ch in str(value or "").casefold() if ch.isalnum())


def _normalize_hostapi(value: str) -> str:
    key = _normalize_lookup(value)
    if key.startswith("windows"):
        key = key[len("windows") :]
    aliases = {
        "wasapi": "wasapi",
        "directsound": "directsound",
        "ds": "directsound",
        "mme": "mme",
        "asio": "asio",
        "wdmks": "wdmks",
    }
    return aliases.get(key, key)


def _is_asio_hostapi(value: str) -> bool:
    return _normalize_hostapi(value) == "asio"


def _optional_int(value) -> Optional[int]:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None



def phase_vocoder(a, b, fade_out, fade_in):
    window = torch.sqrt(fade_out * fade_in)
    fa = torch.fft.rfft(a * window)
    fb = torch.fft.rfft(b * window)
    absab = torch.abs(fa) + torch.abs(fb)
    n = a.shape[0]
    if n % 2 == 0:
        absab[1:-1] *= 2
    else:
        absab[1:] *= 2
    phia = torch.angle(fa)
    phib = torch.angle(fb)
    deltaphase = phib - phia
    deltaphase = deltaphase - 2 * np.pi * torch.floor(deltaphase / 2 / np.pi + 0.5)
    w = 2 * np.pi * torch.arange(n // 2 + 1).to(a) + deltaphase
    t = torch.arange(n).unsqueeze(-1).to(a) / n
    # Partition time, never frequency, to preserve each original reduction.
    # At 192 kHz / 150 ms a full cosine matrix alone would exceed 1.5 GiB.
    row_bytes = w.numel() * w.element_size()
    rows = max(1, (32 * 1024**2) // row_bytes)
    parts = []
    for block in t.split(rows):
        phase = w * block
        phase.add_(phia).cos_().mul_(absab)
        parts.append(phase.sum(-1))
        del phase
    mixed = parts[0] if len(parts) == 1 else torch.cat(parts)
    return a * (fade_out**2) + b * (fade_in**2) + mixed * window / n


def fast_to_mono(indata):
    if indata.ndim == 1:
        return indata.astype(np.float32, copy=False)
    if indata.shape[1] == 1:
        return np.ascontiguousarray(indata[:, 0], dtype=np.float32)
    return np.ascontiguousarray(indata.mean(axis=1, dtype=np.float32))


def frame_rms_np(audio, frame_length: int, hop_length: int):
    if audio.size == 0:
        return np.empty(0, dtype=np.float32)
    pad = frame_length // 2
    padded = np.pad(audio.astype(np.float32, copy=False), (pad, pad), mode="constant")
    if padded.shape[0] < frame_length:
        padded = np.pad(padded, (0, frame_length - padded.shape[0]), mode="constant")
    frame_count = 1 + (padded.shape[0] - frame_length) // hop_length
    if frame_count <= 0:
        return np.empty(0, dtype=np.float32)
    frames = np.lib.stride_tricks.as_strided(
        padded,
        shape=(frame_count, frame_length),
        strides=(padded.strides[0] * hop_length, padded.strides[0]),
        writeable=False,
    )
    return np.sqrt(np.maximum(np.mean(frames * frames, axis=1), 1e-12)).astype(
        np.float32,
        copy=False,
    )


def frame_rms_torch(audio, frame_length: int, hop_length: int):
    if audio.numel() == 0:
        return audio.new_zeros((1, 0))
    pad = frame_length // 2
    padded = F.pad(audio.float().view(1, 1, -1), (pad, pad), mode="constant")
    if padded.shape[-1] < frame_length:
        padded = F.pad(padded, (0, frame_length - padded.shape[-1]), mode="constant")
    frames = padded.unfold(-1, frame_length, hop_length)
    return torch.sqrt(torch.clamp(frames.square().mean(dim=-1), min=1e-12)).view(1, -1)


class Harvest(multiprocessing.Process):
    def __init__(self, inp_q, opt_q):
        multiprocessing.Process.__init__(self)
        self.inp_q = inp_q
        self.opt_q = opt_q

    def run(self):
        import numpy as _np
        import pyworld

        while True:
            idx, x, res_f0, n_cpu, ts = self.inp_q.get()
            try:
                f0, _ = pyworld.harvest(
                    x.astype(_np.double),
                    fs=16000,
                    f0_ceil=1100,
                    f0_floor=50,
                    frame_period=10,
                )
            except Exception:
                # Report the failed part (None) instead of dying: the waiting audio
                # thread then raises a clear error rather than timing out.
                traceback.print_exc()
                f0 = None
            try:
                res_f0[idx] = f0
                if len(res_f0.keys()) >= n_cpu:
                    self.opt_q.put(ts)
            except Exception:
                traceback.print_exc()  # e.g. the parent's manager is gone; keep serving


class _PoolQueue:
    """Stable queue handle for RVC: the pool replaces its queues when it kills workers."""

    def __init__(self, pool, name):
        self._pool = pool
        self._name = name

    def put(self, *args, **kwargs):
        return getattr(self._pool, self._name).put(*args, **kwargs)

    def get(self, *args, **kwargs):
        return getattr(self._pool, self._name).get(*args, **kwargs)


class _HarvestPool:
    """Harvest worker processes and their two queues.

    A worker waiting in inp_q.get() holds the queue's read lock; terminating it can
    leave that lock held, so the next workers on the same queue never get work. Any
    time a worker is killed or found dead, every worker is stopped and both queues are
    replaced. RVC holds the _PoolQueue handles (input/output), so it follows along.
    """

    def __init__(self):
        self.inp_q = Queue()
        self.opt_q = Queue()
        self.input = _PoolQueue(self, "inp_q")
        self.output = _PoolQueue(self, "opt_q")
        self.processes = []
        self.n_cpu = 0
        self.lock = threading.RLock()
        self._restart_guard = threading.Lock()
        self._restart_epoch = 0

    def ensure_started(self, n_cpu: int) -> None:
        with self.lock:
            target = max(1, min(int(n_cpu), max_processes()))
            alive = [process for process in self.processes if process.is_alive()]
            if len(alive) != len(self.processes) or len(alive) > target:
                self._stop_all_locked()
            while len(self.processes) < target:
                process = Harvest(self.inp_q, self.opt_q)
                process.daemon = True
                process.start()
                self.processes.append(process)
            self.n_cpu = len(self.processes)

    def _stop_all_locked(self) -> None:
        for process in self.processes:
            if process.is_alive():
                process.terminate()
        for process in self.processes:
            process.join(timeout=1.0)
        self.processes = []
        self.n_cpu = 0
        old = (self.inp_q, self.opt_q)
        # Fresh queues also drop parts still queued for a block that already gave up.
        self.inp_q, self.opt_q = Queue(), Queue()
        for item in old:
            try:
                item.cancel_join_thread()
                item.close()
            except Exception:
                pass

    def shutdown(self) -> None:
        with self.lock:
            # A restart queued before shutdown must not resurrect the pool.
            self._restart_epoch += 1
            self._stop_all_locked()

    def restart_async(self) -> None:
        """Schedule recovery without terminating or joining on the caller thread.

        This does not auto-resume conversion or change the Harvest timeout.
        The existing callback error path still stops conversion safely.
        """
        if not self._restart_guard.acquire(blocking=False):
            return  # A recovery is already queued or running.
        epoch = self._restart_epoch
        worker = threading.Thread(target=self._restart_workers, args=(epoch,),
                                  daemon=True, name="harvest-restart")
        try:
            worker.start()
        except Exception:
            self._restart_guard.release()
            raise

    def _restart_workers(self, epoch: int) -> None:
        try:
            with self.lock:
                if epoch != self._restart_epoch:
                    return
                count = self.n_cpu
                self._stop_all_locked()
                if count:
                    # RLock keeps shutdown serialized across teardown and start.
                    self.ensure_started(count)
        except Exception:
            _logger.exception("Harvest worker recovery failed")
        finally:
            self._restart_guard.release()


_harvest_pool = _HarvestPool()


@dataclass
class RealtimeSettings:
    model_path: str
    index_path: str
    index_rate: float
    audio_host: str
    audio_input: str
    audio_output: str
    audio_input_index: Optional[int]
    audio_output_index: Optional[int]
    sample_rate: int
    sample_rate_mode: str
    wasapi_exclusive: bool
    f0method: str
    threhold: int
    pitch: int
    adaptive_f0_enabled: bool
    adaptive_f0_user_profile: str
    adaptive_f0_target_profile: str
    adaptive_f0_center_strength: float
    adaptive_f0_range_strength: float
    adaptive_f0_residual_pitch: float
    adaptive_f0_max_center_shift: float
    adaptive_f0_max_range_warp: float
    adaptive_f0_ramp_ms: float
    formant: float
    block_time: float
    fade_time: float
    lookahead_time: float
    extra_time: float
    dpdfnet_enabled: bool
    input_noise_mix: float
    input_noise_fade_ms: float
    output_noise_reduce: bool
    noise_reduce_backend: str
    use_pv: bool
    rms_mix_rate: float
    n_cpu: int
    output_mode: str
    output_enabled: bool = True
    monitor_enabled: bool = False
    monitor_volume: float = 1.0
    audio_monitor: str = ""
    audio_monitor_index: Optional[int] = None
    audio_monitor_host: str = ""
    # Runtime-only: send the (pre-enhanced) microphone signal instead of the
    # converted voice. Never persisted; a live toggle that needs no reload.
    passthrough: bool = False
    # Temporary input/output gain in dB (0 = unchanged); live, no reload.
    input_gain_db: float = 0.0
    output_gain_db: float = 0.0
    # Runtime-only mutes (the monitor mute is folded into monitor_volume).
    input_muted: bool = False
    output_muted: bool = False
    # Program setting: original monitor without the cushion/catch-up (live).
    monitor_low_latency: bool = False
    monitor_delay_ms: int = DEFAULT_MONITOR_DELAY_MS
    auto_device_sample_rate: bool = True
    # 子音・息の保護 in file-pipeline units: 0.5 = off, lower = stronger.
    protect: float = 0.5
    preset_id: Optional[str] = None

    @staticmethod
    def from_state(state: dict) -> "RealtimeSettings":
        from rvc_ui_layout_prototype.monitor_output import normalize_monitor_volume
        parameters = state.get("parameters") or {}
        model_path = str(state.get("model_path") or "").strip()
        index_path = str(state.get("index_path") or "").strip()
        index_rate = float(parameters.get("Index使用率", 0.0))

        if not model_path:
            raise BackendError("モデルを選んでください")
        if not Path(model_path).is_file():
            raise BackendError(f"モデルファイルが見つかりません: {model_path}")
        if not model_path.lower().endswith(".pth"):
            raise BackendError("モデルファイルは .pth を選択してください。")
        # A model without an Index is valid. A requested but missing
        # Index must not silently change the selected voice.
        if not index_path or not Path(index_path).is_file():
            if index_path and index_rate > 0:
                raise BackendError("Indexファイルが見つかりません。ファイルを選び直すか、Index使用率を0にしてください。")
            index_path = ""
            index_rate = 0.0

        audio_input = str(state.get("audio_input") or "").strip()
        audio_output = str(state.get("audio_output") or "").strip()
        if (
            not audio_input
            or audio_input.startswith("No input")
            or audio_input == "入力デバイスが見つかりません"
        ):
            raise BackendError("入力デバイスを選択してください。")
        if (
            not audio_output
            or audio_output.startswith("No output")
            or audio_output == "出力デバイスが見つかりません"
        ):
            raise BackendError("出力デバイスを選択してください。")

        f0method = str(state.get("algorithm") or "rmvpe")
        if f0method not in {"pm", "harvest", "crepe", "rmvpe", "fcpe"}:
            f0method = "rmvpe"
        # Do not replace a persisted algorithm with a different algorithm silently.
        compute_backend.require_algorithm(f0method)

        sample_rate = int(state.get("sample_rate") or 48000)
        n_cpu = int(parameters.get("プロセス数", 4))
        n_cpu = max(1, min(n_cpu, max_processes()))
        try:
            fade_time, lookahead_time = timing_seconds(parameters)
        except ValueError as exc:
            raise BackendError(str(exc)) from exc

        return RealtimeSettings(
            preset_id=state.get("preset_id"),
            model_path=model_path,
            index_path=index_path,
            index_rate=index_rate,
            audio_host=str(state.get("audio_host") or "").strip(),
            audio_input=audio_input,
            audio_output=audio_output,
            audio_input_index=_optional_int(state.get("audio_input_index")),
            audio_output_index=_optional_int(state.get("audio_output_index")),
            sample_rate=sample_rate,
            sample_rate_mode=str(state.get("sample_rate_mode") or "model"),
            wasapi_exclusive=bool(state.get("wasapi_exclusive")),
            f0method=f0method,
            threhold=int(parameters.get("ノイズゲート", -60)),
            pitch=int(parameters.get("ピッチ", 0)),
            formant=float(parameters.get("音色", parameters.get("声の太さ", 0.0))),
            adaptive_f0_enabled=bool(state.get("adaptive_f0_enabled", False)),
            adaptive_f0_user_profile=str(
                state.get("adaptive_f0_user_profile") or ""
            ).strip(),
            adaptive_f0_target_profile=str(
                state.get("adaptive_f0_target_profile") or ""
            ).strip(),
            adaptive_f0_center_strength=min(
                1.0, max(0.0, float(state.get("adaptive_f0_center_strength", 1.0)))
            ),
            adaptive_f0_range_strength=min(
                1.0, max(0.0, float(state.get("adaptive_f0_range_strength", 1.0)))
            ),
            adaptive_f0_residual_pitch=float(state.get("adaptive_f0_residual_pitch", 0.0)),
            adaptive_f0_max_center_shift=max(0.0, float(state.get("adaptive_f0_max_center_shift", 18.0))),
            adaptive_f0_max_range_warp=max(0.0, float(state.get("adaptive_f0_max_range_warp", 4.0))),
            adaptive_f0_ramp_ms=min(300.0, max(100.0, float(state.get("adaptive_f0_ramp_ms", 200.0)))),
            block_time=max(0.05, float(parameters.get("サンプリング長さ", parameters.get("サンプリング長", 0.5)))),
            fade_time=fade_time,
            lookahead_time=lookahead_time,
            extra_time=max(0.05, float(parameters.get("追加推論時間", 2.5))),
            dpdfnet_enabled=bool(state.get("dpdfnet_enabled", False)),
            input_noise_mix=min(1.0, max(0.0, float(state.get("input_noise_mix", 1.0)))),
            input_noise_fade_ms=max(1.0, float(state.get("input_noise_fade_ms", 20.0))),
            output_noise_reduce=bool(state.get("output_noise_cancel")),
            noise_reduce_backend=str(state.get("noise_reduce_backend") or "torchgate"),
            use_pv=bool(state.get("vocoder")),
            rms_mix_rate=float(parameters.get("音量バランス", parameters.get("モデル音量", 1.0))),
            n_cpu=n_cpu,
            output_mode=str(state.get("output_mode") or "raw"),
            output_enabled=bool(state.get("output_enabled", state.get("output_mode", "raw") in ("raw", "both"))),
            monitor_enabled=bool(state.get("monitor_enabled", state.get("output_mode") in ("monitor", "both"))),
            monitor_volume=0.0 if state.get("monitor_muted") else normalize_monitor_volume(state.get("monitor_volume", 1.0)),
            audio_monitor=str(state.get("audio_monitor") or ""),
            audio_monitor_index=_optional_int(state.get("audio_monitor_index")),
            audio_monitor_host=str(state.get("audio_monitor_host") or ""),
            passthrough=bool(state.get("passthrough", False)),
            input_gain_db=_gain_db(state.get("input_gain_db", 0.0)),
            output_gain_db=_gain_db(state.get("output_gain_db", 0.0)),
            input_muted=bool(state.get("input_muted", False)),
            output_muted=bool(state.get("output_muted", False)),
            monitor_low_latency=bool(state.get("monitor_low_latency", False)),
            monitor_delay_ms=monitor_delay_ms(state.get("monitor_delay_ms")),
            auto_device_sample_rate=bool(state.get("auto_device_sample_rate", True)),
            protect=protect_from_strength(parameters.get("子音・息の保護", 0)),
        )


GAIN_DB_RANGE = (-30.0, 30.0)


UNSUPPORTED_RATE_MESSAGE = "{rate} Hz では変換できません。デバイスのサンプルレートを 44100 Hz または 48000 Hz にしてください。"


def check_stream_samplerate(rate) -> None:
    """Block/pitch timing works in exact 10 ms steps; 22050 / 11025 Hz have none."""
    if int(rate) % 100:
        raise BackendError(UNSUPPORTED_RATE_MESSAGE.format(rate=int(rate)))


def effective_fade_time(settings) -> float:
    """A fade longer than the block runs at the block length (the saved value is kept)."""
    fade = float(settings.fade_time)
    block = math.floor(float(settings.block_time) * 100 + 1e-6) / 100  # fades use 10 ms steps
    return fade if fade <= block else max(0.01, block)


def protect_from_strength(value) -> float:
    """UI strength 0-100 (right = stronger) to the pipeline's protect value (0.5 = off)."""
    try:
        strength = float(value)
    except (TypeError, ValueError):
        return 0.5
    if not math.isfinite(strength):
        return 0.5
    return round(0.5 - max(0.0, min(100.0, strength)) / 200.0, 3)


def protect_to_strength(protect: float) -> int:
    return int(round((0.5 - max(0.0, min(0.5, float(protect)))) * 200))


def _gain_db(value) -> float:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(value):
        return 0.0
    return min(GAIN_DB_RANGE[1], max(GAIN_DB_RANGE[0], value))


def _gain_factor(gain_db: float) -> float:
    return 10.0 ** (float(gain_db) / 20.0)


STRUCTURAL_SETTING_FIELDS = (
    "model_path",
    "index_path",
    "audio_host",
    "audio_input",
    "audio_output",
    "audio_input_index",
    "audio_output_index",
    "sample_rate",
    "sample_rate_mode",
    "wasapi_exclusive",
    "auto_device_sample_rate",
    # Changing extractor or synthesis shape needs model loading, resampling
    # or graph capture. Reuse the debounced model worker and its warmup.
    "f0method",
    "formant",
    "block_time",
    "fade_time",
    "lookahead_time",
    "extra_time",
    "dpdfnet_enabled",
    "output_noise_reduce",
    "noise_reduce_backend",
    "n_cpu",
)

# Keep the configuration used to build and warm the model and stream buffers.
# Controls read by the callback or applied via update_settings need no rebuild.
PREPARED_SETTING_FIELDS = (
    "model_path",
    "index_path",
    "index_rate",
    "audio_host",
    "audio_input",
    "audio_output",
    "audio_input_index",
    "audio_output_index",
    "sample_rate",
    "sample_rate_mode",
    "wasapi_exclusive",
    "auto_device_sample_rate",
    "f0method",
    "formant",
    "adaptive_f0_enabled",
    "adaptive_f0_user_profile",
    "adaptive_f0_target_profile",
    "adaptive_f0_center_strength",
    "adaptive_f0_range_strength",
    "adaptive_f0_residual_pitch",
    "adaptive_f0_max_center_shift",
    "adaptive_f0_max_range_warp",
    "adaptive_f0_ramp_ms",
    "block_time",
    "fade_time",
    "lookahead_time",
    "extra_time",
    "dpdfnet_enabled",
    "output_noise_reduce",
    "noise_reduce_backend",
    "n_cpu",
)


ADAPTIVE_F0_IDENTITY_FIELDS = (
    "model_path",
    "f0method",
    "adaptive_f0_enabled",
    "adaptive_f0_user_profile",
    "adaptive_f0_target_profile",
    "adaptive_f0_max_center_shift",
    "adaptive_f0_max_range_warp",
    "adaptive_f0_ramp_ms",
)


def _adaptive_f0_identity(settings: Optional[RealtimeSettings]) -> Optional[tuple]:
    if settings is None:
        return None
    return tuple(getattr(settings, field) for field in ADAPTIVE_F0_IDENTITY_FIELDS)


def _settings_signature(settings: RealtimeSettings) -> tuple:
    return tuple(getattr(settings, field) for field in PREPARED_SETTING_FIELDS)


def _model_file_signatures(settings: RealtimeSettings) -> tuple:
    # Preparation-time disk checks only. Hot updates keep _settings_signature
    # pure and cannot relabel an old loaded model with a new on-disk identity.
    return (model_file_signature(settings.model_path),
            model_file_signature(settings.index_path) if settings.index_rate else None)


def _load_signature(settings) -> tuple:
    # Only changes requiring a new engine/stream invalidate an in-flight load.
    return tuple(getattr(settings, field, None) for field in STRUCTURAL_SETTING_FIELDS)


def _settings_need_restart(old: Optional[RealtimeSettings], new: RealtimeSettings) -> bool:
    if old is None:
        return False
    return _load_signature(old) != _load_signature(new)


@dataclass(frozen=True)
class _RouteLimits:
    """Immediate vetoes only. A model worker cannot enable an unconfirmed route."""
    input_muted: bool = False
    output_muted: bool = False
    output_enabled: bool = True
    monitor_enabled: bool = True
    monitor_muted: bool = False
    passthrough: bool = True

    @classmethod
    def from_state(cls, state):
        mode = state.get("output_mode", "raw")
        return cls(
            input_muted=bool(state.get("input_muted")),
            output_muted=bool(state.get("output_muted")),
            output_enabled=bool(state.get("output_enabled", mode in ("raw", "both"))),
            monitor_enabled=bool(state.get("monitor_enabled", mode in ("monitor", "both"))),
            monitor_muted=bool(state.get("monitor_muted")),
            passthrough=bool(state.get("passthrough")),
        )


def _empty_model_cache(device):
    if torch is not None and str(device).split(":")[0] == "cuda":
        with torch.cuda.device(device):
            torch.cuda.empty_cache()


class HeadlessRealtimeEngine:
    _windows_ml = None
    _winml_binding = None

    def __init__(
        self,
        metrics_callback: Optional[Callable[[int, int], None]] = None,
        error_callback: Optional[Callable[[str], None]] = None,
        *,
        windows_ml=None,
        winml_progress=None,
    ):
        self._windows_ml = windows_ml
        self._winml_injected = windows_ml is not None
        self._winml_progress = winml_progress
        self._winml_lock = threading.RLock()
        self.metrics_callback = metrics_callback
        self.error_callback = error_callback
        self.config = None
        self._before_stream = None
        self._pv_warmed = None
        self._route_limits = _RouteLimits()
        self._previous_dry = False
        self.settings: Optional[RealtimeSettings] = None
        self.stream = None
        self._stream_starting = False
        self.monitor_output = None
        self._monitor_identity = None
        self._monitor_same_output = False
        self._monitor_attempted = False
        self._monitor_lock = threading.RLock()
        self.monitor_error = None
        self.rvc = None
        self.input_enhancer = None
        self.function = "vc"
        self.delay_time = None
        self._io_delay_time = None
        self._latest_latency_details = (-1, -1)
        self._delay_measured_at = None
        self._sola_offset = None
        self._running = False
        self._stream_started = False
        self._stop_requested = False
        self._cancel_event = threading.Event()
        self._closing_stream = 0  # active teardown scopes, including concurrent Stop calls
        self._callback_error_reported = False
        self._latest_metrics = (0, 0, 0, -1)
        self._metrics_dirty = False
        self._last_stream_status_at = 0.0
        self._stream_status_counts = {}
        self._stream_status_lock = threading.Lock()
        # A callback publishes one complete failure without retaining a traceback
        # or waiting for the UI. It stops delivering audio before another block.
        self._runtime_errors = deque()
        self._input_enhancer_startup_error = None
        self._dpdfnet_status = "disabled"
        self._adaptive_f0_status = "disabled"
        self._adaptive_f0_error = None
        self._adaptive_f0_requested = False
        self._sha256_cache = {}
        self.hostapis = []
        self.input_devices = []
        self.output_devices = []
        self.input_devices_indices = []
        self.output_devices_indices = []
        self.input_device_index = None
        self.output_device_index = None
        self._prepared_signature = None
        self._prepared_file_signature = None
        self._callback_timings = _CallbackTimingStats()
        self._microphone_input_total_samples = 0
        self._rvc_input_total_samples = 0
        self._final_output_total_samples = 0
        self.lock = threading.RLock()
        self.stream_lock = threading.RLock()
        self.processing_lock = threading.RLock()
        self._settings_update_serial = 0
        self._processing_lock_misses = 0
        self._processing_lock_silence_samples = 0

    @property
    def is_running(self) -> bool:
        return self._running and self.stream is not None

    @property
    def dpdfnet_status(self) -> str:
        return self._dpdfnet_status

    @property
    def adaptive_f0_status(self) -> str:
        return self._adaptive_f0_status

    def is_prepared_for(self, settings: RealtimeSettings) -> bool:
        if (self.rvc is None or self._running or self.stream is not None
                or self.monitor_output is not None or self._closing_stream):
            return False
        files = _model_file_signatures(settings)
        return (
            files[0] is not None
            and (not settings.index_rate or files[1] is not None)
            and getattr(self, "_prepared_file_signature", None) == files
            and self._prepared_signature == _settings_signature(settings)
        )

    def begin_operation(self) -> bool:
        # A restart can beat the next UI timer tick. Do not reuse or relabel a
        # failed session before the control thread has retired it.
        with self.lock, self.stream_lock:
            if self._runtime_errors or self._closing_stream or self._stream_starting:
                return False
            self._stop_requested = False
            self._cancel_event.clear()
            self._callback_error_reported = False
        return True

    def _cancelled(self) -> bool:
        return self._stop_requested or self._cancel_event.is_set()

    def prepare(self, settings: RealtimeSettings, warmup: bool = True) -> bool:
        self.sample_rate_fallback = None
        diagnostic_event("prepare_entered")
        if self._cancelled():
            diagnostic_event("prepare_cancelled")
            return False
        if compute_backend.active_backend() == compute_backend.WINDOWS_ML and not self._winml_injected:
            # Device lookup belongs to the model worker. The window and its
            # recovery controls must still open when the saved GPU is absent.
            from rvc_ui_layout_prototype.winml_selection import selected_windows_ml
            selected = selected_windows_ml()
            if selected is None:
                raise compute_backend.ComputeUnavailableError(compute_backend.UNAVAILABLE)
            if self._winml_binding is not None:
                from infer.modules.onnx.winml_session import device_info
                if (self._windows_ml != selected or
                        self._winml_binding.synth.session.device["LUID"] != device_info(selected.device_id)["LUID"]):
                    raise compute_backend.ComputeUnavailableError(compute_backend.UNAVAILABLE)
            self._windows_ml = selected
        if self._windows_ml is not None:
            self._check_winml_start(settings)
        if self._cancelled():
            return False
        if self.is_prepared_for(settings):
            diagnostic_event("prepare_cached")
            with self.lock:
                self._callback_error_reported = False
            if self.settings != settings:
                # Some controls live on the RVC or enhancer as well as in settings.
                # Apply them before the first callback, just like a live edit.
                self.update_settings(settings, prepared=True)
            return not self._cancelled()
        diagnostic_event("runtime_import_begin")
        _load_runtime_modules()
        diagnostic_event("runtime_import_complete")
        with self.lock:
            self._callback_error_reported = False
            self._prepared_signature = None
            self.settings = copy.copy(settings)
            self.config = Config()
            self.function = self._function_for_settings(settings)
        diagnostic_event("device_resolution_begin", host=settings.audio_host,
                         input=settings.audio_input, output=settings.audio_output)
        self.update_devices(settings.audio_host)
        if self._cancelled():
            return False
        self.set_devices(
            settings.audio_input,
            settings.audio_output,
            settings.audio_input_index,
            settings.audio_output_index,
        )
        diagnostic_event("device_resolution_complete", input=self.input_device_index,
                         output=self.output_device_index)
        if settings.f0method == "harvest":
            _harvest_pool.ensure_started(settings.n_cpu)
        if self._cancelled():
            return False
        return self._start_vc(settings, start_stream=False, warmup=warmup)

    def start(self, settings: RealtimeSettings) -> bool:
        if self.is_running:
            return True
        if not self.prepare(settings, warmup=True):
            return False
        if self._before_stream is not None and not self._before_stream(settings):
            return False
        if self._cancelled():
            return False
        return self.start_stream()

    @contextmanager
    def _audio_teardown(self):
        # PortAudio and the denoiser may release the GIL. Publish ownership
        # before cancellation, but never hold stream_lock across native I/O.
        # Stop can overlap another Stop, a failed start, or a full release.
        with self.stream_lock:
            self._closing_stream += 1
        try:
            yield
        finally:
            with self.stream_lock:
                self._closing_stream -= 1

    def stop(self) -> bool:
        with self._audio_teardown():
            with self.lock:
                self._settings_update_serial += 1
            self._stop_requested = True
            self._cancel_event.set()
            self._running = False
            self._update_delay_time()
            self._close_owned_streams()
            with self.processing_lock:
                self._close_input_enhancer()
                if self._adaptive_f0_status == "running":
                    self._adaptive_f0_status = "stopped"
            return True

    def release(self) -> bool:
        with self._audio_teardown():
            if not self.stop():
                _logger.error(
                    "Realtime resources remain owned because the audio worker did not stop."
                )
                return False
            self._release_model_resources()
        return True

    def _release_model_resources(self) -> None:
        if self._windows_ml is not None:
            with self._winml_lock:
                self._drop_winml_binding()
        with self.processing_lock, self.lock:
            self._prepared_signature = None
            self.settings = None
            self.rvc = None
            self._sha256_cache.clear()
            device = getattr(self.config, "device", None)
            self.config = None
            for name in (
                "input_wav",
                "input_wav_res",
                "sola_buffer",
                "sola_den_kernel",
                "output_buffer",
                "fade_in_window",
                "fade_out_window",
                "resampler",
                "resampler2",
                "input_enhancer",
                "output_denoiser",
            ):
                if hasattr(self, name):
                    setattr(self, name, None)
        gc.collect()
        _empty_model_cache(device)
        _harvest_pool.shutdown()

    @staticmethod
    def _function_for_settings(settings) -> str:
        # 出力 / モニタ are routing/listening modes, not a dry-signal bypass.
        # Only the explicit passthrough toggle selects the legacy "im" path,
        # which keeps the same block/SOLA timing as conversion.
        return "im" if getattr(settings, "passthrough", False) else "vc"

    def _take_stream(self):
        with self.stream_lock:
            # The starter owns the native handle until PortAudio returns.
            # A concurrent stop has signalled cancellation and must not close it.
            if self._stream_starting:
                return None
            stream = self.stream
            self.stream = None
            return stream

    @staticmethod
    def _close_stream_object(stream) -> None:
        if stream is None:
            return
        try:
            stream.abort()
        except Exception:
            pass
        try:
            stream.close()
        except Exception:
            pass

    def _close_stream_now(self) -> None:
        with self._audio_teardown():
            self._close_owned_streams()

    def _close_owned_streams(self) -> None:
        self._stream_started = False
        with self._monitor_lock:
            monitor = self.monitor_output
            if monitor is not None:
                monitor.close()
                self.monitor_output = None
            self._monitor_identity = None
            self._monitor_same_output = False
            self._monitor_attempted = False
            self.monitor_error = None
        stream = self._take_stream()
        self._close_stream_object(stream)
        # Restarts and shutdown bypass the UI's explicit Stop action. Collect
        # each stream once, after its callbacks finish, without recording audio.
        if stream is not None or monitor is not None:
            try:
                if stream is not None:
                    _logger.info("Main callback final: %r", {
                        **self._callback_timings.snapshot(),
                        "processing_lock_misses": self._processing_lock_misses,
                        "processing_lock_silence_samples": self._processing_lock_silence_samples,
                    })
                    for status, count in self.take_stream_status_counts().items():
                        _logger.info("Audio callback status: %s (count=%s)", status, count)
                if monitor is not None:
                    self._log_monitor_events(monitor)
                    _logger.info("Monitor final: %r", monitor.stats())
            except Exception:
                _logger.exception("Could not collect final audio timing statistics")

    def restrict_routes(self, state):
        # Publish before validating paths, loading an Index or waiting on a
        # restart timer. Never activate an output or dry voice from raw state.
        limits = _RouteLimits.from_state(state)
        self._route_limits = limits
        with self.lock:
            current = self.settings
            if not self.is_running or not isinstance(current, RealtimeSettings):
                return
            safe = copy.copy(current)
            safe.input_muted |= limits.input_muted
            safe.output_muted |= limits.output_muted
            safe.output_enabled &= limits.output_enabled
            safe.monitor_enabled &= limits.monitor_enabled
            if limits.monitor_muted:
                safe.monitor_volume = 0.0
            safe.passthrough &= limits.passthrough
            if safe == current:
                return
            self.settings = safe
            self.function = self._function_for_settings(safe)
        # Flush buffered dry samples too. Only sync_monitor() after a
        # validated edit may resume a disabled listening endpoint.
        monitor = self.monitor_output
        if monitor is not None and (not safe.monitor_enabled or limits.monitor_muted
                                    or (current.passthrough and not safe.passthrough)):
            monitor.set_enabled(False)

    def update_settings(self, settings: RealtimeSettings, *, prepared=False) -> None:
        if not self.is_running and not (prepared and self.rvc is not None):
            return
        with self.lock:
            self._settings_update_serial += 1
            serial = self._settings_update_serial
            current, target = self.settings, self.rvc
            if self._windows_ml is not None and (
                _settings_need_restart(current, settings)
                or settings.f0method != "rmvpe"
            ):
                raise BackendError("Stop and prepare ONNX GPU again before changing the graph")
        index_changed = target is not None and (current is None or settings.index_rate != current.index_rate)
        index_toggled = index_changed and bool(settings.index_rate) != bool(current and current.index_rate)
        # Capture before loading, outside the processing lock. A replacement during
        # the load must invalidate reuse on the next start.
        index_stamp = model_file_signature(settings.index_path) if index_toggled and settings.index_rate else None
        two_phase_index = callable(getattr(type(target), 'prepare_index_rate', None))
        # Keep old resources alive until after releasing the processing lock,
        # including potentially expensive deallocation when disabling Index.
        retired_index = (getattr(target, 'index', None), getattr(target, 'big_npy', None))
        prepared_index = target.prepare_index_rate(settings.index_rate) if index_changed and two_phase_index else None
        runtime_changed = _adaptive_f0_identity(current) != _adaptive_f0_identity(settings)
        prepared_runtime = None
        if runtime_changed:
            prepared_runtime = self._build_adaptive_f0_runtime(settings)
        with self.processing_lock, self.lock:
            if (serial != self._settings_update_serial or self.rvc is not target
                    or self.settings is not current
                    or not (self.is_running or (prepared and target is not None))):
                return
            old = self.settings
            # Publish readiness only once all live objects have accepted the edit.
            # If a setter fails midway, a later start must rebuild this state.
            self._prepared_signature = None
            self.settings = copy.copy(settings)
            self.function = self._function_for_settings(settings)
            if self.rvc is not None:
                if old is None or settings.pitch != old.pitch:
                    self.rvc.change_key(settings.pitch)
                if old is None or settings.formant != old.formant:
                    self.rvc.change_formant(settings.formant)
                if old is None or settings.index_rate != old.index_rate:
                    if two_phase_index:
                        self.rvc.apply_index_rate(settings.index_rate, prepared_index)
                    else:
                        self.rvc.change_index_rate(settings.index_rate)
                    if index_toggled and self._prepared_file_signature is not None:
                        self._prepared_file_signature = (self._prepared_file_signature[0], index_stamp)
                if runtime_changed:
                    self.rvc.change_adaptive_f0_runtime(
                        prepared_runtime,
                        settings.adaptive_f0_residual_pitch,
                    )
                else:
                    runtime = getattr(self.rvc, "adaptive_f0_runtime", None)
                    if runtime is not None and (
                        old is None
                        or settings.adaptive_f0_center_strength
                        != old.adaptive_f0_center_strength
                        or settings.adaptive_f0_range_strength
                        != old.adaptive_f0_range_strength
                    ):
                        runtime.set_strengths(
                            settings.adaptive_f0_center_strength,
                            settings.adaptive_f0_range_strength,
                        )
                    if old is None or settings.adaptive_f0_residual_pitch != old.adaptive_f0_residual_pitch:
                        self.rvc.change_adaptive_residual_pitch(settings.adaptive_f0_residual_pitch)
            if self.input_enhancer is not None and (
                old is None
                or settings.input_noise_mix != old.input_noise_mix
                or settings.input_noise_fade_ms != old.input_noise_fade_ms
            ):
                self.input_enhancer.set_mix(
                    settings.input_noise_mix,
                    fade_ms=settings.input_noise_fade_ms,
                )
            if old is None or settings.dpdfnet_enabled != old.dpdfnet_enabled:
                self._update_delay_time()
                self._emit_metrics(0)
            if settings.f0method == "harvest":
                _harvest_pool.ensure_started(settings.n_cpu)
            self._prepared_signature = _settings_signature(settings)
        # A synchronous log write can stall on rollover. The callback must
        # never lose a whole block while the control thread writes to disk.
        if old is None or bool(getattr(old, "passthrough", False)) != settings.passthrough:
            _logger.info("Passthrough %s", "enabled" if settings.passthrough else "disabled")
            diagnostic_event("passthrough_changed", enabled=settings.passthrough)
        self.sync_monitor()

    def sync_monitor(self):
        """Only the listening endpoint changes; the duplex inference stream stays owned."""
        with self._monitor_lock:
            settings = self.settings
            if settings is None or not self.is_running or not self._stream_started or self._cancelled():
                return
            identity = (settings.audio_monitor, settings.audio_monitor_index, settings.audio_monitor_host)
            if identity != self._monitor_identity:
                if self.monitor_output is not None:
                    self.monitor_output.close()
                    self.monitor_output = None
                self._monitor_identity = identity
                self._monitor_same_output = False
                self._monitor_attempted = False
            if not settings.monitor_enabled:
                if self.monitor_output is not None:
                    self.monitor_output.set_enabled(False)
                self.monitor_error = None
                self._monitor_attempted = False
                return
            if self.monitor_output is not None:
                self.monitor_output.volume = settings.monitor_volume
                self.monitor_output.set_low_latency(settings.monitor_low_latency)
                self.monitor_output.set_delay(settings.monitor_delay_ms)
                self.monitor_output.set_enabled(True)
                return
            if self._monitor_attempted:
                return
            self._monitor_attempted = True
            try:
                if any(token in settings.audio_input.casefold() for token in
                       ("loopback", "stereo mix", "what u hear", "ステレオ ミキサー", "스테레오 믹스")):
                    raise BackendError("ループバック入力ではモニタを使用できません。")
                if not settings.audio_monitor:
                    raise BackendError("モニタデバイスを選択してください。")
                devices = sd.query_devices()
                hosts = sd.query_hostapis() if settings.audio_monitor_host else []
                choices = []
                for i, device in enumerate(devices):
                    if device["max_output_channels"] <= 0:
                        continue
                    host_index = device.get("hostapi", -1)
                    choices.append({"index": i, "name": str(device["name"]),
                                    "hostapi_name": hosts[host_index]["name"]
                                    if 0 <= host_index < len(hosts) else ""})
                match = match_device(choices, settings.audio_monitor, settings.audio_monitor_index,
                                     settings.audio_monitor_host)
                if match is None:
                    raise BackendError("モニタデバイスが見つかりません。再選択してください。")
                requested = match["index"]
                self._monitor_same_output = requested == self.output_device_index
                if not self._monitor_same_output and self.output_device_index is not None:
                    if devices[requested]["name"] == devices[self.output_device_index]["name"]:
                        raise BackendError("同名の出力デバイスは識別できません。同じデバイスまたは別名のデバイスを選択してください。")
                if not self._monitor_same_output:
                    from rvc_ui_layout_prototype.monitor_output import MonitorOutput
                    self.monitor_output = MonitorOutput(sd, requested, self.samplerate, self.block_frame,
                                                        low_latency=settings.monitor_low_latency,
                                                        delay_ms=settings.monitor_delay_ms,
                                                        auto_device_rate=settings.auto_device_sample_rate)
                    self.monitor_output.volume = settings.monitor_volume
                    self.monitor_output.set_enabled(True)
                self.monitor_error = None
            except Exception as exc:
                self._monitor_same_output = False
                self.monitor_error = "モニタ出力を開始できません: " + describe_error(exc)

    def _log_monitor_events(self, monitor):
        """Monitor gaps/discards with the main block's latest processing time (non-audio thread)."""
        try:
            events = monitor.take_events()
        except Exception:
            return
        for kind, at_s, ms in events:
            if kind == "underrun":
                _logger.warning("Monitor underrun: %.1f ms of silence at %.2f s (last block %s)",
                                ms, at_s, getattr(self, "_last_block_timing", None))
            elif kind == "lock_miss":
                _logger.warning("Monitor lock miss: %.1f ms of silence at %.2f s (stream reset)",
                                ms, at_s)
            else:
                _logger.info("Monitor %s: dropped %.1f ms at %.2f s", kind, ms, at_s)

    def check_output_health(self):
        with self._monitor_lock:
            monitor = self.monitor_output
            if monitor is not None:
                self._log_monitor_events(monitor)
                try:
                    if monitor.error or monitor.stream is None or not monitor.stream.active:
                        raise BackendError(monitor.error or "モニタデバイスが切断されました。")
                except Exception as exc:
                    monitor.close()
                    self.monitor_output = None
                    self.monitor_error = describe_error(exc)
            if self.is_running and self._stream_started:
                stream = self.stream
                try:
                    if (stream is not None and not stream.active
                            and stream is self.stream and self.is_running and not self._cancelled()):
                        self._queue_runtime_error("オーディオデバイスが切断されました。")
                except Exception as exc:
                    if stream is self.stream and self.is_running and not self._cancelled():
                        self._queue_runtime_error(describe_error(exc))

    def _is_asio_stream(self, settings: RealtimeSettings) -> bool:
        hostapi = getattr(self, "selected_hostapi", "") or settings.audio_host
        return _is_asio_hostapi(hostapi)

    def _select_stream_samplerate(self, settings: RealtimeSettings) -> int:
        if self.rvc is None:
            return int(settings.sample_rate or 48000)
        if self._is_asio_stream(settings):
            samplerate = self.get_device_samplerate()
            _debug(
                "ASIO samplerate: forcing device default rate %s Hz (model=%s, requested_mode=%s)",
                samplerate,
                self.rvc.tgt_sr,
                settings.sample_rate_mode,
            )
            return samplerate
        rate = self.rvc.tgt_sr if settings.sample_rate_mode == "model" else self.get_device_samplerate()
        # RVC needs an integer number of samples per 10 ms. Keep the chosen
        # model/device settings intact and bridge fractional rates in shared mode.
        host = getattr(self, "selected_hostapi", "") or settings.audio_host
        if (rate % 100 and 8000 <= rate <= 384000 and "WASAPI" in host
                and settings.auto_device_sample_rate and not settings.wasapi_exclusive):
            # Prefer a native endpoint to avoid two conversions where possible.
            for index in (self.input_device_index, self.output_device_index):
                if index is not None:
                    native = int(round(sd.query_devices(device=index)["default_samplerate"]))
                    if 8000 <= native <= 384000 and native % 100 == 0:
                        return native
            return 44100 if rate % 11025 == 0 else 48000
        return rate

    def _cached_sha256(self, path: Path, sha256_file) -> str:
        resolved = Path(path).resolve()
        stat = resolved.stat()
        key = str(resolved)
        cached = self._sha256_cache.get(key)
        fingerprint = (int(stat.st_size), int(stat.st_mtime_ns))
        if cached is not None and cached[:2] == fingerprint:
            return cached[2]
        digest = sha256_file(resolved)
        self._sha256_cache[key] = (*fingerprint, digest)
        return digest

    def _build_adaptive_f0_runtime(self, settings: RealtimeSettings):
        self._adaptive_f0_requested = bool(settings.adaptive_f0_enabled)
        self._adaptive_f0_error = None
        if not settings.adaptive_f0_enabled:
            self._adaptive_f0_status = "disabled"
            return None
        if settings.f0method != "rmvpe":
            self._adaptive_f0_status = "unsupported_extractor"
            settings.adaptive_f0_enabled = False
            _logger.warning(
                "Personal Pitch Range Adapter supports RMVPE only; bypassed for %s",
                settings.f0method,
            )
            return None
        try:
            from infer.prosody import (
                AdaptiveF0Runtime,
                F0Mapper,
                RmvpeSignature,
                load_f0_profile,
                validate_profile_pair,
            )
            from infer.prosody.profile import sha256_file

            user_path = Path(settings.adaptive_f0_user_profile)
            target_path = Path(settings.adaptive_f0_target_profile)
            if not settings.adaptive_f0_user_profile:
                raise ValueError("user pitch profile is not selected")
            if not settings.adaptive_f0_target_profile:
                raise ValueError("target pitch profile is not selected")
            rmvpe_path = PROJECT_ROOT / "assets" / "rmvpe" / "rmvpe.pt"
            if not rmvpe_path.is_file():
                raise FileNotFoundError(f"RMVPE checkpoint not found: {rmvpe_path}")
            model_path = Path(settings.model_path).resolve()
            runtime_signature = RmvpeSignature(
                name="rmvpe",
                implementation="newrvcv2.infer.lib.rmvpe.RMVPE",
                checkpoint_sha256=self._cached_sha256(rmvpe_path, sha256_file),
                threshold=0.03,
                sample_rate=16000,
                hop_length=160,
                f0_min=50.0,
                f0_max=1100.0,
                precision="float16" if self.config.is_half else "float32",
            )
            user_profile = load_f0_profile(user_path, expected_type="user")
            target_profile = load_f0_profile(target_path, expected_type="target")
            validate_profile_pair(
                user_profile,
                target_profile,
                runtime_signature,
                target_model_id=model_path.stem,
                target_model_sha256=self._cached_sha256(model_path, sha256_file),
            )
            mapper = F0Mapper(
                user_profile,
                target_profile,
                max_center_shift_semitones=settings.adaptive_f0_max_center_shift,
                max_range_warp_semitones=settings.adaptive_f0_max_range_warp,
            )
            runtime = AdaptiveF0Runtime(
                mapper,
                center_strength=settings.adaptive_f0_center_strength,
                range_strength=settings.adaptive_f0_range_strength,
                ramp_ms=settings.adaptive_f0_ramp_ms,
                frame_rate=100.0,
            )
            self._adaptive_f0_status = "initialized"
            _logger.info(
                "Personal Pitch Range Adapter initialized: user=%s target=%s model=%s",
                user_path,
                target_path,
                model_path,
            )
            return runtime
        except Exception as exc:
            self._adaptive_f0_error = f"{type(exc).__name__}: {exc}"
            self._adaptive_f0_status = "initialization_failed"
            settings.adaptive_f0_enabled = False
            _logger.exception(
                "Personal Pitch Range Adapter initialization failed; legacy F0 path retained"
            )
            return None

    def _initialize_input_enhancer(self, settings: RealtimeSettings):
        self._input_enhancer_startup_error = None
        if not settings.dpdfnet_enabled:
            self._dpdfnet_status = "disabled"
            _logger.info("DPDFNet requested: disabled")
            _logger.info("DPDFNet bypassed")
            return None
        _logger.info("DPDFNet requested: enabled")
        model_path = (
            PROJECT_ROOT / "assets" / "dpdfnet" / "dpdfnet2_48khz_hr.onnx"
        )
        if not model_path.is_file():
            failure = f"DPDFNet model not found: {model_path}"
            return self._bypass_failed_input_enhancer(
                settings, "model_missing", failure
            )
        _logger.info("DPDFNet model loading: %s", model_path)
        enhancer = create_dpdfnet_input_enhancer(
            sample_rate=self.samplerate,
            max_callback_frames=self.block_frame,
            model_path=model_path,
            expected_sha256=DPDFNET_MODEL_SHA256,
            wet_mix=settings.input_noise_mix,
            mix_fade_ms=settings.input_noise_fade_ms,
            cuda_device=compute_backend.dpdfnet_cuda_device(self.config),
            enabled=True,
        )
        if enhancer is not None and enhancer.is_ready:
            self._dpdfnet_status = "initialized"
            _logger.info("DPDFNet initialized on %s", getattr(enhancer, "backend", "cpu"))
            return enhancer
        failure = enhancer.last_error if enhancer is not None else "enhancer factory returned None"
        if enhancer is not None:
            enhancer.close()
        return self._bypass_failed_input_enhancer(
            settings, "initialization_failed", failure
        )

    def _bypass_failed_input_enhancer(
        self, settings: RealtimeSettings, status: str, failure: str
    ):
        self._input_enhancer_startup_error = str(failure)
        self._dpdfnet_status = str(status)
        settings.dpdfnet_enabled = False
        with self.lock:
            if self.settings is not None:
                self.settings.dpdfnet_enabled = False
        _logger.error("DPDFNet initialization failed: %s", failure)
        _logger.warning("DPDFNet bypassed")
        return None

    def _close_input_enhancer(self) -> None:
        enhancer = self.input_enhancer
        if enhancer is None:
            self._dpdfnet_status = (
                "stopped"
                if self.settings is not None and self.settings.dpdfnet_enabled
                else "disabled"
            )
            return
        self.input_enhancer = None
        enhancer.close()
        self._input_enhancer_startup_error = None
        self._dpdfnet_status = "stopped"
        _logger.info("DPDFNet stopped")

    @staticmethod
    def _run_resampler(resampler, namespace: str, audio):
        if resampler is None:
            return audio
        if run_cuda_graph is None:
            return resampler(audio)
        return run_cuda_graph(
            resampler,
            namespace,
            lambda input_audio: resampler(input_audio),
            audio,
        )

    def _check_winml_start(self, settings):
        from infer.modules.onnx.realtime_binding import validate_settings
        if self._running or self.stream is not None or self._closing_stream:
            raise BackendError("Stop realtime audio before preparing ONNX GPU")
        validate_settings(settings)

    def _winml_graph_backend(self):
        return self._windows_ml

    def _drop_winml_binding(self):
        # The callback only ever tries processing_lock without blocking. Retire
        # the sessions after any last callback or warmup has finished.
        with self.processing_lock:
            self._prepared_signature = self._prepared_file_signature = None
            binding, self._winml_binding = self._winml_binding, None
            self.rvc = None
            self._close_input_enhancer()
        if binding is not None:
            binding.close()

    def _start_vc(self, settings: RealtimeSettings, start_stream: bool = True, warmup: bool = False) -> bool:
        if self._windows_ml is None:
            return self._prepare_vc(settings, start_stream, warmup)
        from concurrent.futures import CancelledError
        from infer.modules.onnx.realtime_binding import prepare_binding
        with self._winml_lock:
            self._check_winml_start(settings)
            if self._cancelled():
                return False
            # The app resolves model-dependent device rates after loading RVC.
            # All supported rates have integral 10 ms units. Confirm the resulting
            # device shape against the prepared 16 kHz graph before any audio.
            timing = RealtimeTiming.from_seconds(
                16000, settings.block_time, settings.extra_time,
                effective_fade_time(settings), settings.lookahead_time,
            )
            stamps = _model_file_signatures(settings)
            self._drop_winml_binding()
            ready = False
            try:
                self._winml_binding = prepare_binding(
                    self._winml_graph_backend(), PROJECT_ROOT / "assets", settings, self.config, timing,
                    cancel=self._cancelled, progress=self._winml_progress,
                )
                if self._cancelled():
                    return False
                if not self._prepare_vc(settings, False, warmup or start_stream):
                    return False
                if self._cancelled():
                    return False
                if _model_file_signatures(settings) != stamps:
                    raise BackendError("Model or Index changed during ONNX GPU preparation")
                ready = True
            except CancelledError:
                return False
            finally:
                if not ready:
                    self._drop_winml_binding()
            return self.start_stream() if start_stream else True

    def _prepare_vc(self, settings, start_stream, warmup):
        diagnostic_event("model_load_begin", model=settings.model_path, f0=settings.f0method)
        # Capture before loading: a replacement during loading must invalidate
        # the next cache lookup, not be silently recorded as already loaded.
        prepared_files = _model_file_signatures(settings)
        inp_q = _harvest_pool.input
        opt_q = _harvest_pool.output
        last_rvc = self.rvc if self.rvc is not None else None
        adaptive_runtime = self._build_adaptive_f0_runtime(settings)
        new_rvc = rvc_for_realtime.RVC(
            settings.pitch,
            settings.formant,
            settings.model_path,
            settings.index_path,
            settings.index_rate,
            settings.n_cpu,
            inp_q,
            opt_q,
            self.config,
            last_rvc,
            adaptive_f0_runtime=adaptive_runtime,
            adaptive_residual_pitch=settings.adaptive_f0_residual_pitch,
            **({"winml_binding": self._winml_binding} if self._winml_binding is not None else {}),
        )
        new_rvc.harvest_timeout_hook = _harvest_pool.restart_async
        if self._cancelled():
            del new_rvc
            return False
        self.rvc = new_rvc
        diagnostic_event("model_load_complete")
        del new_rvc
        if last_rvc is not None and last_rvc is not self.rvc:
            del last_rvc
            gc.collect()
            _empty_model_cache(self.config.device)
        self.samplerate = self._select_stream_samplerate(settings)
        check_stream_samplerate(self.samplerate)
        self.channels = self.get_device_channels()
        timing = RealtimeTiming.from_seconds(
            self.samplerate, settings.block_time, settings.extra_time,
            effective_fade_time(settings), settings.lookahead_time,
        )
        if self._winml_binding is not None:
            from infer.modules.onnx.realtime_binding import synthesis_shape
            if synthesis_shape(timing, settings.formant) != self._winml_binding.shape:
                raise BackendError("ONNX GPU graph and device timing differ")
        self.zc = timing.quantum
        self.block_frame = timing.block
        self.block_frame_16k = 160 * self.block_frame // self.zc
        self.sola_buffer_frame = timing.overlap
        self.lookahead_frame = timing.lookahead
        self.context_tail_frame = timing.tail
        self.sola_search_frame = timing.search
        self.extra_frame = timing.past

        total_frame = timing.total
        self.input_wav = torch.zeros(total_frame, device=self.config.device, dtype=torch.float32)
        self.input_wav_res = torch.zeros(
            160 * self.input_wav.shape[0] // self.zc,
            device=self.config.device,
            dtype=torch.float32,
        )
        self.rms_buffer = np.zeros(4 * self.zc, dtype="float32")
        self.sola_buffer = torch.zeros(
            self.sola_buffer_frame, device=self.config.device, dtype=torch.float32
        )
        self.sola_den_kernel = torch.ones(
            1,
            1,
            self.sola_buffer_frame,
            device=self.config.device,
            dtype=torch.float32,
        )
        self.output_buffer = self.input_wav.clone()
        self.skip_head = timing.skip_head
        self.return_length = timing.return_length
        self.fade_in_window = (
            torch.sin(
                0.5
                * np.pi
                * torch.linspace(
                    0.0,
                    1.0,
                    steps=self.sola_buffer_frame,
                    device=self.config.device,
                    dtype=torch.float32,
                )
            )
            ** 2
        )
        self.fade_out_window = 1 - self.fade_in_window
        self.resampler = tat.Resample(
            orig_freq=self.samplerate,
            new_freq=16000,
            dtype=torch.float32,
        ).to(self.config.device)
        if self.rvc.tgt_sr != self.samplerate:
            self.resampler2 = tat.Resample(
                orig_freq=self.rvc.tgt_sr,
                new_freq=self.samplerate,
                dtype=torch.float32,
            ).to(self.config.device)
        else:
            self.resampler2 = None
        self._close_input_enhancer()
        diagnostic_event("input_enhancer_init_begin")
        self.input_enhancer = self._initialize_input_enhancer(settings)
        diagnostic_event("input_enhancer_init_complete", status=self.dpdfnet_status)
        if self._cancelled():
            self._close_input_enhancer()
            return False
        self.output_denoiser = None
        self.noise_reduce_backend = "disabled"
        if settings.output_noise_reduce:
            output_backend = settings.noise_reduce_backend
            if output_backend.lower() in {"dpdfnet", "dpdf"}:
                output_backend = "torchgate"
            self.output_denoiser, self.noise_reduce_backend = create_realtime_denoiser(
                sr=self.samplerate,
                n_fft=4 * self.zc,
                device=self.config.device,
                backend=output_backend,
                prop_decrease=0.9,
            )
        _debug(
            "Input enhancer: %s; output noise reducer: %s",
            "dpdfnet" if self.input_enhancer is not None else "disabled",
            self.noise_reduce_backend,
        )
        if warmup:
            diagnostic_event("warmup_begin")
            self._warmup_vc(settings)
            diagnostic_event("warmup_complete")
        if self._cancelled():
            self._close_input_enhancer()
            return False
        self._prepared_signature = _settings_signature(settings)
        self._prepared_file_signature = prepared_files
        diagnostic_event("prepare_complete")
        if start_stream:
            return self.start_stream()
        return True

    def _warmup_phase_vocoder(self, settings: RealtimeSettings) -> None:
        """Prepare CUDA FFT and complex kernels before starting PortAudio."""
        if (not getattr(settings, "use_pv", False) or self._cancelled()
                or self.rvc is None or not self.sola_buffer.is_cuda):
            return
        signature = (self.sola_buffer.device, self.sola_buffer_frame)
        if self._pv_warmed == signature:
            return
        with torch.no_grad():
            silence = torch.zeros_like(self.sola_buffer)
            # FFT plans use the actual overlap. The cosine matrix in the full
            # phase calculation is quadratic, so prime its kernels on a short slice.
            if self.sola_buffer_frame > 256:
                torch.fft.rfft(silence)
            probe = silence[:256]
            phase_vocoder(probe, probe, self.fade_out_window[:256], self.fade_in_window[:256])
            torch.cuda.current_stream(silence.device).synchronize()
        self._pv_warmed = signature

    def _warmup_vc(self, settings: RealtimeSettings) -> None:
        if self.rvc is None:
            return
        _debug("Warmup start: %s", settings.model_path)
        started_at = time.perf_counter()
        with torch.no_grad():
            # A live noise-gate toggle changes the input by two 10 ms
            # frames. Prime both CUDA graph keys outside the audio callback.
            is_cuda = str(self.config.device).split(":")[0] == "cuda"
            for extra in ((2, 4) if is_cuda else (2,)):
                resample_input = torch.zeros(
                    self.block_frame + extra * self.zc,
                    device=self.config.device,
                    dtype=torch.float32,
                )
                _ = self._run_resampler(
                    self.resampler,
                    "realtime-input-%s-%s"
                    % (self.samplerate, resample_input.shape[-1]),
                    resample_input,
                )
            warmup_input = torch.zeros_like(self.input_wav_res)
            warmup_output = self.rvc.infer(
                warmup_input,
                self.block_frame_16k,
                self.skip_head,
                self.return_length,
                settings.f0method,
            )
            if self.resampler2 is not None:
                _ = self._run_resampler(
                    self.resampler2,
                    "realtime-output-%s-%s-%s"
                    % (
                        self.rvc.tgt_sr,
                        self.samplerate,
                        warmup_output.shape[-1],
                    ),
                    warmup_output,
                )
        self._warmup_phase_vocoder(settings)
        if is_cuda:
            torch.cuda.synchronize(self.config.device)
        self.rvc.cache_pitch.zero_()
        self.rvc.cache_pitchf.zero_()
        del resample_input, warmup_input, warmup_output
        _debug(
            "Warmup complete in %.2fs; CUDA Graph=%s",
            time.perf_counter() - started_at,
            bool(getattr(self.config, "cuda_graph", False)),
        )

    def start_stream(self) -> bool:
        """Retry only PortAudio's invalid-sample-rate error, at most once.

        Rebuild all rate-dependent buffers/resamplers before opening the new
        stream. Permission, unavailable-device and channel errors never trigger
        an automatic configuration change. This also covers prepared->start.
        """
        self.sample_rate_fallback = None
        try:
            return self._start_stream_once()
        except Exception as error:
            settings = self.settings
            if (settings is None or not getattr(settings, 'auto_device_sample_rate', True)
                    or self._is_asio_stream(settings) or self._cancelled()
                    or not self._is_invalid_sample_rate(error)):
                raise
            requested = self.samplerate
            device_rate = self.get_device_samplerate()
            if (not isinstance(device_rate, int) or not 8000 <= device_rate <= 384000
                    or device_rate == requested):
                raise  # Already at the device rate: never retry in a loop.
            # Nothing can continue using tensors sized for the rejected rate.
            self._close_stream_now()
            self._close_input_enhancer()
            self._prepared_signature = None
            fallback = copy.copy(settings)
            fallback.sample_rate_mode = "device"
            fallback.sample_rate = device_rate
            _logger.warning("Unsupported sample rate %s; retrying device rate %s", requested, device_rate)
            if self._cancelled() or not self.prepare(fallback, warmup=True):
                return False
            if self._cancelled():
                return False
            succeeded = self._start_stream_once()
            if succeeded:
                self.sample_rate_fallback = (requested, self.samplerate)
            return succeeded

    @staticmethod
    def _is_invalid_sample_rate(error):
        # PortAudio paInvalidSampleRate = -9997. Do not parse translated prose
        # or treat all host/device errors as an unsupported sample rate.
        error_type = getattr(sd, 'PortAudioError', None)
        seen = set()
        while error is not None and id(error) not in seen:
            seen.add(id(error))
            if (isinstance(error_type, type) and isinstance(error, error_type)
                    and len(error.args) > 1 and error.args[1] == -9997):
                return True
            error = error.__cause__ or error.__context__
        return False

    def _start_stream_once(self, *, asio_retry=False) -> bool:
        diagnostic_event("stream_setup_begin")
        settings = self.settings
        if settings is None:
            raise BackendError("バックエンド設定が初期化されていません。")
        if settings.dpdfnet_enabled:
            if self.input_enhancer is None:
                self.input_enhancer = self._initialize_input_enhancer(settings)
            elif self.input_enhancer.failed or not self.input_enhancer.reset():
                self._close_input_enhancer()
                self.input_enhancer = self._initialize_input_enhancer(settings)
        elif self.input_enhancer is not None:
            self._close_input_enhancer()
        is_asio = self._is_asio_stream(settings)
        if is_asio:
            # Resolve the selected device without resetting every host API.
            # A full reset is reserved for explicit recovery or failed ASIO open.
            if self._cancelled():
                return False
            self.update_devices(settings.audio_host, reset=asio_retry)
            if self._cancelled():
                return False
            self.set_devices(
                settings.audio_input,
                settings.audio_output,
                settings.audio_input_index,
                settings.audio_output_index,
            )
            # A driver reset, or a cached start after a control panel edit,
            # can change both the native rate and the channel count.
            if (self.get_device_samplerate() != self.samplerate
                    or self.get_device_channels() != self.channels):
                self._prepared_signature = None
                if not self.prepare(settings, warmup=True):
                    return False
                if self._before_stream is not None and not self._before_stream(settings):
                    return False
        diagnostic_event("stream_validation_begin")
        extra_settings = self._validate_stream_settings()
        diagnostic_event("stream_validation_complete")
        # A file conversion may have changed the PM tool's frequency range.
        # On a cached model the full warmup is skipped. Prime before capture.
        if (getattr(settings, "f0method", None) == "pm"
                and getattr(getattr(self, "rvc", None), "if_f0", 0) == 1):
            from infer.lib.pitch_track import pitch_track
            pitch_track(np.zeros(5600, dtype=np.float32), 16000, 0.01, 65, 1100)
        # The user can enable the vocoder after the model was preloaded.
        self._warmup_phase_vocoder(settings)
        if self._cancelled():
            return False
        self._reset_audio_history()
        self._last_stream_status_at = 0.0
        self._stream_status_counts = {}
        stream_kwargs = dict(
            callback=self.audio_callback,
            blocksize=self.block_frame,
            samplerate=self.samplerate,
            channels=self.channels,
            dtype="float32",
            extra_settings=extra_settings,
        )
        if (
            not is_asio
            and self.input_device_index is not None
            and self.output_device_index is not None
        ):
            stream_kwargs["device"] = (self.input_device_index, self.output_device_index)
        _debug(
            "Stream start: host=%s asio=%s device=%s samplerate=%s blocksize=%s channels=%s latency=%s legacy_asio=%s",
            getattr(self, "selected_hostapi", settings.audio_host),
            is_asio,
            stream_kwargs.get("device", sd.default.device),
            self.samplerate,
            self.block_frame,
            self.channels,
            stream_kwargs.get("latency"),
            is_asio,
        )
        try:
            diagnostic_event("stream_create_begin", samplerate=self.samplerate,
                             blocksize=self.block_frame, channels=self.channels)
            stream = sd.Stream(**stream_kwargs)
        except Exception as exc:
            if self._cancelled():
                return False
            if not is_asio or asio_retry:
                _logger.error("Audio stream open failed: %s", exc)
                raise BackendError(audio_error_text(exc)) from exc
            # A failed ASIO load can leave PortAudio's driver state stale.
            # Reset it once and retry the same legacy duplex open.
            _logger.warning("ASIO stream open failed; resetting PortAudio and retrying once")
            diagnostic_event("stream_create_asio_retry")
            return self._start_stream_once(asio_retry=True)
        diagnostic_event("stream_create_complete")
        if self._cancelled():
            self._close_stream_object(stream)
            return False
        with self.stream_lock:
            self.stream = stream
            self._stream_starting = True
            self._running = not self._cancelled()
        started = False
        try:
            if self._cancelled():
                return False
            self._reset_sample_accounting()
            self._update_delay_time()
            self._callback_timings.reset(
                1000.0 * self.block_frame / float(self.samplerate)
            )
            self._processing_lock_misses = 0
            self._processing_lock_silence_samples = 0
            diagnostic_event("stream_start_begin")
            stream.start()
            diagnostic_event("stream_start_complete")
            started = True
        finally:
            with self.stream_lock:
                self._stream_starting = False
                keep_open = started and self._running and not self._cancelled()
                self._stream_started = keep_open
            if not keep_open:
                self._running = False
                self._close_stream_now()
        if not keep_open:
            return False
        if self.input_enhancer is not None:
            self._dpdfnet_status = "running"
        elif self._dpdfnet_status not in {"model_missing", "initialization_failed"}:
            self._dpdfnet_status = "disabled"
        adaptive_runtime = getattr(self.rvc, "adaptive_f0_runtime", None)
        if adaptive_runtime is not None and self.settings.adaptive_f0_enabled:
            self._adaptive_f0_status = "running"
        elif self._adaptive_f0_status not in {
            "initialization_failed", "unsupported_extractor", "runtime_failed"
        }:
            self._adaptive_f0_status = "disabled"
        self._emit_metrics(0)
        diagnostic_event("monitor_sync_begin")
        self.sync_monitor()
        diagnostic_event("monitor_sync_complete", error=self.monitor_error)
        return True

    def _validate_stream_settings(self):
        if self.input_device_index is None or self.output_device_index is None:
            raise BackendError("入出力デバイスが選択されていません。")
        if self._is_asio_stream(self.settings):
            if self.input_device_index != self.output_device_index:
                raise BackendError("ASIOでは同じドライバーを入力と出力に選択してください。")

            # Some exclusive ASIO drivers cannot be probed as separate input and
            # output streams. Let the single duplex sd.Stream open validate both
            # directions, matching the legacy realtime RVC startup path.
            return
        settings = self.settings
        wasapi = "WASAPI" in (getattr(self, "selected_hostapi", "") or settings.audio_host)
        exclusive = wasapi and settings.wasapi_exclusive
        auto = wasapi and not exclusive and settings.auto_device_sample_rate
        try:
            if exclusive:
                # Shared-mode mixer support says nothing about exclusive-mode
                # hardware support. Probe exactly the format we will open.
                extra = sd.WasapiSettings(exclusive=True)
                args = dict(channels=self.channels, dtype="float32", samplerate=self.samplerate,
                            extra_settings=extra)
                sd.check_input_settings(device=self.input_device_index, **args)
                sd.check_output_settings(device=self.output_device_index, **args)
                return extra
            input_extra = check_endpoint(sd, "input", self.input_device_index, self.channels,
                                         self.samplerate, allow_conversion=auto)
            output_extra = check_endpoint(sd, "output", self.output_device_index, self.channels,
                                          self.samplerate, allow_conversion=auto)
            if input_extra is not None or output_extra is not None:
                return input_extra, output_extra
            return None
        except Exception as exc:
            raise BackendError(
                f"選択したデバイスを {self.samplerate} Hz / {self.channels} ch で開けません: {audio_error_text(exc)}"
            ) from exc

    def _update_delay_time(self, times=None, status=None) -> None:
        """Estimate main-output latency from this block's audio-clock timestamps."""
        self.delay_time = None
        self._io_delay_time = None
        self._delay_measured_at = None
        self._metrics_dirty = True
        if times is None or status or self.settings is None:
            return
        if not getattr(self.settings, "output_enabled", True):
            return
        try:
            adc = float(times.inputBufferAdcTime)
            dac = float(times.outputBufferDacTime)
            current = float(times.currentTime)
            rate = float(self.samplerate)
            offset = self._sola_offset
            if (not all(math.isfinite(value) for value in (adc, dac, current, rate))
                    or not 0 < adc <= current <= dac or rate <= 0
                    or offset is None or not 0 <= offset <= self.sola_search_frame):
                return
            # The synthesis crop starts before the current input block. SOLA
            # advances that origin; extra inference context is cropped away.
            alignment = (self.context_tail_frame + self.sola_search_frame - offset) / rate
            enhancer_delay = (
                self.input_enhancer.latency_seconds if self.input_enhancer is not None else 0.0
            )
            delay = dac - adc + alignment + enhancer_delay
            if not math.isfinite(delay) or alignment < 0 or enhancer_delay < 0:
                return
        except (AttributeError, TypeError, ValueError, OverflowError):
            # Timing metadata must never interrupt audio processing.
            return
        self.delay_time = delay
        self._io_delay_time = dac - adc
        self._delay_measured_at = time.perf_counter()

    def _record_stream_status(self, status) -> None:
        if not status:
            return
        text = str(status).strip()
        if not text:
            return
        if not self._stream_status_lock.acquire(blocking=False):
            return
        try:
            self._stream_status_counts[text] = self._stream_status_counts.get(text, 0) + 1
        finally:
            self._stream_status_lock.release()

    def take_stream_status_counts(self) -> dict:
        with self._stream_status_lock:
            if not self._stream_status_counts:
                return {}
            result = dict(self._stream_status_counts)
            self._stream_status_counts.clear()
            return result

    def _queue_runtime_error(self, message: str, *, cause=None) -> None:
        # Only the control thread may classify a device failure, update the
        # environment or close the model. Copy just the exception's description.
        if not self._runtime_errors:
            self._runtime_errors.append((str(message), str(cause) if cause is not None else None,
                                         isinstance(cause, compute_backend.ComputeUnavailableError)))
        self._running = False
        self._stop_requested = True
        self._cancel_event.set()

    def _take_runtime_failure(self):
        try:
            return self._runtime_errors.popleft()
        except IndexError:
            return None

    def take_runtime_error(self) -> Optional[str]:
        failure = self._take_runtime_failure()
        return failure[0] if failure else None

    def _process_rvc_block(self, indata, settings: RealtimeSettings):
        if indata.shape[0] != self.block_frame:
            raise RuntimeError(
                f"RVC block length {indata.shape[0]} != expected {self.block_frame}"
            )
        # Read once: a live passthrough toggle applies from the next whole block.
        function = self.function
        if getattr(self, "_previous_dry", False) and function == "vc":
            # Do not crossfade the previous dry voice into the first converted block.
            self.sola_buffer.zero_()
        self._previous_dry = function == "im"
        if settings.threhold > -60:
            indata = np.append(self.rms_buffer, indata)
            rms = frame_rms_np(indata, frame_length=4 * self.zc, hop_length=self.zc)[2:]
            self.rms_buffer[:] = indata[-4 * self.zc :]
            indata = indata[2 * self.zc - self.zc // 2 :]
            db_threhold = 20.0 * np.log10(np.maximum(rms, 1e-10)) < settings.threhold
            # The gate protects the model from noise. Passthrough keeps the gate's
            # history current but never mutes the dry voice in 10 ms steps.
            for i in range(min(db_threhold.shape[0], indata.shape[0] // self.zc)):
                if db_threhold[i] and function == "vc":
                    indata[i * self.zc : (i + 1) * self.zc] = 0
            indata = indata[self.zc // 2 :]

        self.input_wav[: -self.block_frame] = self.input_wav[self.block_frame :].clone()
        self.input_wav[-indata.shape[0] :] = torch.from_numpy(indata).to(self.config.device)
        self.input_wav_res[: -self.block_frame_16k] = self.input_wav_res[
            self.block_frame_16k :
        ].clone()

        resample_input = self.input_wav[-indata.shape[0] - 2 * self.zc :]
        resampled_input = self._run_resampler(
            self.resampler,
            "realtime-input-%s-%s" % (self.samplerate, resample_input.shape[-1]),
            resample_input,
        )
        self.input_wav_res[-160 * (indata.shape[0] // self.zc + 1) :] = (
            resampled_input[160:]
        )

        if function == "vc":
            # Applied per block, so a change takes effect without rebuilding the model.
            self.rvc.protect = getattr(settings, "protect", 0.5)
            infer_wav = self.rvc.infer(
                self.input_wav_res,
                self.block_frame_16k,
                self.skip_head,
                self.return_length,
                settings.f0method,
            )
            if self.resampler2 is not None:
                infer_wav = self._run_resampler(
                    self.resampler2,
                    "realtime-output-%s-%s-%s"
                    % (self.rvc.tgt_sr, self.samplerate, infer_wav.shape[-1]),
                    infer_wav,
                )
        else:
            infer_wav = self.input_wav[self.extra_frame :].clone()

        if self.output_denoiser is not None and function == "vc":
            self.output_buffer[: -self.block_frame] = self.output_buffer[
                self.block_frame :
            ].clone()
            self.output_buffer[-self.block_frame :] = infer_wav[-self.block_frame :]
            infer_wav = self.output_denoiser(infer_wav, self.output_buffer)

        if settings.rms_mix_rate < 1 and function == "vc":
            input_wav = self.input_wav[self.extra_frame :]
            rms1 = frame_rms_torch(
                input_wav[: infer_wav.shape[0]],
                frame_length=4 * self.zc,
                hop_length=self.zc,
            )
            rms1 = F.interpolate(
                rms1.unsqueeze(0),
                size=infer_wav.shape[0] + 1,
                mode="linear",
                align_corners=True,
            )[0, 0, :-1]
            rms2 = frame_rms_torch(infer_wav[:], frame_length=4 * self.zc, hop_length=self.zc)
            rms2 = F.interpolate(
                rms2.unsqueeze(0),
                size=infer_wav.shape[0] + 1,
                mode="linear",
                align_corners=True,
            )[0, 0, :-1]
            rms2 = torch.max(rms2, torch.zeros_like(rms2) + 1e-3)
            infer_wav *= torch.pow(
                rms1 / rms2,
                torch.tensor(
                    1 - settings.rms_mix_rate,
                    device=infer_wav.device,
                    dtype=infer_wav.dtype,
                ),
            )

        conv_input = infer_wav[None, None, : self.sola_buffer_frame + self.sola_search_frame]
        cor_nom = F.conv1d(conv_input, self.sola_buffer[None, None, :])
        cor_den = torch.sqrt(F.conv1d(conv_input**2, self.sola_den_kernel) + 1e-8)
        sola_offset = torch.argmax(cor_nom[0, 0] / cor_den[0, 0]).item()
        self._sola_offset = sola_offset
        infer_wav = infer_wav[sola_offset:]
        if not settings.use_pv:
            infer_wav[: self.sola_buffer_frame] *= self.fade_in_window
            infer_wav[: self.sola_buffer_frame] += self.sola_buffer * self.fade_out_window
        else:
            infer_wav[: self.sola_buffer_frame] = phase_vocoder(
                self.sola_buffer,
                infer_wav[: self.sola_buffer_frame],
                self.fade_out_window,
                self.fade_in_window,
            )
        self.sola_buffer[:] = infer_wav[
            self.block_frame : self.block_frame + self.sola_buffer_frame
        ]
        return np.ascontiguousarray(
            infer_wav[: self.block_frame]
            .repeat(self.channels, 1)
            .t()
            .cpu()
            .numpy(),
            dtype=np.float32,
        )

    def _reset_audio_history(self) -> None:
        """A new stream starts from silence, never from the previous session's audio.

        A cached prepare keeps the loaded models; the buffers that carry audio and
        pitch from block to block (input history, SOLA crossfade, output history,
        pitch cache) are per session and are cleared before each stream opens.
        """
        with self.processing_lock:
            for name in ("input_wav", "input_wav_res", "sola_buffer", "output_buffer"):
                buffer = getattr(self, name, None)
                if buffer is not None:
                    buffer.zero_()
            rms_buffer = getattr(self, "rms_buffer", None)
            if rms_buffer is not None:
                rms_buffer.fill(0)
            for name in ("cache_pitch", "cache_pitchf"):
                cache = getattr(self.rvc, name, None)
                if cache is not None:
                    cache.zero_()
            self._sola_offset = None
            self._previous_dry = False

    def _reset_sample_accounting(self) -> None:
        self._microphone_input_total_samples = 0
        self._rvc_input_total_samples = 0
        self._final_output_total_samples = 0

    def _process_pre_rvc_audio(self, mono_block):
        started_at = time.perf_counter()
        enhancer = self.input_enhancer
        if enhancer is None:
            return mono_block, 0
        enhanced = enhancer.process_exact(mono_block)
        if enhanced.shape[0] != mono_block.shape[0]:
            raise RuntimeError(
                f"DPDFNet output length {enhanced.shape[0]} != input length "
                f"{mono_block.shape[0]}"
            )
        elapsed_ms = int(round((time.perf_counter() - started_at) * 1000.0))
        return enhanced, elapsed_ms

    def audio_callback(self, indata, outdata, frames, times, status) -> None:
        del frames
        callback_started_at = time.perf_counter()
        self._record_stream_status(status)
        if not self._running or self.settings is None:
            self._update_delay_time()
            outdata.fill(0)
            self._record_callback_duration(callback_started_at)
            return

        self._microphone_input_total_samples += int(indata.shape[0])

        if not self.processing_lock.acquire(blocking=False):
            self._processing_lock_misses += 1
            self._processing_lock_silence_samples += int(indata.shape[0])
            self._update_delay_time()
            outdata.fill(0)
            self._record_callback_duration(callback_started_at)
            return
        try:
            settings = self.settings
            if settings is None:
                self._update_delay_time()
                outdata.fill(0)
                return
            mono = fast_to_mono(indata)
            input_gain_db = getattr(settings, "input_gain_db", 0.0)
            if self._route_limits.input_muted or getattr(settings, "input_muted", False):
                mono = np.zeros_like(mono)
            elif input_gain_db:
                # New array: fast_to_mono may return a view of PortAudio's buffer.
                mono = mono * np.float32(_gain_factor(input_gain_db))
            enhanced, dpdfnet_ms = self._process_pre_rvc_audio(mono)
            self._rvc_input_total_samples += int(enhanced.shape[0])
            rvc_started_at = time.perf_counter()
            self._sola_offset = None
            dry = self.function == "im"
            outdata[:] = self._process_rvc_block(enhanced, settings)
            # Check the final float32 block before either output can copy it.
            if not np.isfinite(outdata).all():
                outdata.fill(0)
                self._update_delay_time()
                self._queue_runtime_error("音声データが空か、壊れています。")
                return
            rvc_ms = int(round((time.perf_counter() - rvc_started_at) * 1000.0))
            self._last_block_timing = {"rvc_ms": rvc_ms, "dpdfnet_ms": dpdfnet_ms}
            # An edit can arrive while inference releases the GIL. Take a
            # fresh snapshot at delivery, before either output consumes audio.
            limits = self._route_limits
            if (dry and not limits.passthrough) or not self._running:
                outdata.fill(0)
            monitor = self.monitor_output
            monitor_enabled = (getattr(settings, "monitor_enabled", False)
                               and limits.monitor_enabled and not limits.monitor_muted)
            if monitor is not None and monitor_enabled:
                try:
                    monitor.feed(outdata, started_at=callback_started_at, times=times)
                except Exception as exc:
                    monitor.error = describe_error(exc)
            # Output gain applies after the monitor tap: the monitor keeps its own volume.
            output_gain_db = getattr(settings, "output_gain_db", 0.0)
            if limits.output_muted or getattr(settings, "output_muted", False):
                outdata.fill(0)
            elif output_gain_db:
                outdata *= np.float32(_gain_factor(output_gain_db))
                np.clip(outdata, -1.0, 1.0, out=outdata)
            self._final_output_total_samples += int(outdata.shape[0])
            self._update_delay_time(times, status)
            self._emit_metrics(rvc_ms, dpdfnet_ms)
            # The monitor copy and gain calculation can release the GIL too.
            # Check once more at the main output and only tighten permission.
            latest = self._route_limits
            main_allowed = (getattr(settings, "output_enabled", True)
                            and limits.output_enabled and latest.output_enabled)
            shared_monitor = (self._monitor_same_output and monitor_enabled
                              and latest.monitor_enabled and not latest.monitor_muted)
            if (not self._running or latest.output_muted or (dry and not latest.passthrough)
                    or not (main_allowed or shared_monitor)):
                outdata.fill(0)
        except _VoiceIndexError as exc:
            self._update_delay_time()
            outdata.fill(0)
            self._queue_runtime_error(describe_error(exc))
        except Exception as exc:
            self._update_delay_time()
            outdata.fill(0)
            self._queue_runtime_error(traceback.format_exc(), cause=exc)
        finally:
            self.processing_lock.release()
            self._record_callback_duration(callback_started_at)

    def _record_callback_duration(self, started_at: float) -> None:
        self._callback_timings.record(
            (time.perf_counter() - started_at) * 1000.0
        )

    def _emit_metrics(self, rvc_ms: int, dpdfnet_ms: int = 0) -> None:
        enhancer = self.input_enhancer
        dpdfnet_delay_ms = int(
            round(enhancer.latency_seconds * 1000.0)
        ) if enhancer is not None else 0
        self._latest_metrics = (
            int(rvc_ms),
            int(dpdfnet_ms),
            dpdfnet_delay_ms,
            int(round(self.delay_time * 1000)) if self.delay_time is not None else -1,
        )
        self._latest_latency_details = (
            int(round(self._io_delay_time * 1000)) if self._io_delay_time is not None else -1,
            self._latest_metrics[-1],
        )
        self._metrics_dirty = True

    def take_latest_metrics(self):
        measured_at = self._delay_measured_at
        max_age = max(1.0, 2.0 * getattr(self.settings, "block_time", 0.0))
        if (not self._running or measured_at is None
                or time.perf_counter() - measured_at > max_age
                or not getattr(self.settings, "output_enabled", True)):
            if self._latest_metrics[-1] != -1:
                self._latest_metrics = (*self._latest_metrics[:3], -1)
                self._latest_latency_details = (-1, -1)
                self._metrics_dirty = True
        if not self._metrics_dirty:
            return None
        self._metrics_dirty = False
        return self._latest_metrics

    def take_input_enhancer_failure(self):
        enhancer = getattr(self, "input_enhancer", None)
        if enhancer is None:
            return None
        return enhancer.take_failure()

    def take_adaptive_f0_failure(self):
        rvc = self.rvc
        failure = getattr(rvc, "adaptive_f0_last_error", None) if rvc is not None else None
        if not failure:
            return None
        rvc.adaptive_f0_last_error = None
        self._adaptive_f0_error = failure
        self._adaptive_f0_status = "runtime_failed"
        if self.settings is not None:
            self.settings.adaptive_f0_enabled = False
        return failure

    def performance_snapshot(self) -> dict:
        enhancer = self.input_enhancer
        adaptive_runtime = getattr(self.rvc, "adaptive_f0_runtime", None)
        adaptive_stats = vars(adaptive_runtime.performance()) if adaptive_runtime is not None else None
        graph_stats = {}
        if get_cuda_graph_stats is not None:
            owners = {
                "input_resampler": getattr(self, "resampler", None),
                "output_resampler": getattr(self, "resampler2", None),
                "hubert": getattr(self.rvc, "model", None),
                "synthesizer": getattr(self.rvc, "net_g", None),
            }
            rmvpe = getattr(self.rvc, "model_rmvpe", None)
            if rmvpe is not None:
                owners["rmvpe_network"] = getattr(rmvpe, "model", None)
                owners["rmvpe_mel"] = getattr(rmvpe, "mel_extractor", None)
            fcpe = getattr(self.rvc, "model_fcpe", None)
            if fcpe is not None:
                owners["fcpe"] = getattr(fcpe, "infer_model", None)
            graph_stats = {
                name: get_cuda_graph_stats(owner)
                for name, owner in owners.items()
                if owner is not None
            }
        return {
            "enabled": enhancer is not None,
            "requested": bool(
                self.settings is not None and self.settings.dpdfnet_enabled
            ),
            "status": self._dpdfnet_status,
            "stream_sample_rate": getattr(self, "samplerate", 0),
            "block_frames": getattr(self, "block_frame", 0),
            "fixed_enhancer_latency_samples": (
                enhancer.latency_samples if enhancer is not None else 0
            ),
            "enhancer": enhancer.performance_snapshot() if enhancer is not None else None,
            "sample_accounting": self.sample_accounting_snapshot(),
            "callback": self._callback_timings.snapshot(),
            "processing_lock_misses": self._processing_lock_misses,
            "processing_lock_silence_samples": self._processing_lock_silence_samples,
            "cuda_graph": {
                "enabled": bool(
                    self.config is not None
                    and getattr(self.config, "cuda_graph", False)
                ),
                "operators": graph_stats,
            },
            "startup_error": self._input_enhancer_startup_error,
            "adaptive_f0": {
                "enabled": adaptive_runtime is not None,
                "requested": self._adaptive_f0_requested,
                "effective": bool(adaptive_runtime is not None and adaptive_runtime.is_effective),
                "status": self._adaptive_f0_status,
                "error": self._adaptive_f0_error,
                "performance": adaptive_stats,
            },
        }

    def sample_accounting_snapshot(self) -> dict:
        enhancer = self.input_enhancer
        snapshot_method = getattr(enhancer, "performance_snapshot", None)
        enhancer_stats = snapshot_method() if callable(snapshot_method) else {}
        input_wav = getattr(self, "input_wav", None)
        rvc_history_samples = int(input_wav.shape[0]) if input_wav is not None else 0
        return {
            "microphone_input_total_samples": self._microphone_input_total_samples,
            "dpdfnet_input_total_samples": enhancer_stats.get("input_total_samples", 0),
            "dpdfnet_output_total_samples": enhancer_stats.get("output_total_samples", 0),
            "dpdfnet_input_fifo_samples": enhancer_stats.get("input_fifo_samples", 0),
            "dpdfnet_output_fifo_samples": enhancer_stats.get("output_fifo_samples", 0),
            "dry_delay_fifo_samples": enhancer_stats.get("dry_delay_fifo_samples", 0),
            "dpdfnet_source_pending_samples": enhancer_stats.get("source_pending_samples", 0),
            "rvc_input_total_samples": self._rvc_input_total_samples,
            "rvc_input_fifo_samples": 0,
            "rvc_history_samples": rvc_history_samples,
            "final_output_total_samples": self._final_output_total_samples,
            "dpdfnet_latency_samples": getattr(enhancer, "latency_samples", 0),
            "rvc_block_samples": getattr(self, "block_frame", 0),
            "sampling_length_samples": getattr(self, "block_frame", 0),
            "whole_block_queue_samples": 0,
        }

    def update_devices(self, hostapi_name: str = "", *, reset: bool = False) -> None:
        # Enumeration during model preparation must not reset shared drivers.
        # Explicit refresh and failed ASIO open retain the recovery path.
        if reset:
            if self.stream is not None or self.monitor_output is not None or self._closing_stream:
                raise BackendError("オーディオ接続がまだ終了していないため、初期化を中止しました。")
            # Failed reinitialization leaves sounddevice's reference count at
            # zero. Terminating again would fail before recovery could run.
            if vars(sd).get("_initialized", 1) != 0:
                sd._terminate()
            sd._initialize()
        devices = list(sd.query_devices())
        hostapis = list(sd.query_hostapis())
        self.devices_by_index = {}
        for device_idx, device in enumerate(devices):
            item = dict(device)
            item["index"] = device_idx
            host_index = int(item.get("hostapi", -1))
            item["hostapi_name"] = (
                hostapis[host_index]["name"] if 0 <= host_index < len(hostapis) else ""
            )
            self.devices_by_index[device_idx] = item
        devices = list(self.devices_by_index.values())
        self.hostapis = [hostapi["name"] for hostapi in hostapis]
        requested_hostapi = _normalize_hostapi(hostapi_name)
        matched_hostapi = ""
        for name in self.hostapis:
            if _normalize_hostapi(name) == requested_hostapi:
                matched_hostapi = name
                break
        if not matched_hostapi and requested_hostapi:
            raise BackendError(f"オーディオホストが見つかりません: {hostapi_name}")
        if not matched_hostapi:
            matched_hostapi = self.hostapis[0] if self.hostapis else ""
        hostapi_name = matched_hostapi
        self.selected_hostapi = hostapi_name
        self.input_devices = [
            d["name"]
            for d in devices
            if d["max_input_channels"] > 0 and d.get("hostapi_name") == hostapi_name
        ]
        self.output_devices = [
            d["name"]
            for d in devices
            if d["max_output_channels"] > 0 and d.get("hostapi_name") == hostapi_name
        ]
        self.input_devices_indices = [
            d.get("index", d["name"])
            for d in devices
            if d["max_input_channels"] > 0 and d.get("hostapi_name") == hostapi_name
        ]
        self.output_devices_indices = [
            d.get("index", d["name"])
            for d in devices
            if d["max_output_channels"] > 0 and d.get("hostapi_name") == hostapi_name
        ]

    def _resolve_device_index(self, name, requested_index, direction: str):
        channel_key = "max_input_channels" if direction == "input" else "max_output_channels"
        choices = [device for device in self.devices_by_index.values()
                   if int(device.get(channel_key, 0)) > 0]
        match = match_device(choices, name, requested_index, self.selected_hostapi)
        return match["index"] if match is not None else None

    def set_devices(
        self,
        input_device: str,
        output_device: str,
        input_device_index=None,
        output_device_index=None,
    ) -> None:
        input_index = self._resolve_device_index(input_device, input_device_index, "input")
        output_index = self._resolve_device_index(output_device, output_device_index, "output")
        if input_index is None:
            raise BackendError(f"入力デバイスが見つかりません: {input_device}\nオーディオの更新ボタンを押して、デバイスを選び直してください。")
        if output_index is None:
            raise BackendError(f"出力デバイスが見つかりません: {output_device}\nオーディオの更新ボタンを押して、デバイスを選び直してください。")
        input_name = self.devices_by_index[input_index]["name"]
        output_name = self.devices_by_index[output_index]["name"]
        if _is_asio_hostapi(self.selected_hostapi) and input_index != output_index:
            raise BackendError("ASIOでは同じドライバーを入力と出力に選択してください。")
        sd.default.device[0] = input_index
        sd.default.device[1] = output_index
        self.input_device_index = input_index
        self.output_device_index = output_index
        _debug("Input device: %s:%s", str(sd.default.device[0]), input_name)
        _debug("Output device: %s:%s", str(sd.default.device[1]), output_name)

    def get_device_channels(self) -> int:
        max_input_channels = int(sd.query_devices(device=self.input_device_index)["max_input_channels"])
        max_output_channels = int(sd.query_devices(device=self.output_device_index)["max_output_channels"])
        channels = min(max_input_channels, max_output_channels, 2)
        if channels < 1:
            raise BackendError("選択した入出力デバイスに利用可能なチャンネルがありません。")
        return channels

    def get_device_samplerate(self) -> int:
        input_rate = int(round(sd.query_devices(device=self.input_device_index)["default_samplerate"]))
        output_rate = int(round(sd.query_devices(device=self.output_device_index)["default_samplerate"]))
        if self._is_asio_stream(self.settings) and input_rate != output_rate:
            raise BackendError(
                f"ASIO入出力のサンプリングレートが一致しません: {input_rate} / {output_rate} Hz"
            )
        return input_rate


class RealtimeBackendController(QObject):
    _model_finished = Signal(int, bool, bool, str)
    processing_status_changed = Signal(str, str, bool)
    monitor_status_changed = Signal(str)
    started = Signal()
    stopped = Signal()
    error = Signal(str)
    metrics = Signal(int, int, int, int)
    latency_details = Signal(int, int)
    preload_started = Signal()
    preloaded = Signal()
    preload_error = Signal(str)
    dpdfnet_status_changed = Signal(str)
    dpdfnet_fallback = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._winml_stage = (None, "")
        self.engine = HeadlessRealtimeEngine(
            metrics_callback=None,
            error_callback=self.error.emit,
            winml_progress=self._on_winml_progress,
        )
        self.engine._before_stream = self._apply_pending_start_controls
        self._thread: Optional[threading.Thread] = None
        self._preload_thread: Optional[threading.Thread] = None
        self._worker_lock = threading.Lock()
        self._state_lock = threading.RLock()
        self._model_generation = 0
        self._model_worker_active = False
        self._active_model_request = None
        self._active_model_generation = None
        self._active_model_settings = None
        self._active_model_convert = False
        self._pending_model_request = None
        self._wanted_start = False
        self._shutting_down = False
        self._model_finished.connect(self._finish_model_request)
        self._starting = False
        self._preloading = False
        self._preload_signature = None
        self._pending_start_settings: Optional[RealtimeSettings] = None
        self._pending_restart_settings: Optional[RealtimeSettings] = None
        self._restart_due_to_dpdfnet = False
        self._last_sample_accounting_log_at = 0.0
        self._last_monitor_error = None
        from rvc_ui_layout_prototype.processing_status import ProcessingStatusTracker
        self._processing_status = ProcessingStatusTracker()
        self._status_generation = 0
        self._observed_status_generation = 0
        self._status_target_signature = None
        self._last_processing_status = None
        self._diagnostics = get_diagnostics(BACKEND_LOG_PATH.parent)
        self._diag_request_id = None
        self._diag_preload_id = None
        self._diag_pending_start = None
        self._diag_stream = None
        self._diag_first_input = False
        self._diag_first_output = False
        self._diag_status = None
        self.error.connect(self._on_processing_error)
        self.preload_error.connect(self._on_processing_error)
        self._restart_timer = QTimer(self)
        self._restart_timer.setSingleShot(True)
        self._restart_timer.setInterval(350)
        self._restart_timer.timeout.connect(self._restart_for_pending_settings)
        self._metrics_timer = QTimer(self)
        self._metrics_timer.setInterval(200)
        self._metrics_timer.timeout.connect(self._flush_metrics)
        self._metrics_timer.start()

    @property
    def is_running(self) -> bool:
        return self.engine.is_running

    @property
    def is_starting(self) -> bool:
        return self._starting

    @property
    def is_preloading(self) -> bool:
        return self._preloading

    def _diagnostic_snapshot(self):
        engine = self.engine
        return {
            "starting": self._starting, "preloading": self._preloading,
            "running": engine.is_running, "stream_started": engine._stream_started,
            "stop_requested": engine._stop_requested,
            "pending_start": self._pending_start_settings is not None,
            "pending_start_request": self._diag_pending_start,
            "pending_restart": self._pending_restart_settings is not None,
            "preload_request": self._diag_preload_id,
            "worker_alive": bool(self._thread and self._thread.is_alive()),
            "preload_worker_alive": bool(self._preload_thread and self._preload_thread.is_alive()),
            "input_samples": engine._microphone_input_total_samples,
            "rvc_input_samples": engine._rvc_input_total_samples,
            "output_samples": engine._final_output_total_samples,
            "samplerate": getattr(engine, "samplerate", 0),
            "blocksize": getattr(engine, "block_frame", 0),
        }

    def trace_start_request(self, source):
        request_id = self._diagnostics.new_request("start_requested", source=source,
                                                   snapshot=self._diagnostic_snapshot())
        self._diagnostics.heartbeat(request_id, self._diagnostic_snapshot(), watch=True)
        return request_id

    def trace_start_event(self, event, request_id, **fields):
        self._diagnostics.event(event, request_id, **fields)

    def _observe_diagnostics(self, state, reason, phase, active):
        request_id = self._diag_request_id or self._diag_preload_id
        snapshot = self._diagnostic_snapshot()
        snapshot.update(state=state, phase=phase, stream_active=active)
        self._diagnostics.heartbeat(request_id, snapshot,
                                    watch=bool(self._starting or self._preloading or self.engine.is_running))
        stream = self.engine.stream if self.engine._stream_started else None
        if stream is not self._diag_stream:
            self._diag_stream = stream
            self._diag_first_input = False
            self._diag_first_output = False
        if stream is not None:
            if not self._diag_first_input and snapshot["input_samples"] > 0:
                self._diag_first_input = True
                self._diagnostics.event("first_input_observed", request_id,
                                        input_samples=snapshot["input_samples"])
            if not self._diag_first_output and snapshot["output_samples"] > 0:
                self._diag_first_output = True
                self._diagnostics.event("first_output_observed", request_id,
                                        output_samples=snapshot["output_samples"])
        if (request_id, state, reason) != self._diag_status:
            self._diag_status = (request_id, state, reason)
            self._diagnostics.event("processing_state", request_id, state=state, reason=reason,
                                    snapshot=snapshot)
            if state in {"stalled", "error"}:
                self._diagnostics.incident(reason, request_id, snapshot)

    def _begin_processing_status(self, settings=None):
        self._status_generation += 1
        self._status_target_signature = (
            _settings_signature(settings) if settings is not None else None
        )

    def _on_processing_error(self, message):
        self.refresh_processing_status()
        self._processing_status.fail(message)
        self.refresh_processing_status()

    def _on_winml_progress(self, stage):
        # The model worker only publishes a snapshot. Qt's existing status
        # timer consumes it on the GUI thread for the active generation.
        label = {
            "synth": "音声モデルを準備しています",
            "hubert": "HuBERTを準備しています",
            "rmvpe": "RMVPEを準備しています",
        }.get(stage.partition("/")[0], "")
        self._winml_stage = (self._active_model_generation, label)

    def refresh_processing_status(self):
        """Observe existing counters without touching inference or stream ownership."""
        if self._observed_status_generation != self._status_generation:
            self._observed_status_generation = self._status_generation
            self._processing_status.reset()
        engine = self.engine
        stream = engine.stream
        started = engine.is_running and engine._stream_started and not self._model_worker_active
        active = False
        if started:
            try:
                active = bool(stream.active)
            except Exception as exc:
                self._processing_status.fail(str(exc))
        if self._model_worker_active and not (self._starting or self._preloading):
            phase = "stopping"
        elif self._model_worker_active:
            prepared = (self._status_target_signature is not None and
                        engine._prepared_signature == self._status_target_signature)
            phase = "starting" if self._starting and prepared else "loading"
        elif engine._stop_requested:
            phase = "stopping" if self._starting or self._preloading else "idle"
        elif started:
            phase = "streaming"
        elif self._preloading:
            phase = "loading"
        elif self._starting:
            prepared = (self._status_target_signature is not None and
                        engine._prepared_signature == self._status_target_signature)
            phase = "starting" if prepared else "loading"
        else:
            phase = "idle"
        samplerate = getattr(engine, "samplerate", 0) or 0
        block_seconds = (getattr(engine, "block_frame", 0) / samplerate
                         if samplerate > 0 else 0.0)
        state, reason = self._processing_status.observe(
            now=time.monotonic(), phase=phase, stream=stream, active=active,
            output_samples=engine._final_output_total_samples,
            input_samples=engine._microphone_input_total_samples,
            block_seconds=block_seconds,
        )
        generation, label = self._winml_stage
        if state == "loading" and generation == self._model_generation and self._model_worker_active:
            reason = label
        can_stop = bool(engine.is_running or self._starting)
        status = (state, reason, can_stop)
        if status != self._last_processing_status:
            self._last_processing_status = status
            self.processing_status_changed.emit(*status)
        self._observe_diagnostics(state, reason, phase, active)

    def _submit_model_request(self, settings, *, convert, request_id=None):
        """One worker, one replaceable pending request; latest selection wins."""
        with self._state_lock:
            if self._shutting_down:
                return
            signature = _settings_signature(settings)
            convert = bool(convert)
            current = self._pending_model_request
            if current is not None and _load_signature(current[1]) == _load_signature(settings):
                self._pending_model_request = (current[0], settings, convert, request_id)
                self._wanted_start = self._starting = convert
                self._preloading = not convert
                self._status_target_signature = signature
                return
            if (self._model_worker_active and current is None
                    and self._active_model_generation == self._model_generation
                    and self._active_model_settings is not None
                    and _load_signature(self._active_model_settings) == _load_signature(settings)
                    and not self.engine._cancel_event.is_set()):
                # Promote preload to start, or merge live controls, without
                # cancelling non-interruptible GPU loading/warmup.
                self._active_model_settings = settings
                self._active_model_convert = convert
                self._wanted_start = self._starting = convert
                self._preloading = not convert
                self._status_target_signature = signature
                return
            self._model_generation += 1
            generation = self._model_generation
            self._wanted_start = convert
            self._pending_model_request = (generation, settings, convert, request_id)
            self._begin_processing_status(settings)
            self._starting = convert
            self._preloading = not convert
            self._preload_signature = signature
            if self._model_worker_active:
                # Do not clear this event until the old operation has returned.
                self.engine._cancel_event.set()
                self._diagnostics.event("model_request_replaced", request_id,
                                        generation=generation, model=settings.model_path)
                return
            self._model_worker_active = True
            worker = threading.Thread(target=self._run_model_requests, daemon=True)
            self._thread = worker
            self._preload_thread = worker if not convert else None
            worker.start()

    def _restrict_routes(self, runtime_state):
        restrict = getattr(self.engine, "restrict_routes", None)
        if restrict is not None:
            restrict(runtime_state)

    def preload(self, runtime_state: dict) -> None:
        if self.engine.is_running and not self._model_worker_active:
            return  # Running edits are delivered through update().
        self._restrict_routes(runtime_state)
        try:
            settings = RealtimeSettings.from_state(runtime_state)
        except Exception as exc:
            if runtime_state.get("model_path") or self._model_worker_active:
                self._reject_model_settings(exc, preload=True)
            return
        request_id = self._diagnostics.new_request("preload_requested", model=settings.model_path)
        self._diag_preload_id = request_id
        self.preload_started.emit()
        self._submit_model_request(settings,
            convert=self._wanted_start if self._model_worker_active else False,
            request_id=request_id)

    def start(self, runtime_state: dict, request_id=None) -> None:
        request_id = request_id or self.trace_start_request("controller")
        if self.engine.is_running and not self._model_worker_active:
            self._diagnostics.event("start_ignored", request_id, reason="already_running")
            return
        self._diag_request_id = request_id
        self._diagnostics.event("controller_start_received", request_id)
        self._restrict_routes(runtime_state)
        try:
            settings = RealtimeSettings.from_state(runtime_state)
        except Exception as exc:
            self._diagnostics.event("start_validation_failed", request_id, error=str(exc))
            self._begin_processing_status()
            self._reject_model_settings(exc)
            return
        self._submit_model_request(settings, convert=True, request_id=request_id)

    def _apply_pending_start_controls(self, prepared):
        """Drain changes merged while a start was preparing, before opening audio."""
        while True:
            with self._state_lock:
                if (self._shutting_down or self._active_model_generation != self._model_generation
                        or not self._active_model_convert or self.engine._cancel_event.is_set()):
                    return False
                latest = self._active_model_settings
            if latest == prepared:
                return True
            self.engine.update_settings(latest, prepared=True)
            prepared = latest

    def _run_model_requests(self):
        # Serial ownership includes cleanup, cancellation and the next prepare.
        with self._worker_lock:
            while True:
                with self._state_lock:
                    request = self._pending_model_request
                    self._pending_model_request = None
                    if request is None or self._shutting_down:
                        self._model_worker_active = False
                        self._active_model_request = None
                        self._starting = self._preloading = False
                        self._preload_signature = None
                        return
                    generation, settings, convert, request_id = request
                succeeded = False
                failure = ""
                try:
                    # An idle, compatible preload already owns the denoiser for
                    # this start. start_stream resets its history before opening audio.
                    requires_stop = self.engine.is_running or not self.engine.is_prepared_for(settings)
                    if requires_stop and not self.engine.stop():
                        raise BackendError("前のオーディオ接続を終了できないため、モデル切替を中止しました。")
                    with self._state_lock:
                        if generation != self._model_generation:
                            continue
                        if self.engine.begin_operation() is False:
                            continue
                        self._active_model_request = (_settings_signature(settings), convert)
                        self._active_model_generation = generation
                        self._active_model_settings = settings
                        self._active_model_convert = convert
                    self._diagnostics.event("start_worker_entered" if convert else "preload_worker_entered",
                                            request_id, model=settings.model_path)
                    action = self.engine.start if convert else lambda value: self.engine.prepare(value, warmup=True)
                    succeeded = self._diagnostics.bind(action, request_id)(settings)
                    # Drain merged controls before completing. Never hold the
                    # request lock across device calls or adaptive-F0 loading.
                    while succeeded:
                        with self._state_lock:
                            if generation != self._model_generation or self._shutting_down:
                                break
                            latest = self._active_model_settings
                            want_convert = self._active_model_convert
                        if latest != settings:
                            effective_latest = latest
                            fallback = getattr(self.engine, 'sample_rate_fallback', None)
                            if (isinstance(fallback, tuple) and len(fallback) == 2
                                    and latest.sample_rate_mode == settings.sample_rate_mode
                                    and latest.sample_rate == settings.sample_rate):
                                # A gain/monitor change queued during fallback must
                                # not replace the now-effective rate with the old request.
                                effective_latest = copy.copy(latest)
                                effective_latest.sample_rate_mode = 'device'
                                effective_latest.sample_rate = fallback[1]
                            if effective_latest != self.engine.settings:
                                self.engine.update_settings(effective_latest, prepared=True)
                            settings = latest
                        if want_convert and not convert:
                            with self._state_lock:
                                if generation != self._model_generation or self._shutting_down:
                                    break
                                if latest is not self._active_model_settings or not self._active_model_convert:
                                    continue
                            if self.engine._cancel_event.is_set():
                                break
                            succeeded = self.engine.start_stream()
                            convert = True
                        with self._state_lock:
                            if (generation != self._model_generation
                                    or (latest is self._active_model_settings
                                        and want_convert == self._active_model_convert)):
                                self._active_model_generation = None
                                break
                except Exception as exc:
                    failure = describe_error(exc)
                    compute_backend.record_device_failure(exc)
                    self._diagnostics.event("start_failed" if convert else "preload_failed", request_id,
                                            error=str(exc), traceback=traceback.format_exc())
                    _logger.exception("Model request failed")
                with self._state_lock:
                    stale = generation != self._model_generation or self._shutting_down
                    if not stale and failure:
                        convert = self._active_model_convert
                if stale or failure:
                    self.engine.stop()
                    if getattr(self.engine, "_winml_binding", None) is not None:
                        # A late cancellation may arrive just after successful
                        # preparation. Retire it before servicing a replacement.
                        with self.engine._winml_lock:
                            self.engine._drop_winml_binding()
                with self._state_lock:
                    if generation != self._model_generation or self._shutting_down:
                        self._diagnostics.event("model_request_superseded", request_id,
                                                generation=generation)
                        continue
                    self._model_worker_active = False
                    self._active_model_request = None
                    self._starting = self._preloading = False
                    self._preload_signature = None
                    self._restart_due_to_dpdfnet = False
                    # Deliver via the Qt thread, checking generation AGAIN there.
                    self._model_finished.emit(generation, convert, bool(succeeded), failure)
                    return

    def _finish_model_request(self, generation, convert, succeeded, failure):
        if generation != self._model_generation or self._shutting_down:
            return
        self.dpdfnet_status_changed.emit(self.engine.dpdfnet_status)
        if failure:
            (self.error if convert else self.preload_error).emit(failure)
        elif succeeded:
            (self.started if convert else self.preloaded).emit()
        elif convert:
            self.stopped.emit()
        self.refresh_processing_status()

    def stop(self) -> None:
        with self._state_lock:
            self._model_generation += 1
            self._pending_model_request = None
            self._wanted_start = False
            self._starting = self._preloading = False
            self.engine._cancel_event.set()
        self._diagnostics.event("stop_requested", self._diag_request_id, snapshot=self._diagnostic_snapshot())
        self._begin_processing_status()
        self._restart_timer.stop()
        self._pending_restart_settings = None
        self._pending_start_settings = None
        self._diag_pending_start = None
        if self.engine.is_running:
            _logger.info(
                "Audio sample accounting final: %r",
                self.engine.sample_accounting_snapshot(),
            )
        self.engine.stop()
        self._diagnostics.event("stop_returned", self._diag_request_id)
        self.dpdfnet_status_changed.emit(self.engine.dpdfnet_status)
        self.stopped.emit()

    def reset_for_settings_restore(self):
        """Invalidate idle prepared state without terminating global PortAudio.

        Busy/retiring workers must finish before restoration. Generation checks
        also discard any completion event already queued on the Qt thread.
        """
        with self._state_lock:
            workers = (self._thread, self._preload_thread)
            if (self.is_running or self._starting or self._preloading
                    or self._model_worker_active or self.engine._closing_stream
                    or any(worker is not None and worker.is_alive() for worker in workers)):
                raise BackendError("変換とモデル読込を停止してから復元してください。")
            self._model_generation += 1
            self._wanted_start = False
            self._pending_model_request = None
            self._active_model_request = None
            self._active_model_generation = None
            self._active_model_settings = None
            self._active_model_convert = False
            self._preload_signature = None
            self._pending_start_settings = None
            self._pending_restart_settings = None
            self._restart_due_to_dpdfnet = False
            self._diag_pending_start = None
            self._last_monitor_error = None
        self._restart_timer.stop()
        if not self.engine.release():
            raise BackendError("前のオーディオ接続を終了できないため、モデル切替を中止しました。")
        # Idle timer callbacks must not replay metrics/errors from the old model.
        self.engine._latest_metrics = (0, 0, 0, -1)
        self.engine._latest_latency_details = (-1, -1)
        self.engine._metrics_dirty = False
        self.engine.monitor_error = None
        self.engine.take_stream_status_counts()
        self.engine.take_runtime_error()
        self.engine.take_adaptive_f0_failure()
        self._begin_processing_status()

    def release_model(self, timeout: float = 30.0, poll=None) -> bool:
        """Free the realtime model (VRAM) for another engine: file conversion or the
        サンプリング長さ benchmark. Cancels a background load and waits until its worker
        has really ended first; a cancel request alone does not stop a load in progress.

        Not for a running conversion (returns False). ``poll`` is called while waiting.
        """
        if self.engine.is_running or self._starting:
            return False
        if self._preloading:
            self.stop()
        deadline = time.monotonic() + max(0.0, timeout)

        def busy():
            return (self._model_worker_active or self.engine._closing_stream
                    or any(worker is not None and worker.is_alive()
                           for worker in (self._thread, self._preload_thread)))

        while busy() and time.monotonic() < deadline:
            time.sleep(0.05)
            if poll is not None:
                poll()
        if busy():
            return False  # never free model objects a cancelled load may still be using
        try:
            self.reset_for_settings_restore()
        except BackendError:
            return False
        return True

    def reset_audio_devices(self) -> bool:
        """Manual recovery only. Return whether conversion should resume.

        The UI rebuilds device selections by identity before requesting start.
        Never terminate PortAudio concurrently with a model/audio worker.
        """
        global sd
        workers = (self._thread, self._preload_thread)
        if (self._starting or self._preloading or self.engine._closing_stream
                or any(worker is not None and worker.is_alive() for worker in workers)):
            raise BackendError("モデル準備またはオーディオ切替の完了後に更新してください。")
        if not self._worker_lock.acquire(blocking=False):
            raise BackendError("オーディオ処理中です。しばらく待ってから更新してください。")
        try:
            resume = self.engine.is_running
            self.stop()
            self.engine._prepared_signature = None
            if sd is None:
                import sounddevice as audio_module
                sd = audio_module
            self._diagnostics.event("manual_audio_reset_begin")
            self.engine.update_devices(reset=True)
            self._diagnostics.event("manual_audio_reset_complete")
            return resume
        finally:
            self._worker_lock.release()

    def _reject_model_settings(self, exc, *, preload=False):
        # An invalid newer selection must also retire an older in-flight request
        # and a delayed restart; neither may later win over the rejected choice.
        self._restart_timer.stop()
        self._pending_restart_settings = None
        if self._model_worker_active:
            self.stop()
        else:
            # Also invalidate completion signals already queued to the UI thread.
            with self._state_lock:
                self._model_generation += 1
        (self.preload_error if preload else self.error).emit(describe_error(exc))

    def update(self, runtime_state: dict) -> None:
        if self._model_worker_active or self.engine.is_running:
            self._restrict_routes(runtime_state)
        if self._model_worker_active:
            try:
                settings = RealtimeSettings.from_state(runtime_state)
            except Exception as exc:
                self._reject_model_settings(exc)
                return
            self._submit_model_request(settings, convert=self._wanted_start)
            return
        if not self.engine.is_running:
            return
        try:
            settings = RealtimeSettings.from_state(runtime_state)
        except Exception as exc:
            self._reject_model_settings(exc)
            return
        previous = self.engine.settings
        dpdfnet_changed = (
            previous is not None
            and previous.dpdfnet_enabled != settings.dpdfnet_enabled
        )
        if _settings_need_restart(self.engine.settings, settings):
            if dpdfnet_changed:
                _logger.info(
                    "DPDFNet requested: %s",
                    "enabled" if settings.dpdfnet_enabled else "disabled",
                )
                self._restart_due_to_dpdfnet = True
                self.dpdfnet_status_changed.emit("restarting")
            pending = self._pending_restart_settings
            self._pending_restart_settings = settings
            if pending is None or _settings_need_restart(pending, settings):
                self._restart_timer.start()
            return
        if self._pending_restart_settings is not None:
            # The latest request matches the running structure again (e.g. a value was
            # changed back): a restart scheduled for an older request must not bring
            # those older settings back.
            self._restart_timer.stop()
            self._pending_restart_settings = None
            if self._restart_due_to_dpdfnet:
                self._restart_due_to_dpdfnet = False
                self.dpdfnet_status_changed.emit(self.engine.dpdfnet_status)
        try:
            self.engine.update_settings(settings)
        except Exception as exc:
            _logger.exception('Live settings update failed; previous prepared resources retained')
            self.error.emit('設定を適用できませんでした: ' + describe_error(exc))

    def configure_dpdfnet(self, runtime_state: dict) -> None:
        """Apply the UI toggle without touching a live enhancer from the UI thread."""
        try:
            settings = RealtimeSettings.from_state(runtime_state)
        except Exception:
            return
        _logger.info(
            "DPDFNet requested: %s",
            "enabled" if settings.dpdfnet_enabled else "disabled",
        )
        if self.engine.is_running:
            self.update(runtime_state)
            return
        if self._starting or self._preloading:
            return
        if settings.dpdfnet_enabled:
            self.preload(runtime_state)
            return
        self.engine.stop()
        if self.engine.settings is not None:
            self.engine.settings.dpdfnet_enabled = False
        self.engine._dpdfnet_status = "disabled"
        self.dpdfnet_status_changed.emit("disabled")

    def _restart_for_pending_settings(self) -> None:
        settings = self._pending_restart_settings
        self._pending_restart_settings = None
        if (settings is None or not self.engine.is_running or self._model_worker_active
                or self._shutting_down):
            return
        self._diag_request_id = self._diagnostics.new_request("restart_requested", source="settings_change")
        self._begin_processing_status(settings)
        self._starting = True
        self._submit_model_request(settings, convert=True, request_id=self._diag_request_id)

    def _flush_metrics(self) -> None:
        self.engine.check_output_health()
        if self.engine.monitor_error != self._last_monitor_error:
            self._diagnostics.event("monitor_status", self._diag_request_id, error=self.engine.monitor_error)
            self._last_monitor_error = self.engine.monitor_error
            self.monitor_status_changed.emit(self.engine.monitor_error or "")
        metrics = self.engine.take_latest_metrics()
        if metrics is not None:
            self.metrics.emit(*metrics)
            self.latency_details.emit(*self.engine._latest_latency_details)
        for status, count in self.engine.take_stream_status_counts().items():
            _debug("Audio callback status: %s (count=%s)", status, count)
        now = time.monotonic()
        if self.engine.is_running and now - self._last_sample_accounting_log_at >= 5.0:
            self._last_sample_accounting_log_at = now
            _logger.info(
                "Audio sample accounting: %r",
                self.engine.sample_accounting_snapshot(),
            )
        enhancer = getattr(self.engine, "input_enhancer", None)
        if enhancer is not None and compute_backend.dpdfnet_cuda_requested():
            warning = enhancer.take_backend_warning()
            if warning:
                _logger.warning("DPDFNet continuing on CPU: %s", warning)
                self.dpdfnet_fallback.emit()
        failure = None if self._model_worker_active else self.engine.take_input_enhancer_failure()
        if failure:
            _logger.error("DPDFNet runtime failed: %s", failure)
            _logger.warning("DPDFNet bypassed")
            self.dpdfnet_status_changed.emit("runtime_failed")
            if self.engine.is_running and self.engine.settings is not None:
                # The fault belongs to this stream. Never resurrect its old
                # device or model over an edit waiting for the restart timer.
                settings = copy.copy(self._pending_restart_settings or self.engine.settings)
                settings.dpdfnet_enabled = False
                self._pending_restart_settings = settings
                self._restart_due_to_dpdfnet = True
                self.dpdfnet_status_changed.emit("restarting")
                self._restart_timer.start()
        adaptive_failure = self.engine.take_adaptive_f0_failure()
        if adaptive_failure:
            _logger.error("Personal Pitch Range Adapter runtime failed: %s", adaptive_failure)
            _logger.warning("Personal Pitch Range Adapter bypassed; legacy F0 path retained")
        # While starting, only the model worker owns native resources.
        # A synchronous callback from stream.start() can already have failed.
        failure = None if self._model_worker_active else self.engine._take_runtime_failure()
        if failure:
            self._handle_runtime_failure(*failure)
        self.refresh_processing_status()

    def _handle_runtime_failure(self, message, reason, device_error):
        self._restart_timer.stop()
        self._pending_restart_settings = None
        self._restart_due_to_dpdfnet = False
        if reason is not None:
            error_type = compute_backend.ComputeUnavailableError if device_error else RuntimeError
            compute_backend.record_device_failure(error_type(reason))
        try:
            _logger.error("Realtime audio pipeline snapshot before stop: %r",
                          self.engine.performance_snapshot())
        except Exception:
            _logger.exception("Could not inspect the failed realtime pipeline")
        try:
            if os.environ.get(compute_backend.ENV_BLOCKED):
                # release() stops the endpoints first, then closes ONNX sessions
                # or drops CUDA model references and the cached preparation.
                self.engine.release()
            else:
                self.engine.stop()
        except Exception:
            _logger.exception("Could not finish realtime cleanup")
        _logger.error("Realtime audio pipeline stopped: %s", message)
        self.error.emit(message)

    def performance_snapshot(self) -> dict:
        return self.engine.performance_snapshot()

    def shutdown(self, timeout: float = 2.0) -> None:
        with self._state_lock:
            self._shutting_down = True
            self._model_generation += 1
            self._pending_model_request = None
            self.engine._cancel_event.set()
        self._diagnostics.event("shutdown_requested", self._diag_request_id)
        self._restart_timer.stop()
        self._metrics_timer.stop()
        self._pending_restart_settings = None
        self._pending_start_settings = None
        self.engine.stop()
        deadline = time.monotonic() + max(0.0, timeout)
        for worker in (self._thread, self._preload_thread):
            if worker is not None and worker.is_alive():
                worker.join(max(0.0, deadline - time.monotonic()))
        if any(worker is not None and worker.is_alive() for worker in (self._thread, self._preload_thread)):
            # Never release model/GPU objects while a cancelled load still uses them.
            _logger.warning("Model worker is still winding down; skipping concurrent release")
            return
        self.engine.release()
        self._diagnostics.close()


def _settings_to_state(settings: RealtimeSettings) -> dict:
    return {
        "preset_id": settings.preset_id,
        "auto_device_sample_rate": settings.auto_device_sample_rate,
        "model_path": settings.model_path,
        "index_path": settings.index_path,
        "audio_host": settings.audio_host,
        "audio_input": settings.audio_input,
        "audio_output": settings.audio_output,
        "audio_input_index": settings.audio_input_index,
        "audio_output_index": settings.audio_output_index,
        "sample_rate": settings.sample_rate,
        "sample_rate_mode": settings.sample_rate_mode,
        "wasapi_exclusive": settings.wasapi_exclusive,
        "algorithm": settings.f0method,
        "dpdfnet_enabled": settings.dpdfnet_enabled,
        "adaptive_f0_enabled": settings.adaptive_f0_enabled,
        "adaptive_f0_user_profile": settings.adaptive_f0_user_profile,
        "adaptive_f0_target_profile": settings.adaptive_f0_target_profile,
        "adaptive_f0_center_strength": settings.adaptive_f0_center_strength,
        "adaptive_f0_range_strength": settings.adaptive_f0_range_strength,
        "adaptive_f0_residual_pitch": settings.adaptive_f0_residual_pitch,
        "adaptive_f0_max_center_shift": settings.adaptive_f0_max_center_shift,
        "adaptive_f0_max_range_warp": settings.adaptive_f0_max_range_warp,
        "adaptive_f0_ramp_ms": settings.adaptive_f0_ramp_ms,
        "input_noise_mix": settings.input_noise_mix,
        "input_noise_fade_ms": settings.input_noise_fade_ms,
        "output_noise_cancel": settings.output_noise_reduce,
        "noise_reduce_backend": settings.noise_reduce_backend,
        "vocoder": settings.use_pv,
        "output_mode": settings.output_mode,
        "output_enabled": settings.output_enabled,
        "monitor_enabled": settings.monitor_enabled,
        "monitor_volume": settings.monitor_volume,
        "audio_monitor": settings.audio_monitor,
        "audio_monitor_index": settings.audio_monitor_index,
        "audio_monitor_host": settings.audio_monitor_host,
        "parameters": {
            "ノイズゲート": settings.threhold,
            "ピッチ": settings.pitch,
            "音色": settings.formant,
            "Index使用率": settings.index_rate,
            "子音・息の保護": protect_to_strength(getattr(settings, "protect", 0.5)),
            "音量バランス": settings.rms_mix_rate,
            "サンプリング長さ": settings.block_time,
            FADE_KEY: settings.fade_time,
            LOOKAHEAD_KEY: settings.lookahead_time,
            "追加推論時間": settings.extra_time,
            "プロセス数": settings.n_cpu,
        },
    }
