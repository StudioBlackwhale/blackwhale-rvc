"""Stateless quantile mapping for Personal Pitch Range Adapter v0.1."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Union

import numpy as np

from .profile import F0Profile


ArrayStrength = Union[float, np.ndarray]


def hz_to_midi_numpy(f0_hz: np.ndarray) -> np.ndarray:
    return 69.0 + 12.0 * np.log2(f0_hz / 440.0)


def midi_to_hz_numpy(pitch_midi: np.ndarray) -> np.ndarray:
    return 440.0 * np.exp2((pitch_midi - 69.0) / 12.0)


@dataclass(frozen=True)
class _MapperParameters:
    source: np.ndarray
    target: np.ndarray
    center_shift: float
    profile_center_shift: float
    max_range_warp: float
    low_slope: float
    high_slope: float


class F0Mapper:
    """Map voiced F0 values while preserving length and unvoiced positions."""

    def __init__(
        self,
        source_profile: F0Profile,
        target_profile: F0Profile,
        max_center_shift_semitones: float = 18.0,
        max_range_warp_semitones: float = 4.0,
        endpoint_slope_min: float = 0.5,
        endpoint_slope_max: float = 2.0,
    ) -> None:
        source = np.asarray(source_profile.mapping_quantiles(), dtype=np.float64)
        target = np.asarray(target_profile.mapping_quantiles(), dtype=np.float64)
        if source.shape != (7,) or target.shape != (7,):
            raise ValueError("pitch mapper requires seven P05-P95 anchors")
        if np.any(np.diff(source) <= 0) or np.any(np.diff(target) <= 0):
            raise ValueError("pitch mapper anchors must be strictly increasing")
        center_limit = max(0.0, float(max_center_shift_semitones))
        warp_limit = max(0.0, float(max_range_warp_semitones))
        slope_min = max(0.01, float(endpoint_slope_min))
        slope_max = max(slope_min, float(endpoint_slope_max))
        profile_center_shift = float(target[3] - source[3])
        center_shift = float(np.clip(profile_center_shift, -center_limit, center_limit))
        low_slope = float(np.clip((target[1] - target[0]) / (source[1] - source[0]), slope_min, slope_max))
        high_slope = float(np.clip((target[-1] - target[-2]) / (source[-1] - source[-2]), slope_min, slope_max))
        source.setflags(write=False)
        target.setflags(write=False)
        self.source_profile = source_profile
        self.target_profile = target_profile
        self.max_center_shift_semitones = center_limit
        self.max_range_warp_semitones = warp_limit
        self.endpoint_slope_min = slope_min
        self.endpoint_slope_max = slope_max
        self._parameters = _MapperParameters(
            source=source,
            target=target,
            center_shift=center_shift,
            profile_center_shift=profile_center_shift,
            max_range_warp=warp_limit,
            low_slope=low_slope,
            high_slope=high_slope,
        )

    @property
    def center_shift_semitones(self) -> float:
        return self._parameters.center_shift

    def _mapped_midi_numpy(self, source_midi: np.ndarray) -> np.ndarray:
        params = self._parameters
        mapped = np.interp(source_midi, params.source, params.target)
        low = source_midi < params.source[0]
        high = source_midi > params.source[-1]
        if np.any(low):
            mapped[low] = params.target[0] + (
                source_midi[low] - params.source[0]
            ) * params.low_slope
        if np.any(high):
            mapped[high] = params.target[-1] + (
                source_midi[high] - params.source[-1]
            ) * params.high_slope
        return mapped

    def map_numpy(
        self,
        f0_hz,
        center_strength: ArrayStrength = 1.0,
        range_strength: ArrayStrength = 1.0,
        output_dtype: Optional[np.dtype] = None,
    ) -> np.ndarray:
        """Return an independent mapped array without changing the V/UV mask."""

        source = np.asarray(f0_hz)
        dtype = np.dtype(output_dtype) if output_dtype is not None else (
            source.dtype if np.issubdtype(source.dtype, np.floating) else np.dtype(np.float32)
        )
        center_value = np.asarray(center_strength)
        range_value = np.asarray(range_strength)
        zero_strength = bool(np.all(center_value == 0)) and bool(np.all(range_value == 0))
        if zero_strength and np.all(np.isfinite(source)) and np.all(source >= 0):
            return source.astype(dtype, copy=True)
        output = np.zeros(source.shape, dtype=dtype)
        voiced = np.isfinite(source) & (source > 0)
        if not np.any(voiced):
            return output
        original_hz = source[voiced].astype(np.float64, copy=False)
        original_midi = hz_to_midi_numpy(original_hz)
        mapped_midi = self._mapped_midi_numpy(original_midi)
        local_warp = mapped_midi - original_midi - self._parameters.profile_center_shift
        local_warp = np.clip(
            local_warp,
            -self._parameters.max_range_warp,
            self._parameters.max_range_warp,
        )
        center = np.nan_to_num(
            np.asarray(center_strength, dtype=np.float64), nan=0.0, posinf=1.0, neginf=0.0
        )
        width = np.nan_to_num(np.asarray(range_strength, dtype=np.float64), nan=0.0, posinf=1.0, neginf=0.0)
        if center.ndim:
            center = np.broadcast_to(center, source.shape)[voiced]
        if width.ndim:
            width = np.broadcast_to(width, source.shape)[voiced]
        final_midi = (
            original_midi
            + np.clip(center, 0.0, 1.0) * self._parameters.center_shift
            + np.clip(width, 0.0, 1.0) * local_warp
        )
        mapped_hz = midi_to_hz_numpy(final_midi)
        mapped_hz = np.nan_to_num(mapped_hz, nan=0.0, posinf=0.0, neginf=0.0)
        mapped_hz[mapped_hz < 0] = 0
        output[voiced] = mapped_hz.astype(dtype, copy=False)
        return output

    def prepare_torch(self, device, dtype=None) -> "TorchF0Mapper":
        """Prebuild device anchors outside the callback for future extractors."""

        return TorchF0Mapper(self, device=device, dtype=dtype)


class TorchF0Mapper:
    """Torch-native mapper with all constants prepared at construction time."""

    def __init__(self, mapper: F0Mapper, device, dtype=None) -> None:
        import torch

        self._torch = torch
        self._dtype = dtype or torch.float32
        self._device = torch.device(device)
        params = mapper._parameters
        self._source = torch.tensor(params.source, device=self._device, dtype=self._dtype)
        self._target = torch.tensor(params.target, device=self._device, dtype=self._dtype)
        self._center_shift = torch.tensor(
            params.center_shift, device=self._device, dtype=self._dtype
        )
        self._max_range_warp = float(params.max_range_warp)
        self._low_slope = torch.tensor(params.low_slope, device=self._device, dtype=self._dtype)
        self._profile_center_shift = torch.tensor(
            params.profile_center_shift, device=self._device, dtype=self._dtype
        )
        self._high_slope = torch.tensor(params.high_slope, device=self._device, dtype=self._dtype)

    def map(self, f0_hz, center_strength=1.0, range_strength=1.0):
        torch = self._torch
        if not torch.is_tensor(f0_hz):
            raise TypeError("TorchF0Mapper requires a torch.Tensor")
        if f0_hz.device != self._device:
            raise ValueError("F0 tensor is not on the prepared mapper device")
        output = torch.zeros_like(f0_hz)
        voiced = torch.isfinite(f0_hz) & (f0_hz > 0)
        original = f0_hz[voiced].to(dtype=self._dtype)
        midi = 69.0 + 12.0 * torch.log2(original / 440.0)
        indices = torch.bucketize(midi, self._source[1:-1])
        left_x = self._source[indices]
        right_x = self._source[indices + 1]
        left_y = self._target[indices]
        right_y = self._target[indices + 1]
        mapped = left_y + (midi - left_x) * (right_y - left_y) / (right_x - left_x)
        low = midi < self._source[0]
        high = midi > self._source[-1]
        mapped = torch.where(
            low,
            self._target[0] + (midi - self._source[0]) * self._low_slope,
            mapped,
        )
        mapped = torch.where(
            high,
            self._target[-1] + (midi - self._source[-1]) * self._high_slope,
            mapped,
        )
        local_warp = torch.clamp(
            mapped - midi - self._profile_center_shift,
            -self._max_range_warp,
            self._max_range_warp,
        )
        center = torch.nan_to_num(
            torch.as_tensor(center_strength, dtype=self._dtype, device=self._device), nan=0.0, posinf=1.0, neginf=0.0
        )
        width = torch.nan_to_num(torch.as_tensor(range_strength, dtype=self._dtype, device=self._device), nan=0.0, posinf=1.0, neginf=0.0)
        if center.ndim:
            center = torch.broadcast_to(center, f0_hz.shape)[voiced]
        if width.ndim:
            width = torch.broadcast_to(width, f0_hz.shape)[voiced]
        final_midi = midi + torch.clamp(center, 0.0, 1.0) * self._center_shift
        final_midi = final_midi + torch.clamp(width, 0.0, 1.0) * local_warp
        mapped_hz = 440.0 * torch.exp2((final_midi - 69.0) / 12.0)
        mapped_hz = torch.nan_to_num(mapped_hz, nan=0.0, posinf=0.0, neginf=0.0)
        output[voiced] = mapped_hz.to(dtype=f0_hz.dtype)
        return output
