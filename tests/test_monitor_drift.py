"""Deterministic fake endpoints. No hardware, model loading, or real-time waits."""
import unittest

import numpy as np

from rvc_ui_layout_prototype.monitor_output import MonitorOutput


class _NullStream:
    def start(self):
        pass

    def abort(self):
        pass

    def close(self):
        pass


class _Device:
    def query_devices(self, *args):
        return {"max_output_channels": 2}

    def check_output_settings(self, **kw):
        pass

    def OutputStream(self, **kw):
        return _NullStream()


def _run(cls, rate, block_ms, seconds, ppm=0, late=None, low=False, callback=None, phase=0):
    frames = rate * block_ms // 1000
    period = callback or rate // 100
    m = cls(_Device(), 1, rate, frames, low_latency=low)
    m.set_enabled(True)
    block = np.full(frames, 0.2, np.float32)
    if late:
        block[-rate * 8 // 100:] = 0
    out = np.empty((period, 2), np.float32)
    clock = 0
    for i in range(int(seconds * 1000 // block_ms) + 1):
        arrival = i * frames * (1000000 + ppm) + (late or {}).get(i, 0) * rate * 1000 - phase * 1000000
        while clock * 1000000 < arrival:
            m._callback(out, period, None, None)
            clock += period
        if i < int(seconds * 1000 // block_ms):
            m.feed(block)
    m.close()
    if m.error:
        raise AssertionError(m.error)
    return m


class MonitorDriftTests(unittest.TestCase):
    def test_drift_on_independent_endpoints(self):
        for ppm in (-100, 0, 100):
            with self.subTest(ppm=ppm):
                m = _run(MonitorOutput, 48000, 300, 900, ppm)
                self.assertEqual((m.inserted_samples, m.dropped_samples, m.dropped_blocks), (0, 0, 0))
                # At most one 10 ms callback plus the 2 ms control deadband.
                self.assertLessEqual(abs(m.stats()["buffered_ms"] - 50), 12)
                self.assertEqual(np.sign(m.clock_samples), np.sign(ppm))
                self.assertEqual(3000 * 14400 + m.prefilled_samples + m.clock_samples,
                                 m.played_samples + m._count)

    def test_no_trim_on_stable_unaligned_periods(self):
        for rate, block_ms, callback in ((44100, 650, 512), (48000, 650, 1024)):
            with self.subTest(rate=rate):
                m = _run(MonitorOutput, rate, block_ms, 180, callback=callback)
                self.assertEqual(m.clock_samples, 0)
                self.assertEqual((m.inserted_samples, m.dropped_samples), (0, 0))

    def test_slow_device_callback_phase_is_not_drift(self):
        # 650 ms at 44.1 kHz is seven frames short of 14 x 2048.
        # The apparent low point drifts for minutes even with identical clocks.
        for offset in (0, 1024, 1945):
            with self.subTest(offset=offset):
                m = _run(MonitorOutput, 44100, 650, 450, callback=2048, phase=offset)
                self.assertEqual((m.clock_samples, m.inserted_samples, m.dropped_samples), (0, 0, 0))

    def test_large_period_drift_and_frame_accounting(self):
        for rate, period in ((44100, 2048), (48000, 1200)):
            for ppm in (-100, 100):
                with self.subTest(rate=rate, period=period, ppm=ppm):
                    m = _run(MonitorOutput, rate, 300, 600, ppm, callback=period)
                    self.assertEqual((m.inserted_samples, m.dropped_samples, m.dropped_blocks), (0, 0, 0))
                    self.assertEqual(np.sign(m.clock_samples), np.sign(ppm))
                    self.assertEqual(600 * rate + m.prefilled_samples + m.clock_samples,
                                     m.played_samples + m._count)

    def test_large_period_cushion_is_local_to_one_buffered_session(self):
        m = MonitorOutput(_Device(), 1, 48000, 14400)
        self.addCleanup(m.close)
        m.set_enabled(True)
        block = np.full(14400, .2, np.float32)
        out = np.empty((2048, 2), np.float32)
        m.feed(block)
        m._callback(out, 2048, None, None)
        self.assertEqual(m.prefilled_samples, 2048 + 720)
        np.testing.assert_array_equal(out, 0)
        m.set_low_latency(True)
        m.feed(block)
        m._callback(out, 2048, None, None)
        np.testing.assert_array_equal(out[:, 0], block[:2048])
        m.set_low_latency(False)
        m.feed(block)
        m._callback(out[:480], 480, None, None)
        self.assertEqual(m.prefilled_samples, 2048 + 720 + 2400)

    def test_repeated_stalls_keep_only_earned_headroom_then_release_it(self):
        # The last 110 ms delay lands after the old ~5 s catch-up window.
        # Spending the extra 60 ms before then would cause a third gap.
        pattern = {2: 80, 4: 110, 25: 110}
        for rate in (48000, 192000):
            with self.subTest(rate=rate):
                burst = _run(MonitorOutput, rate, 300, 9, late=pattern)
                self.assertEqual(burst.stats()['prefilled_ms'], 50)
                self.assertEqual(burst.stats()['inserted_ms'], 60)
                self.assertEqual(burst.stats()['buffered_ms'], 110)
                self.assertEqual(burst.stats()['dropped_ms'], 0)
                settled = _run(MonitorOutput, rate, 300, 24, late=pattern)
                self.assertEqual(settled.stats()['inserted_ms'], 60)
                self.assertEqual(settled.stats()['dropped_ms'], 60)
                self.assertEqual(settled.stats()['buffered_ms'], 50)

    def test_one_long_gap_is_not_multiple_stalls(self):
        m = _run(MonitorOutput, 48000, 300, 9, late={2: 160})
        self.assertGreater(m.underruns, 1)
        self.assertEqual(m.stats()['inserted_ms'], 110)
        self.assertEqual(m.stats()['buffered_ms'], 50)

    def test_monitor_jitter_hold_does_not_survive_a_reset(self):
        m = _run(MonitorOutput, 48000, 300, 6, late={2: 80, 4: 110})
        self.assertGreater(m._hold_until, m.played_samples)
        m.set_low_latency(True)
        self.assertEqual(m._hold_until, 0)
        self.assertIsNone(m._previous_gap)
        self.assertEqual(m._hold_stable, 0)
        m.set_low_latency(False)
        self.assertEqual(m._hold_until, 0)
        low = _run(MonitorOutput, 48000, 300, 6, late={2: 80, 4: 110}, low=True)
        self.assertEqual(low.stats()['prefilled_ms'], 0)
        self.assertEqual(low.stats()['inserted_ms'], 110)
        self.assertEqual(low.stats()['dropped_ms'], 0)
        self.assertEqual(low._hold_until, 0)

    def test_two_stage_cut_keeps_jitter_margin(self):
        m = _run(MonitorOutput, 48000, 300, 9, late={2: 160, 4: 10, 28: 130})
        self.assertLessEqual(m.stats()["inserted_ms"], 180)
        self.assertLessEqual(m.stats()["dropped_ms"], 100)
        self.assertEqual(m.clock_samples, 0)

    def test_true_eviction_separates_queue_and_ring(self):
        m = MonitorOutput(_Device(), 1, 48000, 14400)
        m.set_enabled(True)
        block = np.ones(14400, np.float32)
        for _ in range(4):
            m.feed(block)
        m._callback(np.empty((480, 2), np.float32), 480, None, None)
        self.assertEqual(m.dropped_blocks, 1)
        stats = m.stats()
        self.assertEqual(stats["queue_dropped_ms"], 300)
        self.assertEqual(stats["ring_dropped_ms"], 300)
        self.assertEqual(stats["dropped_ms"], 600)
        self.assertEqual([x[0] for x in m.take_events()], ["queue_overflow", "overflow"])

    def test_callback_during_copy_is_not_eviction(self):
        m = MonitorOutput(_Device(), 1, 48000, 14400)
        m.set_enabled(True)
        buf = np.empty((480, 2), np.float32)

        class Interleaved(np.ndarray):
            def copy(self):
                m._callback(buf, 480, None, None)
                return np.array(self)

        block = np.ones(14400, np.float32)
        for _ in range(3):
            m.feed(block)
        m.feed(block.view(Interleaved))
        m._callback(buf, 480, None, None)
        self.assertEqual(m.dropped_blocks, 0)
        self.assertEqual(m.queue_dropped_samples, 0)

    def test_final_queue_loss_precedes_intentional_flush(self):
        for closing in (True, False):
            m = MonitorOutput(_Device(), 1, 48000, 14400)
            m.set_enabled(True)
            for _ in range(4):
                m.feed(np.ones(14400, np.float32))
            if closing:
                m.close()
            else:
                m.set_enabled(False)
            self.assertEqual(m.dropped_blocks, 1)
            self.assertEqual(m.stats()["queue_dropped_ms"], 300)

    def test_copy_during_reset_never_leaks(self):
        m = MonitorOutput(_Device(), 1, 48000, 14400)
        m.set_enabled(True)

        class Interleaved(np.ndarray):
            def copy(self):
                m.set_low_latency(True)
                return np.array(self)

        block = np.ones(14400, np.float32)
        m.feed(block.view(Interleaved))
        m.feed(block * .5)
        buf = np.empty((480, 2), np.float32)
        m._callback(buf, 480, None, None)
        np.testing.assert_array_equal(buf, .5)
        self.assertEqual(m.dropped_blocks, 0)

    def test_short_callbacks_and_cross_ring_reads(self):
        for trim in (-0.00018, 0.00018):
            m = MonitorOutput(_Device(), 1, 48000, 14400)
            m.set_enabled(True)
            m._primed = m._fed = True
            m._read = m._write = m._capacity - 50
            m._write_ring(np.linspace(.1, .9, 4800, dtype=np.float32))
            m._fraction = .999 if trim > 0 else -.999
            m._trim = trim
            buf = np.empty((128, 2), np.float32)
            m._callback(buf, 128, None, None)
            self.assertIsNone(m.error)
            self.assertEqual(m.clock_samples, np.sign(trim))
            self.assertTrue(np.all(np.diff(buf[:, 0]) > 0))
            np.testing.assert_array_equal(buf[:, 0], buf[:, 1])
            m.set_low_latency(True)
            self.assertEqual((m._trim, m._fraction, m._count), (0, 0, 0))
