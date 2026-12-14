"""Block-length recommendation: search and pass/fail rules (no audio, no torch).

The realtime engine processes each block inside the audio callback, so a block
length is usable when the per-block processing time stays well below the block
itself. The recommendation is the shortest block on the UI's 10 ms grid that
passes with headroom. It is a processing-headroom recommendation, not a sound
quality one, and only the block length (and, for harvest, the process count)
is ever suggested; every other setting is a measurement condition.

`measure(block_seconds, blocks)` is injected: the real one runs the engine's own
callback without opening devices (block_benchmark.py); tests pass fakes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Callable, Optional, Sequence

GRID_MIN = 10       # 0.10 s, the UI minimum (centiseconds)
GRID_MAX = 200      # 2.00 s, the UI maximum
PROBE_BLOCKS = 60   # measured blocks per search probe (after warm-up)
CONFIRM_BLOCKS = 240  # measured blocks for the final candidate
MAX_CONFIRM_STEPS = 6  # if confirmation fails, walk up this many 10 ms steps at most


@dataclass(frozen=True)
class Criteria:
    """Per-block processing time as a fraction of the block length."""
    p95: float
    peak: float
    name: str


STABLE = Criteria(p95=0.70, peak=0.90, name="stable")
LOW_LATENCY = Criteria(p95=0.80, peak=0.95, name="low_latency")
CRITERIA = {c.name: c for c in (STABLE, LOW_LATENCY)}


class Cancelled(Exception):
    pass


def percentile(values: Sequence[float], fraction: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return math.inf
    index = min(len(ordered) - 1, int(math.ceil((len(ordered) - 1) * fraction)))
    return float(ordered[index])


@dataclass(frozen=True)
class Probe:
    ticks: int                 # block length in 10 ms steps
    samples_ms: tuple
    passed: bool
    confirm: bool = False

    @property
    def block_ms(self) -> float:
        return self.ticks * 10.0

    @property
    def p50_ms(self) -> float:
        return percentile(self.samples_ms, 0.50)

    @property
    def p95_ms(self) -> float:
        return percentile(self.samples_ms, 0.95)

    @property
    def max_ms(self) -> float:
        return max(self.samples_ms) if self.samples_ms else math.inf


def judge(ticks: int, samples_ms: Sequence[float], criteria: Criteria) -> bool:
    if not samples_ms:
        return False
    block_ms = ticks * 10.0
    return (percentile(samples_ms, 0.95) <= criteria.p95 * block_ms
            and max(samples_ms) <= criteria.peak * block_ms)


@dataclass
class Recommendation:
    current_ticks: int
    criteria: Criteria
    recommended_ticks: Optional[int] = None
    probes: list = field(default_factory=list)
    reason: str = ""
    samplerate: Optional[int] = None
    processes: Optional[int] = None          # harvest only
    process_results: Optional[dict] = None   # harvest only: count -> p95 ms

    @property
    def found(self) -> bool:
        return self.recommended_ticks is not None

    @property
    def final(self) -> Optional[Probe]:
        confirmed = [p for p in self.probes if p.confirm and p.ticks == self.recommended_ticks]
        return confirmed[-1] if confirmed else None


def to_ticks(seconds: float, minimum: int = GRID_MIN) -> int:
    return int(min(GRID_MAX, max(minimum, round(float(seconds) * 100))))


def min_ticks_for_fade(fade_seconds: float) -> int:
    """Conservative search floor that preserves the requested overlap.

    The engine may clamp an overlap to a shorter block. Keep that runtime policy
    unchanged; recommendation still searches without shortening the overlap.
    """
    return int(min(GRID_MAX, max(GRID_MIN, math.ceil(float(fade_seconds) * 100 - 1e-9))))


def predict_ticks(probes: Sequence[Probe], criteria: Criteria, minimum: int = GRID_MIN) -> Optional[int]:
    """Fit p95(b) = a + c*b over the probes and solve p95(b) = limit * b.

    Every block re-infers past context + block + tail, so processing time grows
    only slowly with the block; the fit gives a good first split for bisection.
    """
    points = [(p.block_ms, p.p95_ms) for p in probes if not p.confirm]
    if len({x for x, _ in points}) < 2:
        return None
    n = len(points)
    mean_x = sum(x for x, _ in points) / n
    mean_y = sum(y for _, y in points) / n
    var = sum((x - mean_x) ** 2 for x, _ in points)
    if var <= 0:
        return None
    slope = sum((x - mean_x) * (y - mean_y) for x, y in points) / var
    intercept = mean_y - slope * mean_x
    if slope >= criteria.p95:
        return None
    block_ms = intercept / (criteria.p95 - slope)
    if not math.isfinite(block_ms):
        return None
    return int(min(GRID_MAX, max(minimum, math.ceil(block_ms / 10.0 - 1e-9))))


def recommend(
    measure: Callable[[float, int], Sequence[float]],
    current_block_seconds: float,
    criteria: Criteria = STABLE,
    *,
    progress: Optional[Callable[[str, int], None]] = None,
    cancelled: Callable[[], bool] = lambda: False,
    probe_blocks: int = PROBE_BLOCKS,
    confirm_blocks: int = CONFIRM_BLOCKS,
    min_ticks: int = GRID_MIN,
) -> Recommendation:
    min_ticks = int(min(GRID_MAX, max(GRID_MIN, min_ticks)))
    # Report the user's actual block, independently of the search floor.
    current = to_ticks(current_block_seconds)
    first_probe = max(current, min_ticks)
    result = Recommendation(current_ticks=current, criteria=criteria)
    tested = {}

    def run(ticks: int, confirm: bool = False) -> Probe:
        if cancelled():
            raise Cancelled()
        if progress is not None:
            progress("confirm" if confirm else "probe", ticks)
        samples = tuple(float(v) for v in measure(ticks / 100.0, confirm_blocks if confirm else probe_blocks))
        if cancelled():
            raise Cancelled()
        probe = Probe(ticks, samples, judge(ticks, samples, criteria), confirm)
        result.probes.append(probe)
        if not confirm:
            tested[ticks] = probe.passed
        return probe

    # 1. Three spread probes (the current block among them when it is in range).
    for ticks in sorted({first_probe, max(25, min_ticks), max(100, min_ticks)}):
        run(ticks)
    passing = [t for t, ok in tested.items() if ok]
    if not passing:
        if not run(GRID_MAX).passed:
            result.reason = "no_passing_block"
            return result
        passing = [GRID_MAX]

    # 2. Bisection between the largest failing and the smallest passing block,
    #    split first at the fitted prediction.
    def bounds():
        hi = min(t for t, ok in tested.items() if ok)
        below = [t for t, ok in tested.items() if not ok and t < hi]
        return (max(below) if below else min_ticks - 1), hi

    lo, hi = bounds()
    guess = predict_ticks(result.probes, criteria, min_ticks)
    while hi - lo > 1:
        mid = guess if guess is not None and lo < guess < hi else (lo + hi) // 2
        guess = None
        run(mid)
        lo, hi = bounds()

    # 3. Confirm with a longer run; walk up on failure.
    candidate = hi
    for _ in range(MAX_CONFIRM_STEPS + 1):
        if run(candidate, confirm=True).passed:
            result.recommended_ticks = candidate
            return result
        if candidate >= GRID_MAX:
            break
        candidate = min(GRID_MAX, candidate + 1 if candidate < 50 else candidate + 2)
    result.reason = "unstable"
    return result


def recommend_process_count(
    measure_with_processes: Callable[[int, int], Sequence[float]],
    max_processes: int,
    *,
    blocks: int = PROBE_BLOCKS,
    tolerance: float = 0.05,
    cancelled: Callable[[], bool] = lambda: False,
    progress: Optional[Callable[[str, int], None]] = None,
) -> tuple:
    """Harvest only: the smallest process count within `tolerance` of the fastest p95."""
    results = {}
    for count in range(1, max(1, int(max_processes)) + 1):
        if cancelled():
            raise Cancelled()
        if progress is not None:
            progress("processes", count)
        results[count] = percentile(measure_with_processes(count, blocks), 0.95)
    best = min(results.values())
    chosen = min(c for c, value in results.items() if value <= best * (1 + tolerance))
    return chosen, results
