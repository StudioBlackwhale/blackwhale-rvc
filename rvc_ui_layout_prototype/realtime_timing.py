"""Version-independent timing keys and sample counts for fade separation, phase 1.

Phase 2 bounds (2026-11-08): fade up to 150 ms, lookahead up to 3 s. The
phase-vocoder cost grows with the square of the fade length; long overlaps
and long lookahead are not yet verified with real models and devices.
The old Japanese key means TOTAL tail context, never the new overlap alone.
"""
from dataclasses import dataclass
import math

DEFAULT_MONITOR_DELAY_MS = 50
MAX_MONITOR_DELAY_MS = 300


def monitor_delay_ms(value):
    """Milliseconds in a saved preference or a live setting."""
    if type(value) is int and 0 <= value <= MAX_MONITOR_DELAY_MS:
        return value
    return DEFAULT_MONITOR_DELAY_MS


LEGACY_FADE_KEY = "フェードイン/アウト"
FADE_KEY = "フェード長"
LOOKAHEAD_KEY = "後方文脈"
FADE_MIN, FADE_MAX, FADE_DEFAULT = .01, .15, .04
LOOKAHEAD_MIN, LOOKAHEAD_MAX, LOOKAHEAD_DEFAULT = 0.0, 3.0, .01
INVALID_TIMING = "フェードまたは後方文脈の設定値が範囲外です。"
FADE_LONGER_THAN_BLOCK = "フェード長はサンプリング長さ以下にしてください。"


def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _valid_step(value, minimum, maximum):
    return (_number(value) and minimum <= value <= maximum
            and abs(value * 100 - round(value * 100)) <= 1e-6)


def split_legacy_fade(value):
    """Legacy controls use 10 ms ticks; 0 used to mean a 10 ms overlap."""
    if not _number(value):
        # Preserve invalidity for the strict importer; permissive restore ignores it.
        return value, value
    # Permissive restoration matches the old UI bounds, also avoiding overflow
    # for a corrupt but finite huge number. Strict import checks happen earlier.
    ticks = max(1, round(min(.50, max(.01, value)) * 100))
    overlap = min(ticks, 4)
    return overlap / 100, (ticks - overlap) / 100


def migrate_timing_parameters(parameters, *, strict=False):
    """Copy, split legacy only when present, preserve explicit new keys.

Missing new keys stay missing for partial imports. Repeated migration is a no-op.
Strict imports reject invalid legacy values BEFORE quantization can conceal them.
"""
    if not isinstance(parameters, dict):
        return parameters
    result = dict(parameters)
    if LEGACY_FADE_KEY in result:
        old = result.pop(LEGACY_FADE_KEY)
        if strict and not _valid_step(old, 0.0, .50):
            raise ValueError(INVALID_TIMING)
        fade, lookahead = split_legacy_fade(old)
        result.setdefault(FADE_KEY, fade)
        result.setdefault(LOOKAHEAD_KEY, lookahead)
    if strict:
        for key, low, high in ((FADE_KEY, FADE_MIN, FADE_MAX),
                               (LOOKAHEAD_KEY, LOOKAHEAD_MIN, LOOKAHEAD_MAX)):
            if key in result and not _valid_step(result[key], low, high):
                raise ValueError(INVALID_TIMING)
    return result


def timing_seconds(parameters):
    values = migrate_timing_parameters(parameters, strict=True) or {}
    return (float(values.get(FADE_KEY, FADE_DEFAULT)),
            float(values.get(LOOKAHEAD_KEY, LOOKAHEAD_DEFAULT)))


def legacy_config_parameters(document):
    """Read old configs/config.json, preferring a new explicit timing pair."""
    if document.get("timing_version") == 2:
        return {FADE_KEY: document.get("fade_time", FADE_DEFAULT),
                LOOKAHEAD_KEY: document.get("lookahead_time", LOOKAHEAD_DEFAULT)}
    return migrate_timing_parameters({LEGACY_FADE_KEY: document.get("crossfade_length", .05)})


@dataclass(frozen=True)
class RealtimeTiming:
    quantum: int
    block: int
    past: int
    overlap: int
    lookahead: int
    search: int

    @classmethod
    def from_seconds(cls, samplerate, block, past, fade, lookahead):
        if not _valid_step(fade, FADE_MIN, FADE_MAX) or not _valid_step(lookahead, 0, LOOKAHEAD_MAX):
            raise ValueError(INVALID_TIMING)
        if not all(_number(v) and v > 0 for v in (samplerate, block, past)):
            raise ValueError(INVALID_TIMING)
        zc = int(samplerate) // 100
        if zc < 1:
            raise ValueError(INVALID_TIMING)
        frames = lambda seconds: int(round(seconds * samplerate / zc)) * zc
        result = cls(zc, frames(block), frames(past), max(zc, frames(fade)), frames(lookahead), zc)
        # The current engine has 1,024 10-ms pitch-history entries. Do not let an
        # externally edited config create incompatible feature/pitch shapes.
        if result.overlap > result.block:
            raise ValueError(FADE_LONGER_THAN_BLOCK)
        if result.total // zc > 1024:
            raise ValueError(INVALID_TIMING)
        return result

    @property
    def tail(self):
        return self.overlap + self.lookahead

    @property
    def total(self):
        return self.past + self.block + self.tail + self.search

    @property
    def skip_head(self):
        return self.past // self.quantum

    @property
    def return_length(self):
        return (self.block + self.overlap + self.search) // self.quantum

    def alignment_samples(self, offset):
        if not 0 <= offset <= self.search:
            raise ValueError("Invalid SOLA offset")
        return self.tail + self.search - offset
