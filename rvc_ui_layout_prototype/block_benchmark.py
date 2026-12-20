"""Measure per-block processing time with the realtime engine's own callback, without devices.

A separate engine instance (never the live one) loads the selected model and is
driven block by block through `audio_callback` with a synthetic voice-like
signal, so DPDFNet, pitch extraction, index, inference, resampling, output noise
reduction, volume balance, SOLA and the vocoder all run exactly as in realtime.
No stream is opened, nothing is recorded or played, and device selection is
bypassed: the stream rate is the model rate, or the selected input device's
default rate in device/ASIO mode (a query only).
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import gc
import threading
import time
from typing import Optional

import numpy as np

import realtime_backend as backend  # same module instance as the app (shared harvest pool)

WARMUP_BLOCKS = 20       # discarded after each rebuild (allocator/kernel autotune)
WARMUP_MAX_BLOCKS = 60   # keep warming while times are still falling
SIGNAL_SECONDS = 6.0


def synthetic_voice(samplerate: int, seconds: float = SIGNAL_SECONDS, gate_db: float = -60.0) -> np.ndarray:
    """Deterministic voiced/unvoiced mix: gliding harmonics, syllable envelope, noise bursts.

    Processing cost hardly depends on content, but silence below the noise gate
    would skip work and make the result optimistic, so the level is kept well
    above the gate.
    """
    rng = np.random.default_rng(20261106)
    n = int(samplerate * seconds)
    t = np.arange(n, dtype=np.float64) / samplerate
    f0 = 165.0 * 2 ** (0.6 * np.sin(2 * np.pi * 0.23 * t) + 0.25 * np.sin(2 * np.pi * 1.7 * t))
    phase = 2 * np.pi * np.cumsum(f0) / samplerate
    voiced = sum(np.sin(k * phase) / k for k in range(1, 16))
    syllable = 0.55 + 0.45 * np.sin(2 * np.pi * 3.1 * t) ** 2
    noise = rng.standard_normal(n)
    unvoiced = (np.sin(2 * np.pi * 0.9 * t) > 0.75).astype(np.float64)  # ~20% fricative-like
    signal = voiced * syllable * (1 - unvoiced) + 0.6 * noise * unvoiced
    signal /= np.sqrt(np.mean(signal ** 2))
    target_db = max(-18.0, float(gate_db) + 18.0)  # >= 18 dB above the gate
    signal *= 10 ** (target_db / 20.0)
    peak = np.max(np.abs(signal))
    if peak > 0.95:
        signal *= 0.95 / peak
    return signal.astype(np.float32)


class _BenchmarkEngine(backend.HeadlessRealtimeEngine):
    """Same processing objects as realtime; device lookups are replaced by fixed answers."""

    def __init__(self, channels: int = 2):
        super().__init__()
        self._bench_channels = channels
        self._bench_rate: Optional[int] = None
        self._probe_cache = None

    def _winml_graph_backend(self):
        # Each candidate has a different graph shape. Share the encoder with
        # normal sessions but keep only the current probe's temporary synth.
        selected = self._windows_ml
        selected.cache_root.mkdir(parents=True, exist_ok=True)
        self._probe_cache = TemporaryDirectory(prefix="probe-", dir=selected.cache_root)
        return SimpleNamespace(device_id=selected.device_id, cache_root=Path(self._probe_cache.name),
                               prepare_shared=selected.prepare_shared)

    def _drop_winml_binding(self):
        super()._drop_winml_binding()
        if self._probe_cache is not None:
            self._probe_cache.cleanup()
            self._probe_cache = None

    def update_devices(self, hostapi_name: str = "", *, reset: bool = False) -> None:
        del hostapi_name, reset

    def set_devices(self, *args, **kwargs) -> None:
        del args, kwargs

    def get_device_channels(self) -> int:
        return self._bench_channels

    def get_device_samplerate(self) -> int:
        if self._bench_rate is None:
            rate = 48000
            index = getattr(self.settings, "audio_input_index", None)
            try:
                if index is not None:
                    rate = int(round(backend.sd.query_devices(device=int(index))["default_samplerate"]))
            except Exception:
                rate = int(getattr(self.settings, "sample_rate", 0) or 48000)
            self._bench_rate = rate
        return self._bench_rate


def measurement_settings(settings: backend.RealtimeSettings) -> backend.RealtimeSettings:
    """Conversion path only: no passthrough, no mutes or gains, no outputs."""
    return replace(
        settings, passthrough=False, input_muted=False, output_muted=False,
        input_gain_db=0.0, output_gain_db=0.0, monitor_enabled=False, output_enabled=False,
    )


DPDFNET_UNAVAILABLE = "AI入力ノイズ除去を開始できなかったため、現在の設定では測定できません。"


class BlockBenchmark:
    """Load once, then time any block length (and harvest process count)."""

    def __init__(self, settings: backend.RealtimeSettings):
        self.base = measurement_settings(settings)
        self.engine = _BenchmarkEngine()
        self._cancel = threading.Event()
        self._signal = None
        self._position = 0
        self._pool_size_before = backend._harvest_pool.n_cpu
        self.samplerate = None
        # The engine turns DPDFNet off when it cannot start it; remember what was asked.
        self._wants_dpdfnet = bool(getattr(settings, "dpdfnet_enabled", False))

    # -- lifecycle ---------------------------------------------------------------------
    def cancel(self) -> None:
        self._cancel.set()
        self.engine._cancel_event.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def load(self) -> bool:
        self.engine.begin_operation()
        ok = self.engine.prepare(self.base, warmup=True)
        if ok:
            self._require_requested_processing()
            self.samplerate = self.engine.samplerate
            self._signal = synthetic_voice(self.samplerate, gate_db=self.base.threhold)
        return ok and not self.cancelled

    def close(self) -> None:
        """Free the benchmark copy; restore the shared harvest pool to its previous size."""
        engine = self.engine
        engine._running = False
        if getattr(engine, "_windows_ml", None) is not None:
            engine._drop_winml_binding()
        with engine.processing_lock, engine.lock:
            engine._close_input_enhancer()
            for name in ("rvc", "settings", "config", "input_wav", "input_wav_res", "sola_buffer",
                         "sola_den_kernel", "output_buffer", "fade_in_window", "fade_out_window",
                         "resampler", "resampler2", "output_denoiser"):
                if hasattr(engine, name):
                    setattr(engine, name, None)
            engine._prepared_signature = None
        self._signal = None
        gc.collect()
        torch = getattr(backend, "torch", None)
        if torch is not None and torch.cuda.is_available():
            torch.cuda.empty_cache()
        if self._pool_size_before:
            backend._harvest_pool.ensure_started(self._pool_size_before)
        elif backend._harvest_pool.n_cpu:
            backend._harvest_pool.shutdown()

    def _require_requested_processing(self) -> None:
        """Never time a lighter path than the user runs: a failed DPDFNet start is an error."""
        if self._wants_dpdfnet and self.engine.input_enhancer is None:
            # The cause is already in the log (DPDFNet initialization failed: ...).
            raise backend.BackendError(DPDFNET_UNAVAILABLE)

    # -- measurement -------------------------------------------------------------------
    def _rebuild(self, block_seconds: float, processes: Optional[int]) -> bool:
        settings = replace(self.base, block_time=float(block_seconds),
                           n_cpu=int(processes) if processes else self.base.n_cpu)
        if settings.f0method == "harvest":
            backend._harvest_pool.ensure_started(settings.n_cpu)
        engine = self.engine
        engine.settings = settings
        # Reuses the loaded HuBERT/synthesizer/RMVPE (same model path) and rebuilds
        # every block-length dependent buffer, resampler and enhancer.
        if not engine._start_vc(settings, start_stream=False, warmup=True):
            return False  # cancelled
        self._require_requested_processing()
        engine.settings = settings
        engine.function = engine._function_for_settings(settings)
        return not self.cancelled

    def _next_block(self, frames: int) -> np.ndarray:
        signal = self._signal
        if self._position + frames > signal.shape[0]:
            self._position = 0
        block = signal[self._position:self._position + frames].copy()
        self._position += frames
        return block[:, None]

    def _run_block(self, frames: int, out: np.ndarray) -> float:
        indata = self._next_block(frames)
        started = time.perf_counter()
        self.engine.audio_callback(indata, out, frames, None, None)
        elapsed = (time.perf_counter() - started) * 1000.0
        error = self.engine.take_runtime_error()
        if error:
            raise RuntimeError(error)
        return elapsed

    def measure(self, block_seconds: float, blocks: int, processes: Optional[int] = None) -> list:
        """Callback durations in ms for `blocks` consecutive blocks after warm-up."""
        if self.cancelled or not self._rebuild(block_seconds, processes):
            return []
        engine = self.engine
        frames = engine.block_frame
        out = np.zeros((frames, engine.channels), dtype=np.float32)
        engine._running = True
        try:
            recent = []
            for index in range(WARMUP_MAX_BLOCKS):
                if self.cancelled:
                    return []
                recent.append(self._run_block(frames, out))
                if index + 1 >= WARMUP_BLOCKS:
                    tail = recent[-5:]
                    head = recent[-10:-5]
                    if head and (sum(tail) / len(tail)) >= 0.97 * (sum(head) / len(head)):
                        break  # no longer getting faster
            samples = []
            for _ in range(int(blocks)):
                if self.cancelled:
                    return []
                samples.append(self._run_block(frames, out))
            return samples
        finally:
            engine._running = False
            # Pitch/feature history from the test signal must never reach a later run.
            rvc = engine.rvc
            if rvc is not None:
                for name in ("cache_pitch", "cache_pitchf"):
                    cache = getattr(rvc, name, None)
                    if cache is not None:
                        cache.zero_()

class RecommendationJob:
    """One measurement run: load, (harvest) process count, block search, cleanup.

    `cancel()` may be called from another thread; it also interrupts a model
    rebuild in progress. The returned Recommendation gets samplerate/processes.
    """

    def __init__(self, settings, criteria, *, max_processes=None):
        self.settings = settings
        self.criteria = criteria
        self.max_processes = max_processes
        self.bench = BlockBenchmark(settings)

    def cancel(self) -> None:
        self.bench.cancel()

    def run(self, progress=None):
        import block_recommend as rec

        bench = self.bench
        stop = lambda: bench.cancelled
        try:
            if progress:
                progress("load", 0)
            if not bench.load():
                raise rec.Cancelled()
            processes = process_results = None
            if self.settings.f0method == "harvest" and self.max_processes and self.max_processes > 1:
                processes, process_results = rec.recommend_process_count(
                    lambda count, blocks: bench.measure(self.settings.block_time, blocks, processes=count),
                    self.max_processes, cancelled=stop, progress=progress)
            result = rec.recommend(
                lambda seconds, blocks: bench.measure(seconds, blocks, processes=processes),
                self.settings.block_time, self.criteria, progress=progress, cancelled=stop,
                min_ticks=rec.min_ticks_for_fade(self.settings.fade_time))
            result.samplerate = bench.samplerate
            result.processes = processes
            result.process_results = process_results
            return result
        finally:
            bench.close()


__all__ = ["BlockBenchmark", "RecommendationJob", "synthetic_voice", "measurement_settings"]
