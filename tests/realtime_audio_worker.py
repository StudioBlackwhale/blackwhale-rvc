"""Legacy bounded block worker retained for isolated queue tests.

The realtime backend does not import this module. A callback-sized worker queue
adds one or more complete RVC blocks of latency and must not be used for the
DPDFNet pre-RVC path.
"""

from __future__ import annotations

import threading
import time
import traceback
from typing import Callable, Optional

import numpy as np


class _WorkerTimingStats:
    def __init__(self, window_size: int = 256):
        self._values = np.zeros(max(8, int(window_size)), dtype=np.float64)
        self._index = 0
        self._window_count = 0
        self._count = 0
        self._total_ms = 0.0
        self._max_ms = 0.0
        self._audio_seconds = 0.0
        self._lock = threading.Lock()

    def reset(self) -> None:
        with self._lock:
            self._index = 0
            self._window_count = 0
            self._count = 0
            self._total_ms = 0.0
            self._max_ms = 0.0
            self._audio_seconds = 0.0

    def record(self, elapsed_ms: float, block_frames: int, sample_rate: int) -> None:
        elapsed_ms = max(0.0, float(elapsed_ms))
        with self._lock:
            self._values[self._index] = elapsed_ms
            self._index = (self._index + 1) % self._values.size
            self._window_count = min(self._window_count + 1, self._values.size)
            self._count += 1
            self._total_ms += elapsed_ms
            self._max_ms = max(self._max_ms, elapsed_ms)
            self._audio_seconds += block_frames / float(sample_rate)

    def snapshot(self) -> dict:
        with self._lock:
            average = self._total_ms / self._count if self._count else 0.0
            if self._window_count:
                values = self._values[: self._window_count].copy()
                p95 = float(np.percentile(values, 95))
                latest = float(self._values[(self._index - 1) % self._values.size])
            else:
                p95 = 0.0
                latest = 0.0
            realtime_factor = (
                (self._total_ms / 1000.0) / self._audio_seconds
                if self._audio_seconds > 0
                else 0.0
            )
            return {
                "blocks": self._count,
                "latest_ms": latest,
                "average_ms": average,
                "p95_ms": p95,
                "max_ms": self._max_ms,
                "realtime_factor": realtime_factor,
                "audio_seconds": self._audio_seconds,
            }


class RealtimeAudioWorker:
    """One ordered, callback-clocked worker using bounded SPSC rings."""

    def __init__(
        self,
        block_frames: int,
        channels: int,
        sample_rate: int,
        process_block: Callable[[np.ndarray], np.ndarray],
        queue_blocks: int = 3,
        startup_blocks: int = 1,
        error_callback: Optional[Callable[[str], None]] = None,
    ):
        self.block_frames = max(1, int(block_frames))
        self.channels = max(1, int(channels))
        self.sample_rate = max(1, int(sample_rate))
        self.queue_blocks = max(2, int(queue_blocks))
        self.startup_blocks = max(1, min(int(startup_blocks), self.queue_blocks))
        self.pipeline_latency_samples = self.startup_blocks * self.block_frames
        self._process_block = process_block
        self._error_callback = error_callback
        self._input = np.empty(
            (self.queue_blocks, self.block_frames), dtype=np.float32
        )
        self._input_sequence = np.empty(self.queue_blocks, dtype=np.int64)
        self._output_capacity = self.queue_blocks + self.startup_blocks
        self._output = np.empty(
            (self._output_capacity, self.block_frames, self.channels),
            dtype=np.float32,
        )
        self._output_sequence = np.empty(self._output_capacity, dtype=np.int64)
        self._work_input = np.empty(self.block_frames, dtype=np.float32)
        self._startup_silence = np.zeros(
            (self.block_frames, self.channels), dtype=np.float32
        )
        self._input_write_count = 0
        self._input_read_count = 0
        self._output_write_count = 0
        self._output_read_count = 0
        self._next_output_sequence = -self.startup_blocks
        self._input_high_water = 0
        self._output_high_water = 0
        self._input_overruns = 0
        self._output_underruns = 0
        self._sequence_errors = 0
        self._submitted_samples = 0
        self._processed_samples = 0
        self._delivered_samples = 0
        self._fatal_error: Optional[str] = None
        self._stop_requested = False
        self._thread: Optional[threading.Thread] = None
        self._wake_event = threading.Event()
        self._lifecycle_lock = threading.Lock()
        self._timings = _WorkerTimingStats()

    @property
    def is_running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive() and not self._stop_requested

    @property
    def fatal_error(self) -> Optional[str]:
        return self._fatal_error

    def _input_depth(self) -> int:
        return max(0, self._input_write_count - self._input_read_count)

    def _output_depth(self) -> int:
        return max(0, self._output_write_count - self._output_read_count)

    def _push_output(self, sequence: int, output: np.ndarray) -> None:
        write_count = self._output_write_count
        if write_count - self._output_read_count >= self._output_capacity:
            raise BufferError("audio worker output FIFO overflow")
        index = write_count % self._output_capacity
        self._output[index, :, :] = output
        self._output_sequence[index] = int(sequence)
        self._output_write_count = write_count + 1
        self._output_high_water = max(
            self._output_high_water, self._output_depth()
        )

    def start(self) -> None:
        with self._lifecycle_lock:
            thread = self._thread
            if thread is not None and thread.is_alive():
                if not self._stop_requested:
                    return
                raise RuntimeError("previous realtime audio worker is still stopping")
            self._input_write_count = 0
            self._input_read_count = 0
            self._output_write_count = 0
            self._output_read_count = 0
            self._next_output_sequence = -self.startup_blocks
            self._input_high_water = 0
            self._output_high_water = 0
            self._input_overruns = 0
            self._output_underruns = 0
            self._sequence_errors = 0
            self._submitted_samples = 0
            self._processed_samples = 0
            self._delivered_samples = 0
            self._fatal_error = None
            self._stop_requested = False
            self._wake_event.clear()
            self._timings.reset()
            for sequence in range(-self.startup_blocks, 0):
                self._push_output(sequence, self._startup_silence)
            self._thread = threading.Thread(
                target=self._run,
                name="newRVCv2-audio-worker",
                daemon=True,
            )
            self._thread.start()

    def stop(self, timeout: float = 2.0) -> bool:
        self._stop_requested = True
        self._wake_event.set()
        thread = self._thread
        if (
            thread is not None
            and thread is not threading.current_thread()
            and thread.is_alive()
        ):
            thread.join(max(0.0, float(timeout)))
        stopped = thread is None or not thread.is_alive()
        if stopped:
            with self._lifecycle_lock:
                if self._thread is thread:
                    self._thread = None
                self._input_read_count = self._input_write_count
                self._output_read_count = self._output_write_count
        return stopped

    def _enqueue_input(self, mono_block) -> bool:
        block = np.asarray(mono_block, dtype=np.float32).reshape(-1)
        if block.size != self.block_frames:
            self._set_fatal(
                f"audio worker input length {block.size} != {self.block_frames}"
            )
            return False
        if self._stop_requested or self._fatal_error is not None:
            return False
        write_count = self._input_write_count
        if write_count - self._input_read_count >= self.queue_blocks:
            self._input_overruns += 1
            return False
        index = write_count % self.queue_blocks
        self._input[index, :] = block
        self._input_sequence[index] = write_count
        self._input_write_count = write_count + 1
        self._submitted_samples += self.block_frames
        self._input_high_water = max(self._input_high_water, self._input_depth())
        self._wake_event.set()
        return True

    def _dequeue_output(self, outdata) -> bool:
        output = np.asarray(outdata)
        expected_shape = (self.block_frames, self.channels)
        if output.shape != expected_shape:
            output.fill(0)
            self._set_fatal(
                f"audio worker output shape {output.shape} != {expected_shape}"
            )
            return False
        read_count = self._output_read_count
        if read_count >= self._output_write_count:
            self._output_underruns += 1
            output.fill(0)
            return False
        index = read_count % self._output_capacity
        sequence = int(self._output_sequence[index])
        if sequence != self._next_output_sequence:
            self._sequence_errors += 1
            output.fill(0)
            self._set_fatal(
                f"audio worker output sequence {sequence} != "
                f"{self._next_output_sequence}"
            )
            return False
        output[:, :] = self._output[index]
        self._output_read_count = read_count + 1
        self._next_output_sequence += 1
        self._delivered_samples += self.block_frames
        return True

    def exchange(self, mono_block, outdata) -> tuple[bool, bool]:
        """Enqueue current input and dequeue prior output without waiting."""
        submitted = self._enqueue_input(mono_block)
        delivered = self._dequeue_output(outdata)
        return submitted, delivered

    def submit(self, mono_block) -> bool:
        return self._enqueue_input(mono_block)

    def read_into(self, outdata) -> bool:
        return self._dequeue_output(outdata)

    def _set_fatal(self, message: str) -> None:
        if self._fatal_error is not None:
            return
        self._fatal_error = str(message)
        self._stop_requested = True
        self._wake_event.set()
        if self._error_callback is not None:
            self._error_callback(self._fatal_error)

    def _run(self) -> None:
        while True:
            if self._stop_requested:
                return
            read_count = self._input_read_count
            if read_count >= self._input_write_count:
                self._wake_event.clear()
                if self._stop_requested:
                    return
                if read_count >= self._input_write_count:
                    self._wake_event.wait()
                continue

            index = read_count % self.queue_blocks
            sequence = int(self._input_sequence[index])
            self._work_input[:] = self._input[index]
            self._input_read_count = read_count + 1
            if sequence != read_count:
                self._sequence_errors += 1
                self._set_fatal(
                    f"audio worker sequence {sequence} != {read_count}"
                )
                return

            started_at = time.perf_counter()
            try:
                result = np.asarray(
                    self._process_block(self._work_input), dtype=np.float32
                )
                expected_shape = (self.block_frames, self.channels)
                if result.shape != expected_shape:
                    raise RuntimeError(
                        f"audio worker result shape {result.shape} != {expected_shape}"
                    )
                if not np.all(np.isfinite(result)):
                    raise RuntimeError("audio worker result contains non-finite samples")
                elapsed_ms = (time.perf_counter() - started_at) * 1000.0
                self._timings.record(
                    elapsed_ms, self.block_frames, self.sample_rate
                )
                self._push_output(sequence, result)
                self._processed_samples += self.block_frames
            except Exception:
                self._set_fatal(traceback.format_exc())
                return

    def performance_snapshot(self) -> dict:
        result = self._timings.snapshot()
        result.update(
            {
                "running": self.is_running,
                "startup_blocks": self.startup_blocks,
                "pipeline_latency_samples": self.pipeline_latency_samples,
                "input_depth_blocks": self._input_depth(),
                "output_depth_blocks": self._output_depth(),
                "input_high_water_blocks": self._input_high_water,
                "output_high_water_blocks": self._output_high_water,
                "input_overruns": self._input_overruns,
                "output_underruns": self._output_underruns,
                "sequence_errors": self._sequence_errors,
                "submitted_samples": self._submitted_samples,
                "processed_samples": self._processed_samples,
                "delivered_samples": self._delivered_samples,
                "fatal_error": self._fatal_error,
            }
        )
        return result
