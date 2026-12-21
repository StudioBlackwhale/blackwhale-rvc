"""A bounded tap of converted audio. Never owns or calls an inference model.

Blocks are queued by the converter and written into the ring only by the
monitor callback. Buffered mode (default) keeps a small cushion so a slightly
late block does not reach the listener as a gap, and catches up again when gaps
have pushed the monitor later than that cushion. Low-latency mode has no
cushion and no catch-up.
"""

import threading
import math
from collections import deque

import numpy as np

from rvc_ui_layout_prototype.wasapi_rate import check_endpoint


MONITOR_DB_RANGE = (-30, 30)
MONITOR_MAX_VOLUME = 10.0 ** (MONITOR_DB_RANGE[1] / 20.0)


def normalize_monitor_volume(value):
    """Linear monitor gain (stored as "monitor_volume"; 1.0 = unchanged, up to +30 dB)."""
    try:
        value = float(value)
        return max(0.0, min(MONITOR_MAX_VOLUME, value)) if math.isfinite(value) else 1.0
    except (TypeError, ValueError, OverflowError):
        return 1.0


def monitor_db_to_volume(db):
    return 10.0 ** (float(db) / 20.0)


def monitor_volume_to_db(value):
    """Saved linear gain -> whole dB for the slider (silence and below range -> -30 dB)."""
    volume = normalize_monitor_volume(value)
    if volume <= 0.0:
        return MONITOR_DB_RANGE[0]
    return int(max(MONITOR_DB_RANGE[0], min(MONITOR_DB_RANGE[1], round(20.0 * math.log10(volume)))))


PREFILL_MS = 50.0          # cushion kept in the buffer just before each new block
CATCH_UP_SLACK_MS = 10.0   # catch up only when the cushion is this much larger
TROUGH_HISTORY = 8         # minimum blocks before reducing a large backlog
TROUGH_SECONDS = 5.0       # observe short blocks for the same time as 650 ms blocks
QUIET_DBFS = -50.0         # drop catch-up audio only from quiet 10 ms steps ...
FORCE_AFTER_S = 10.0       # ... unless no quiet step came for this long
CROSSFADE_MS = 5.0
EVENT_HISTORY = 64
JITTER_HOLD_SECONDS = 120   # repeated starvation: hold until the jitter subsides
JITTER_HOLD_MS = 60.0       # cap on additional headroom; never prefilled
CLOCK_SETTLE_SECONDS = 60      # 100 ppm takes 50 s to move half a 10 ms callback
CLOCK_TRIM = 0.00018           # maximum gentle rate correction, monitor only


class _Handoff:
    """One reset generation. Only the converter advances the producer counters."""
    def __init__(self):
        self.queue = deque(maxlen=3)
        self.blocks = self.frames = 0
        self.next_block = self.next_frame = 0

    def push(self, samples):
        self.queue.append((self.blocks, self.frames, samples))
        self.blocks += 1
        self.frames += len(samples)


class MonitorOutput:
    def __init__(self, sounddevice, device, samplerate, block_frames, low_latency=False, *, auto_device_rate=False):
        self.sd = sounddevice
        self.device = device
        self.stream = None
        self.enabled = False
        self.volume = 1.0
        self.error = None
        self.overruns = 0
        self.underruns = 0
        self.device_underflows = 0
        self._lock = threading.Lock()
        # Bounded handoff from the converter thread: it only appends here (thread-safe
        # in CPython); the monitor callback drains it into the ring. The ring lock
        # now only guards resets (enable/disable, mode switch) against the callback.
        self._pending = _Handoff()
        self.queue_dropped_samples = 0
        self.clock_samples = 0
        self._jitter_margin = 0
        self.deferred_blocks = 0          # blocks queued for the monitor callback
        self.dropped_blocks = 0
        self._read = self._write = self._count = 0
        self.samplerate = int(samplerate)
        self.low_latency = bool(low_latency)
        self._hold_frames = min(int(samplerate * JITTER_HOLD_MS / 1000), block_frames // 3)
        self._hold_time = self.samplerate * JITTER_HOLD_SECONDS
        self._reset_jitter_hold()
        self._base_prefill = int(round(samplerate * PREFILL_MS / 1000.0))
        self._prefill = self._base_prefill
        self._block_frames = int(block_frames)
        self._period = 0
        self._phase_unit = self._block_frames
        self._slack = int(round(samplerate * CATCH_UP_SLACK_MS / 1000.0))
        self._step = max(1, int(round(samplerate / 100.0)))
        self._fade = max(1, int(round(samplerate * CROSSFADE_MS / 1000.0)))
        self._quiet = 10.0 ** (QUIET_DBFS / 20.0)
        self._force_after = int(samplerate * FORCE_AFTER_S)
        self._primed = False
        self._fed = False             # nothing to play before the first block: not a gap
        # Eight 300 ms blocks span just 2.4 s. A temporary lull in jitter
        # must not spend the cushion before the next delayed block arrives.
        history = max(TROUGH_HISTORY, math.ceil(TROUGH_SECONDS * samplerate / max(self._step, block_frames)))
        self._troughs = deque(maxlen=history)
        # See a full spread of callback phases before treating a shallow
        # trough as drift. A non-divisible block/period can mimic a low ring.
        self._clock_levels = deque(maxlen=math.ceil(CLOCK_SETTLE_SECONDS * samplerate / max(self._step, block_frames)))
        self._reset_clock()
        self._base_capacity = max(2 * block_frames, int(samplerate * 0.25))
        # Room for retained audio only, not additional startup silence.
        reserve = self._prefill if history > TROUGH_HISTORY else 0
        self._samples = np.zeros(self._base_capacity + reserve, dtype=np.float32)
        self._capacity = self._base_capacity if self.low_latency else len(self._samples)
        self._drop_pending = 0
        self._drop_waited = 0
        self._xfade = None            # samples that would have played before a jump
        self.played_samples = 0
        self.inserted_samples = 0     # silence written because the buffer ran dry
        self.dropped_samples = 0      # catch-up and overflow discards
        self.prefilled_samples = 0
        self.lock_misses = 0
        self.events = deque(maxlen=EVENT_HISTORY)   # (kind, seconds played, ms)
        info = sounddevice.query_devices(device, "output")
        channels = min(2, int(info["max_output_channels"]))
        # The monitor is a separate shared output and may use another host.
        try:
            extra = check_endpoint(sounddevice, "output", device, channels, samplerate,
                                   allow_conversion=auto_device_rate)
        except Exception as exc:
            raise RuntimeError("モニタデバイスは {} Hz に対応していません。".format(int(samplerate))) from exc
        try:
            self.stream = sounddevice.OutputStream(
                device=device, samplerate=samplerate, channels=channels,
                dtype="float32", blocksize=0, callback=self._callback, extra_settings=extra,
            )
            self.stream.start()
        except Exception as exc:
            self.close()
            from rvc_ui_layout_prototype.error_text import audio_error_text
            raise RuntimeError(audio_error_text(exc)) from exc

    def set_enabled(self, enabled):
        if bool(enabled) == self.enabled:
            return
        with self._lock:
            self.enabled = bool(enabled)
            self._reset_locked()

    def set_low_latency(self, low_latency):
        """Switching modes restarts the buffer (one short gap) so neither mode inherits the other's delay."""
        low_latency = bool(low_latency)
        if low_latency == self.low_latency:
            return
        with self._lock:
            self.low_latency = low_latency
            self._capacity = self._base_capacity if low_latency else len(self._samples)
            self._reset_locked()

    def _reset_locked(self):
        self._replace_handoff()
        self._read = self._write = self._count = 0
        self._primed = False
        self._fed = False
        self._period = 0
        self._phase_unit = self._block_frames
        self._prefill = self._base_prefill
        self._reset_jitter_hold()
        self._reset_catch_up()
        self._xfade = None

    def _reset_jitter_hold(self):
        self._gap_open = False
        self._previous_gap = None
        self._hold_until = 0
        self._hold_stable = 0

    def _note_gap(self):
        # Count gaps between blocks, not consecutive empty device callbacks.
        if self._gap_open:
            return
        self._gap_open = True
        self._hold_stable = 0
        if self._previous_gap is not None and self.played_samples - self._previous_gap <= self._hold_time:
            self._hold_until = self.played_samples + self._hold_time
        self._previous_gap = self.played_samples

    def _reset_catch_up(self):
        self._troughs.clear()
        self._drop_pending = self._drop_waited = 0
        self._jitter_margin = 0
        self._reset_clock()

    def _reset_clock(self):
        self._clock_levels.clear()
        self._stable_frames = 0
        self._trim = self._fraction = 0.0

    def stats(self):
        ms = 1000.0 / self.samplerate
        return {
            "mode": "low_latency" if self.low_latency else "buffered",
            "underruns": self.underruns, "overruns": self.overruns,
            "inserted_ms": round(self.inserted_samples * ms, 1),
            "dropped_ms": round((self.dropped_samples + self.queue_dropped_samples) * ms, 1),
            "queue_dropped_ms": round(self.queue_dropped_samples * ms, 1),
            "ring_dropped_ms": round(self.dropped_samples * ms, 1),
            "clock_adjustment_ms": round(self.clock_samples * ms, 2),
            "prefilled_ms": round(self.prefilled_samples * ms, 1),
            "buffered_ms": round(self._count * ms, 1),
            "deferred_blocks": self.deferred_blocks, "dropped_blocks": self.dropped_blocks,
            "lock_misses": self.lock_misses,
            "device_underflows": self.device_underflows,
        }

    def take_events(self):
        events = []
        while True:
            try:
                events.append(self.events.popleft())
            except IndexError:
                return events

    def _event(self, kind, samples):
        self.events.append((kind, round(self.played_samples / self.samplerate, 2),
                            round(1000.0 * samples / self.samplerate, 1)))

    def feed(self, converted):
        pending = self._pending
        if not self.enabled or self.error:
            return
        samples = converted[:, 0] if converted.ndim == 2 else converted
        # Never takes the ring lock: the monitor callback is the only ring writer, so it
        # cannot find the lock busy and play a 10 ms gap while a block is being written
        # (measured: 5 of 6 gaps in 10 min before this). deque.append is thread-safe.
        # A copy can release the GIL. Detect eviction by sequence in the
        # consumer, not by looking at the queue size before the copy.
        pending.push(samples[-self._capacity:].copy())
        self.deferred_blocks += 1

    def _append_samples(self, samples):
        self._fed = True
        if not self.low_latency:
            self._gap_open = False
            if not self._primed:
                self._primed = True
                cushion = np.zeros(self._prefill, dtype=np.float32)
                self.prefilled_samples += len(cushion)
                self._write_ring(cushion)
            else:
                self._watch_trough()
            self._stable_frames += len(samples)
        self._write_ring(samples)

    def _observe_period(self, frames):
        # A block may wait up to one device callback before the ring sees it.
        # Retain the largest period for variable-sized callback sequences.
        self._phase_unit = math.gcd(self._phase_unit, frames)
        self._period = max(self._period, frames)
        if not self._primed:
            # Only long device callbacks (>35 ms) need extra startup headroom.
            # A full period plus 15 ms leaves room for drift during settling.
            minimum = min(self._capacity // 2, self._period + self._step * 3 // 2)
            self._prefill = max(self._base_prefill, minimum)

    def _watch_trough(self):
        """Level just before a block lands = the smallest cushion of that cycle."""
        # A quiet few blocks between two late conversions must not trigger
        # a cut that spends the buffer just earned during the previous gap.
        # Retain only existing audio; do not insert more startup silence.
        reserve = 0
        if self.played_samples < self._hold_until:
            reserve = self._hold_frames
            if self._count < self._prefill:
                self._hold_until = self.played_samples + self._hold_time
        if self._drop_pending:
            # A quiet interval can take seconds to arrive. A late block may
            # already have consumed part or all of the excess measured earlier.
            self._drop_pending = min(self._drop_pending, max(0, self._count - self._prefill - reserve))
            if self._drop_pending < self._step:
                self._reset_catch_up()
            return
        # A dry ring ends the previous observation, even if a new block
        # arrived exactly in time to prevent inserting silence.
        if not self._count and self._troughs.maxlen > TROUGH_HISTORY:
            self._reset_catch_up()
            return
        self._troughs.append(self._count)
        self._clock_levels.append(self._count)
        if len(self._troughs) < TROUGH_HISTORY:
            return
        low, high = min(self._troughs), max(self._troughs)
        # A phase offset alone can look like up to a period of extra audio.
        # The existing slack already accounts for one 10 ms step.
        excess = low - self._prefill - max(0, self._period - self._step)
        # Independent endpoint clocks can slowly erode the initial cushion
        # or build up a backlog. Correct steady, small offsets in either
        # direction. Defer stalls, bursts and large delays to normal recovery.
        self._trim = 0.0
        if (self._stable_frames >= self.samplerate * CLOCK_SETTLE_SECONDS
                and high - low <= max(3 * self._step, self._period + self._step)
                and excess <= max(2 * self._slack, self._period + self._slack)):
            if self._period > self._step:
                # Arrival and playback counts differ by multiples of their
                # greatest common divisor. A phase shift alone can therefore
                # move a trough up or down by period - gcd, without any drift.
                span = self._period - self._phase_unit
                deadband = self._slack // 5
                levels = self._clock_levels if span else self._troughs
                drained = min(levels) < self._prefill - span - deadband
                growing = max(levels) > self._prefill + span + deadband
                if drained or growing:
                    if drained != growing:
                        self._trim = CLOCK_TRIM if drained else -CLOCK_TRIM
                    return
            elif max(self._clock_levels) < self._prefill - self._slack // 5:
                self._trim = CLOCK_TRIM
            elif excess > self._slack // 5:
                self._trim = -CLOCK_TRIM
                return
        if reserve:
            # A quiet arrival history for a full window plus ten seconds can
            # release the hold early. Preserve the regular quiet-cut policy.
            if len(self._troughs) == self._troughs.maxlen and high - low <= self._period + self._slack:
                self._hold_stable += self._block_frames
                if self._hold_stable >= 10 * self.samplerate:
                    self._hold_until = reserve = 0
            else:
                self._hold_stable = 0
        excess -= reserve
        if len(self._troughs) < self._troughs.maxlen:
            # Recover large delays early, retaining at most one extra cushion
            # above the usual target until the longer observation completes.
            excess -= self._prefill
        else:
            # Keep the jitter observed during a partial cut through the
            # second cut, up to one step. It can clear after another window.
            excess -= self._jitter_margin
            self._jitter_margin = 0
        if excess > self._slack:
            if len(self._troughs) < self._troughs.maxlen:
                self._jitter_margin = min(self._step, high - low)
            self._reset_clock()
            self._drop_pending = int(excess)
            self._drop_waited = 0
            self._troughs.clear()

    def _write_ring(self, samples):
        samples = samples[-self._capacity:]
        count = len(samples)
        excess = max(0, self._count + count - self._capacity)
        if excess:
            self.overruns += 1
            if not self.low_latency:
                self._reset_catch_up()
                self._remember_jump()
            self._read = (self._read + excess) % self._capacity
            self._count -= excess
            self.dropped_samples += excess
            self._event("overflow", excess)
        first = min(count, self._capacity - self._write)
        self._samples[self._write:self._write + first] = samples[:first]
        self._samples[:count - first] = samples[first:]
        self._write = (self._write + count) % self._capacity
        self._count += count

    def _peek(self, offset, count):
        count = max(0, min(count, self._count - offset))
        start = (self._read + offset) % self._capacity
        first = min(count, self._capacity - start)
        return np.concatenate((self._samples[start:start + first], self._samples[:count - first]))

    def _skip(self, count):
        self._read = (self._read + count) % self._capacity
        self._count -= count

    def _remember_jump(self):
        """Keep what would have played next, to cross-fade into the audio after a jump."""
        if self._xfade is None:
            tail = self._peek(0, self._fade)
            self._xfade = tail if len(tail) else None

    def _catch_up(self, frames):
        """Drop scheduled excess delay: quiet 10 ms steps first, a cross-faded cut if none come."""
        limit = min(self._drop_pending, self._count - frames)
        dropped = 0
        while dropped + self._step <= limit:
            chunk = self._peek(0, self._step)
            if len(chunk) < self._step or float(np.max(np.abs(chunk))) >= self._quiet:
                break
            self._skip(self._step)
            dropped += self._step
        if not dropped and self._drop_waited >= self._force_after and limit >= self._step:
            self._remember_jump()
            self._skip(self._step)
            dropped = self._step
        if dropped:
            self._drop_pending -= dropped
            self.dropped_samples += dropped
            self._event("catch_up", dropped)
            if self._drop_pending < self._step:
                self._drop_pending = 0
            self._drop_waited = 0
        else:
            self._drop_waited += frames

    def _record_eviction(self, pending, block, start):
        if block != pending.next_block:
            self.dropped_blocks += block - pending.next_block
            lost = start - pending.next_frame
            self.queue_dropped_samples += lost
            self._event("queue_overflow", lost)
            self._reset_catch_up()

    def _replace_handoff(self):
        pending, self._pending = self._pending, _Handoff()
        # Count genuine evictions before a reset, but not deliberately flushed audio.
        if pending.queue:
            block, start, _ = pending.queue[0]
            self._record_eviction(pending, block, start)

    def _drain_pending(self):
        pending = self._pending
        for _ in range(pending.queue.maxlen):
            try:
                block, start, samples = pending.queue.popleft()
            except IndexError:
                break
            self._record_eviction(pending, block, start)
            pending.next_block, pending.next_frame = block + 1, start + len(samples)
            self._append_samples(samples)

    def _clock_adjustment(self, frames):
        if not self._trim or frames < 2 or self._count < frames + 1:
            return 0
        # Spread occasional single-frame corrections across a callback.
        wanted = self._fraction + self._trim * frames
        adjust = int(wanted)
        self._fraction = wanted - adjust
        if frames - adjust > self._count:
            return 0
        self.clock_samples += adjust
        return adjust

    def _callback(self, outdata, frames, times, status):
        del times
        outdata.fill(0)
        if not self.enabled:
            return
        if status and getattr(status, "output_underflow", False):
            self.device_underflows += 1
        if not self._lock.acquire(blocking=False):
            # This period plays silence; catch-up recovers the delay. deque.append is
            # thread-safe, so the event is recorded without the ring lock.
            self.lock_misses += 1
            if self._fed:
                self.events.append(("lock_miss", round(self.played_samples / self.samplerate, 2),
                                    round(1000.0 * frames / self.samplerate, 1)))
            return
        try:
            if not self.low_latency and frames != self._period:
                self._observe_period(frames)
            self._drain_pending()
            if self._drop_pending and not self.low_latency:
                self._catch_up(frames)
            adjust = self._clock_adjustment(frames) if not self.low_latency else 0
            count = min(frames, self._count)
            if adjust:
                source = self._peek(0, frames - adjust)
                pos = np.linspace(0, len(source) - 1, frames)
                outdata[:] = np.interp(pos, np.arange(len(source)), source)[:, None]
            else:
                first = min(count, self._capacity - self._read)
                outdata[:first] = self._samples[self._read:self._read + first, None]
                outdata[first:count] = self._samples[:count - first, None]
            if self._xfade is not None and count:
                n = min(len(self._xfade), count)
                ramp = np.linspace(0.0, 1.0, n, endpoint=False, dtype=np.float32)
                outdata[:n, :] = (self._xfade[:n, None] * (1.0 - ramp[:, None])
                                  + outdata[:n, :] * ramp[:, None])
                self._xfade = None
            volume = normalize_monitor_volume(self.volume)
            outdata[:count] *= volume
            if volume > 1.0:
                np.clip(outdata[:count], -1.0, 1.0, out=outdata[:count])
            self._skip(count - adjust)
            self.played_samples += frames
            if count < frames and self._fed:
                if not self.low_latency:
                    self._note_gap()
                    self._reset_catch_up()
                self.underruns += 1
                self.inserted_samples += frames - count
                self._event("underrun", frames - count)
        except Exception as exc:
            outdata.fill(0)
            self.error = str(exc)
        finally:
            self._lock.release()

    def close(self):
        self.enabled = False
        with self._lock:
            self._replace_handoff()
        stream, self.stream = self.stream, None
        if stream is not None:
            try:
                stream.abort()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass
