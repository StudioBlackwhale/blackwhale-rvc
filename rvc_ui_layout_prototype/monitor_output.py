"""A bounded, independent monitor of the main audio timeline.

The producer never waits on playback. Timed blocks use the main device's
reported output lead plus one user-defined offset. With no usable timestamp,
advance by frame count and skip only audio whose slot was already silent.
"""
import time
import threading
import math
from collections import deque

import numpy as np

from rvc_ui_layout_prototype.wasapi_rate import check_endpoint
from rvc_ui_layout_prototype.realtime_timing import (
    DEFAULT_MONITOR_DELAY_MS as PREFILL_MS, MAX_MONITOR_DELAY_MS, monitor_delay_ms,
)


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


EVENT_HISTORY = 64
CLOCK_SETTLE_SECONDS = 60
CLOCK_TRIM = 0.00018
RATE_WINDOW_SECONDS = 12
RATE_DEADBAND_SECONDS = 0.00045
# A shared WASAPI timestamp can wobble by one 10 ms packet.
TIMESTAMP_TOLERANCE = 0.012


def _output_lead(times, limit):
    """PortAudio streams need not share an epoch. Use only within-stream deltas."""
    if times is None:
        return None
    try:
        current = float(times.currentTime)
        lead = float(times.outputBufferDacTime) - current
        if math.isfinite(current) and current > 0 and 0 < lead <= limit:
            return lead
    except (AttributeError, TypeError, ValueError, OverflowError):
        pass
    return None


class _Handoff:
    """One reset generation. Only the converter advances the producer counters."""
    def __init__(self):
        self.queue = deque(maxlen=3)
        self.blocks = self.frames = 0
        self.next_block = self.next_frame = 0

    def push(self, samples, cue):
        self.queue.append((self.blocks, self.frames, samples, cue))
        self.blocks += 1
        self.frames += len(samples)


class MonitorOutput:
    def __init__(self, sounddevice, device, samplerate, block_frames, low_latency=False, *,
                 auto_device_rate=False, delay_ms=PREFILL_MS):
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
        self.deferred_blocks = 0          # blocks queued for the monitor callback
        self.dropped_blocks = 0
        self._read = self._write = self._count = 0
        self.samplerate = int(samplerate)
        self.low_latency = bool(low_latency)
        self._block_frames = int(block_frames)
        self._step = max(1, int(round(samplerate / 100.0)))
        self._time_limit = max(0.25, self._block_frames / self.samplerate * 2)
        self._base_capacity = max(2 * block_frames, int(samplerate * 0.25))
        reserve = int(round(self.samplerate * MAX_MONITOR_DELAY_MS / 1000))
        self._samples = np.zeros(self._base_capacity + reserve, dtype=np.float32)
        # This small window is measured in blocks, never in per-sample events.
        window = math.ceil(CLOCK_SETTLE_SECONDS * samplerate / max(self._step, block_frames))
        self._clock_levels = deque(maxlen=max(2, window))
        rate_window = math.ceil(RATE_WINDOW_SECONDS * samplerate / max(self._step, block_frames))
        self._host_errors = deque(maxlen=max(4, rate_window))
        self._set_delay(delay_ms)
        self._reset_timeline()
        self.aligned_samples = 0
        self.expired_samples = 0
        self.played_samples = 0
        self.inserted_samples = 0     # silence written because the buffer ran dry
        self.dropped_samples = 0      # expired slots and overflow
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
            self._set_delay(self.delay_ms)
            self._reset_locked()

    def _set_delay(self, value):
        self.delay_ms = monitor_delay_ms(value)
        self._prefill = int(round(self.samplerate * self.delay_ms / 1000))
        self._capacity = self._base_capacity + (0 if self.low_latency else self._prefill)

    def set_delay(self, delay_ms):
        delay_ms = monitor_delay_ms(delay_ms)
        if delay_ms == self.delay_ms:
            return
        with self._lock:
            self._set_delay(delay_ms)
            if not self.low_latency:
                self._reset_locked()

    def _reset_locked(self):
        self._replace_handoff()
        self._read = self._write = self._count = 0
        self._reset_timeline()

    def _reset_timeline(self):
        self._prefill = int(round(self.samplerate * self.delay_ms / 1000))
        self._fed = self._primed = False
        self._period = 0
        self._phase_unit = self._block_frames
        self._host_anchor = None
        self._host_only = False
        self._primary_only = False
        self._expired = 0
        self._reset_clock()

    def _reset_clock(self):
        self._clock_levels.clear()
        self._host_errors.clear()
        self._error_total = 0
        self._trim = self._fraction = 0.0
        self._timed = None

    def stats(self):
        ms = 1000.0 / self.samplerate
        return {
            "mode": "low_latency" if self.low_latency else "buffered",
            "underruns": self.underruns, "overruns": self.overruns,
            "inserted_ms": round(self.inserted_samples * ms, 1),
            "dropped_ms": round((self.dropped_samples + self.queue_dropped_samples) * ms, 1),
            "queue_dropped_ms": round(self.queue_dropped_samples * ms, 1),
            "ring_dropped_ms": round(self.dropped_samples * ms, 1),
            "delay_ms": 0 if self.low_latency else self.delay_ms,
            "aligned_ms": round(self.aligned_samples * ms, 1),
            "expired_ms": round(self.expired_samples * ms, 1),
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

    def feed(self, converted, *, started_at=None, times=None):
        pending = self._pending
        if not self.enabled or self.error:
            return
        samples = converted[:, 0] if converted.ndim == 2 else converted
        # Never takes the ring lock: the monitor callback is the only ring writer, so it
        # cannot find the lock busy and play a 10 ms gap while a block is being written
        # (measured: 5 of 6 gaps in 10 min before this). deque.append is thread-safe.
        # A copy can release the GIL. Detect eviction by sequence in the
        # consumer, not by looking at the queue size before the copy.
        cue = None
        if started_at is not None and not self.low_latency:
            lead = _output_lead(times, self._time_limit)
            try:
                started = float(started_at)
            except (ValueError, TypeError, OverflowError):
                started = math.nan
            finished = time.perf_counter()
            if math.isfinite(started) and 0 <= finished - started <= self._time_limit:
                # Use a local clock to compare callbacks across device epochs.
                deadline = started + lead if lead is not None else None
                cue = (started, None if deadline is None else max(deadline, finished),
                       deadline is not None and finished > deadline)
        pending.push(samples[-self._capacity:].copy(), cue)
        self.deferred_blocks += 1

    def _observe_period(self, frames):
        self._phase_unit = math.gcd(self._phase_unit, frames)
        self._period = max(self._period, frames)

    def _watch_clock(self, error, timed):
        """Cancel slow independent clock drift, not variation in inference time."""
        if self._timed != timed:
            self._reset_clock()
            self._timed = timed
        if timed:
            # Host phase is meaningful over many blocks. A bounded rate trim
            # corrects a difference in sample clocks without moving the delay.
            errors = self._host_errors
            if len(errors) == errors.maxlen:
                self._error_total -= errors[0]
            errors.append(error)
            self._error_total += error
            if len(errors) == errors.maxlen:
                average = self._error_total / (len(errors) * self.samplerate)
                self._trim = (max(-CLOCK_TRIM, min(CLOCK_TRIM, average / RATE_WINDOW_SECONDS))
                              if abs(average) > RATE_DEADBAND_SECONDS else 0.0)
            return
        self._clock_levels.append(error)
        needed = self._clock_levels.maxlen
        if self._period > self._step:
            needed = min(needed, 8)
        if len(self._clock_levels) < needed:
            return
        # Without clocks a phase beat can look exactly like a drift of up to
        # period - gcd(period, block). Require a persistent error beyond it.
        span = self._period - self._phase_unit
        margin = self._step // 5 + span
        low, high = min(self._clock_levels), max(self._clock_levels)
        self._trim = 0.0
        if high - low <= max(3 * self._step, self._period + self._step):
            if span:
                drift = self._step // 10
                faster = high > span + drift
                slower = low < -span - drift
                if faster != slower:
                    self._trim = CLOCK_TRIM if faster else -CLOCK_TRIM
            elif low > margin or high < -margin:
                self._trim = CLOCK_TRIM if low > 0 else -CLOCK_TRIM

    def _align(self, samples, cue, times):
        target = host_elapsed = None
        main_late = False
        if cue is not None:
            started, due, main_late = cue
            now = time.perf_counter()
            host_elapsed = (now - started) * self.samplerate
            lead = _output_lead(times, self._time_limit)
            if not self._primed:
                self._primary_only = due is not None and lead is None
            if self._primary_only:
                # Schedule the monitor callback against the known main output.
                # Its own device delay remains unknown. Never subtract a delay
                # midstream just because the driver started reporting one.
                lead = 0.0
            if not self._host_only and due is not None and lead is not None:
                target = self._prefill + round((due - (now + lead)) * self.samplerate)
                if target > self._capacity - len(samples):
                    target = None  # inconsistent clocks, retain frame-count cadence
        if not self._primed:
            self._primed = True
            if target is None and self.delay_ms >= PREFILL_MS:
                # Preserve the device minimum on slow, timestamp-less drivers.
                # Choose it once per start and never increase it during playback.
                minimum = min(self._capacity // 2, self._period + self._step * 3 // 2)
                self._prefill = max(self._prefill, minimum)
            start = self._prefill if target is None else max(0, target)
            # Never change the origin mid-stream just because a driver
            # starts returning timestamps after the first block.
            self._host_only = target is None
            self._host_anchor = None if host_elapsed is None else start + host_elapsed
            if start:
                self.prefilled_samples += start
                self._write_ring(np.zeros(start, dtype=np.float32))
            return samples

        if target is not None:
            # A main-device stall changes its presentation time. Mirror that
            # gap, keeping the offset fixed. Never spend the user offset to
            # conceal it, or cut a later quiet passage to compensate.
            delta = target - self._count
            if self._expired or (main_late and delta > TIMESTAMP_TOLERANCE * self.samplerate):
                self._expired = min(self._expired, max(0, -delta))
                if delta > 0:
                    self._host_anchor = target + host_elapsed
                    self.aligned_samples += delta
                    self._write_ring(np.zeros(delta, dtype=np.float32))
                self._reset_clock()
            else:
                self._watch_clock(delta, True)
        elif host_elapsed is not None:
            # A driver without DAC time can still keep its rate. Use the
            # primary callback start, not the variable completion time. The
            # initial phase is local and makes no claim about speaker time.
            if self._host_anchor is None:
                self._host_anchor = self._count + host_elapsed
            self._watch_clock(round(self._host_anchor - host_elapsed) - self._count + self._expired, True)
        elif not self._expired:
            self._watch_clock(self._prefill - self._count, False)
        if self._expired:
            skip = min(self._expired, len(samples))
            self._expired -= skip
            self.expired_samples += skip
            self.dropped_samples += skip
            self._event("expired", skip)
            return samples[skip:]
        return samples

    def _append_samples(self, samples, cue, times):
        self._fed = True
        if not self.low_latency:
            samples = self._align(samples, cue, times)
        if len(samples):
            self._write_ring(samples)

    def _write_ring(self, samples):
        samples = samples[-self._capacity:]
        count = len(samples)
        excess = max(0, self._count + count - self._capacity)
        if excess:
            self.overruns += 1
            if not self.low_latency:
                self._reset_clock()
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

    def _record_eviction(self, pending, block, start):
        if block != pending.next_block:
            self.dropped_blocks += block - pending.next_block
            lost = start - pending.next_frame
            self.queue_dropped_samples += lost
            self._event("queue_overflow", lost)
            self._expired = max(0, self._expired - lost)
            self._reset_clock()

    def _replace_handoff(self):
        pending, self._pending = self._pending, _Handoff()
        # Count genuine evictions before a reset, but not deliberately flushed audio.
        if pending.queue:
            block, start, _, _ = pending.queue[0]
            self._record_eviction(pending, block, start)

    def _drain_pending(self, times):
        pending = self._pending
        for _ in range(pending.queue.maxlen):
            try:
                block, start, samples, cue = pending.queue.popleft()
            except IndexError:
                break
            self._record_eviction(pending, block, start)
            pending.next_block, pending.next_frame = block + 1, start + len(samples)
            self._append_samples(samples, cue, times)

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
        outdata.fill(0)
        if not self.enabled:
            return
        if status and getattr(status, "output_underflow", False):
            self.device_underflows += 1
        if not self._lock.acquire(blocking=False):
            # The control thread is resetting this generation. deque.append is
            # thread-safe, so the event is recorded without the ring lock.
            self.lock_misses += 1
            if self._fed:
                self.events.append(("lock_miss", round(self.played_samples / self.samplerate, 2),
                                    round(1000.0 * frames / self.samplerate, 1)))
            return
        try:
            if not self.low_latency and frames != self._period:
                self._observe_period(frames)
            self._drain_pending(times)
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
            volume = normalize_monitor_volume(self.volume)
            outdata[:count] *= volume
            if volume > 1.0:
                np.clip(outdata[:count], -1.0, 1.0, out=outdata[:count])
            self._skip(count - adjust)
            self.played_samples += frames
            if count < frames and self._fed:
                if not self.low_latency and self._primed:
                    self._expired += frames - count
                    # Re-anchor after a prolonged stop rather than retaining
                    # an unbounded debt against a restarted source.
                    if self._expired >= self._base_capacity:
                        self._primed = False
                        self._expired = 0
                        self._reset_clock()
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
