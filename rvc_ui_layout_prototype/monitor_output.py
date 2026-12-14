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
TROUGH_HISTORY = 8         # blocks (about 5 s with 650 ms blocks)
QUIET_DBFS = -50.0         # drop catch-up audio only from quiet 10 ms steps ...
FORCE_AFTER_S = 10.0       # ... unless no quiet step came for this long
CROSSFADE_MS = 5.0
EVENT_HISTORY = 64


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
        self._lock = threading.Lock()
        # Bounded handoff from the converter thread: it only appends here (thread-safe
        # in CPython); the monitor callback drains it into the ring. The ring lock
        # now only guards resets (enable/disable, mode switch) against the callback.
        self._pending = deque(maxlen=3)
        self._epoch = 0
        self.deferred_blocks = 0          # blocks queued for the monitor callback
        self.dropped_blocks = 0
        self._capacity = max(2 * block_frames, int(samplerate * 0.25))
        self._samples = np.zeros(self._capacity, dtype=np.float32)
        self._read = self._write = self._count = 0
        self.samplerate = int(samplerate)
        self.low_latency = bool(low_latency)
        self._prefill = int(round(samplerate * PREFILL_MS / 1000.0))
        self._slack = int(round(samplerate * CATCH_UP_SLACK_MS / 1000.0))
        self._step = max(1, int(round(samplerate / 100.0)))
        self._fade = max(1, int(round(samplerate * CROSSFADE_MS / 1000.0)))
        self._quiet = 10.0 ** (QUIET_DBFS / 20.0)
        self._force_after = int(samplerate * FORCE_AFTER_S)
        self._primed = False
        self._fed = False             # nothing to play before the first block: not a gap
        self._troughs = deque(maxlen=TROUGH_HISTORY)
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
            self._reset_locked()

    def _reset_locked(self):
        self._epoch += 1
        self._read = self._write = self._count = 0
        self._pending.clear()
        self._primed = False
        self._fed = False
        self._troughs.clear()
        self._drop_pending = self._drop_waited = 0
        self._xfade = None

    def stats(self):
        ms = 1000.0 / self.samplerate
        return {
            "mode": "low_latency" if self.low_latency else "buffered",
            "underruns": self.underruns, "overruns": self.overruns,
            "inserted_ms": round(self.inserted_samples * ms, 1),
            "dropped_ms": round(self.dropped_samples * ms, 1),
            "prefilled_ms": round(self.prefilled_samples * ms, 1),
            "buffered_ms": round(self._count * ms, 1),
            "deferred_blocks": self.deferred_blocks, "dropped_blocks": self.dropped_blocks,
            "lock_misses": self.lock_misses,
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
        epoch = self._epoch
        if not self.enabled or self.error:
            return
        samples = converted[:, 0] if converted.ndim == 2 else converted
        # Never takes the ring lock: the monitor callback is the only ring writer, so it
        # cannot find the lock busy and play a 10 ms gap while a block is being written
        # (measured: 5 of 6 gaps in 10 min before this). deque.append is thread-safe.
        if len(self._pending) == self._pending.maxlen:
            self.dropped_blocks += 1
        self._pending.append((epoch, samples[-self._capacity:].copy()))
        self.deferred_blocks += 1

    def _append_samples(self, samples):
        self._fed = True
        if not self.low_latency:
            if not self._primed:
                self._primed = True
                cushion = np.zeros(self._prefill, dtype=np.float32)
                self.prefilled_samples += len(cushion)
                self._write_ring(cushion)
            else:
                self._watch_trough()
        self._write_ring(samples)

    def _watch_trough(self):
        """Level just before a block lands = the smallest cushion of that cycle."""
        self._troughs.append(self._count)
        if self._drop_pending or len(self._troughs) < self._troughs.maxlen:
            return
        excess = min(self._troughs) - self._prefill
        if excess > self._slack:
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

    def _drain_pending(self):
        for _ in range(self._pending.maxlen):
            try:
                epoch, samples = self._pending.popleft()
            except IndexError:
                break
            if epoch == self._epoch:
                self._append_samples(samples)

    def _callback(self, outdata, frames, times, status):
        del times, status
        outdata.fill(0)
        if not self.enabled:
            return
        if not self._lock.acquire(blocking=False):
            # This period plays silence; catch-up recovers the delay. deque.append is
            # thread-safe, so the event is recorded without the ring lock.
            self.lock_misses += 1
            if self._fed:
                self.events.append(("lock_miss", round(self.played_samples / self.samplerate, 2),
                                    round(1000.0 * frames / self.samplerate, 1)))
            return
        try:
            self._drain_pending()
            if self._drop_pending and not self.low_latency:
                self._catch_up(frames)
            count = min(frames, self._count)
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
            self._read = (self._read + count) % self._capacity
            self._count -= count
            self.played_samples += frames
            if count < frames and self._fed:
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
        self._epoch += 1
        self._pending.clear()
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
