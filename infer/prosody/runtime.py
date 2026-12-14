"""Small control-state owner for realtime pitch-range mapping."""

from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np

from .f0_mapper import F0Mapper


@dataclass(frozen=True)
class MapperPerformance:
    calls: int
    average_ms: float
    p95_ms: float
    p99_ms: float
    max_ms: float


class AdaptiveF0Runtime:
    """Own an immutable mapper plus scalar causal strength-ramp state."""

    def __init__(
        self,
        mapper: F0Mapper,
        center_strength: float = 1.0,
        range_strength: float = 1.0,
        ramp_ms: float = 200.0,
        frame_rate: float = 100.0,
        timing_capacity: int = 4096,
    ) -> None:
        self.mapper = mapper
        self.frame_rate = max(1.0, float(frame_rate))
        self.ramp_frames = max(1, int(round(max(1.0, float(ramp_ms)) * self.frame_rate / 1000.0)))
        self._current_center = 0.0
        self._current_range = 0.0
        self._target_center = self._clamp_strength(center_strength)
        self._target_range = self._clamp_strength(range_strength)
        self._remaining_frames = self.ramp_frames
        self._timings = np.zeros(max(32, int(timing_capacity)), dtype=np.float64)
        self._timing_index = 0
        self._timing_count = 0
        self._timing_total_ms = 0.0
        self._timing_max_ms = 0.0

    @staticmethod
    def _clamp_strength(value: float) -> float:
        return min(1.0, max(0.0, float(value)))

    @property
    def is_effective(self) -> bool:
        return (
            self._current_center > 0.0
            or self._current_range > 0.0
            or self._target_center > 0.0
            or self._target_range > 0.0
        )

    def set_strengths(self, center_strength: float, range_strength: float) -> None:
        center = self._clamp_strength(center_strength)
        width = self._clamp_strength(range_strength)
        if center == self._target_center and width == self._target_range:
            return
        self._target_center = center
        self._target_range = width
        self._remaining_frames = self.ramp_frames


    def _strength_vectors(self, length: int, new_frame_count: int):
        if length <= 0:
            return self._current_center, self._current_range
        if self._remaining_frames <= 0:
            return self._target_center, self._target_range
        new_frames = min(max(1, int(new_frame_count)), max(1, int(length)))
        history = max(0, int(length) - new_frames)
        step_count = min(new_frames, self._remaining_frames)
        center_end = self._current_center + (
            self._target_center - self._current_center
        ) * step_count / self._remaining_frames
        range_end = self._current_range + (
            self._target_range - self._current_range
        ) * step_count / self._remaining_frames
        center = np.empty(length, dtype=np.float64)
        width = np.empty(length, dtype=np.float64)
        center[:history] = self._current_center
        width[:history] = self._current_range
        center[history:] = np.linspace(
            self._current_center, center_end, new_frames, endpoint=True, dtype=np.float64
        )
        width[history:] = np.linspace(
            self._current_range, range_end, new_frames, endpoint=True, dtype=np.float64
        )
        self._current_center = center_end
        self._current_range = range_end
        self._remaining_frames -= step_count
        if self._remaining_frames <= 0:
            self._current_center = self._target_center
            self._current_range = self._target_range
        return center, width

    def map_numpy(self, f0_hz, new_frame_count: int) -> np.ndarray:
        started = time.perf_counter()
        source = np.asarray(f0_hz)
        center, width = self._strength_vectors(source.size, new_frame_count)
        output = self.mapper.map_numpy(source, center_strength=center, range_strength=width)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        self._timings[self._timing_index] = elapsed_ms
        self._timing_index = (self._timing_index + 1) % self._timings.size
        self._timing_count += 1
        self._timing_total_ms += elapsed_ms
        self._timing_max_ms = max(self._timing_max_ms, elapsed_ms)
        return output

    def performance(self) -> MapperPerformance:
        window_count = min(self._timing_count, self._timings.size)
        if window_count:
            window = self._timings[:window_count]
            p95 = float(np.percentile(window, 95))
            p99 = float(np.percentile(window, 99))
        else:
            p95 = p99 = 0.0
        average = self._timing_total_ms / self._timing_count if self._timing_count else 0.0
        return MapperPerformance(
            calls=self._timing_count,
            average_ms=average,
            p95_ms=p95,
            p99_ms=p99,
            max_ms=self._timing_max_ms,
        )
