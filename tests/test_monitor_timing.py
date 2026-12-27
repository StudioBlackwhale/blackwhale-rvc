"""Monitor presentation timing. Clocks deliberately have different epochs."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from rvc_ui_layout_prototype import monitor_output as mo
from test_monitor_drift import _Device


RATE = 48000
PERIOD = 480
BLOCK = RATE * 3 // 10


def times(epoch, lead_ms):
    return SimpleNamespace(currentTime=epoch, outputBufferDacTime=epoch + lead_ms / 1000.)


class Pair:
    def __init__(self, delay=50, low=False):
        self.monitor = mo.MonitorOutput(_Device(), 1, RATE, BLOCK, low_latency=low, delay_ms=delay)
        self.monitor.set_enabled(True)
        self.now = 1000.
        self.period = 0
        self.blocks = []
        self.cursor = 0

    def perf_counter(self):
        return self.now

    def pull(self, stop_ms, lead=10.):
        while self.cursor < stop_ms:
            self.now = 1000. + self.cursor * .001
            out = np.empty((PERIOD, 2), np.float32)
            stamp = None if lead is None else times(20000. + self.cursor * .001, lead)
            self.monitor._callback(out, PERIOD, stamp, None)
            if self.monitor.error:
                raise AssertionError(self.monitor.error)
            self.blocks.append(out[:, 0].copy())
            self.cursor += 10

    def send(self, index, elapsed, lead, monitor_lead=10.):
        arrival = 300 * index + elapsed
        self.pull(arrival, monitor_lead)
        self.now = 1000. + arrival * .001
        stamp = None if lead is None else times(5. + index * .3, lead)
        src = np.full(BLOCK, (index + 1) / 32., np.float32)
        self.monitor.feed(src, started_at=1000. + .3 * index, times=stamp)
        src.fill(1)   # main gain, mute and reuse must not touch the queued data

    def audio(self):
        return np.concatenate(self.blocks)


class MonitorTimingTests(unittest.TestCase):
    def pair(self, delay=50, low=False):
        pair = Pair(delay, low)
        self.addCleanup(pair.monitor.close)
        clock = patch.object(mo, 'time', pair)
        clock.start()
        self.addCleanup(clock.stop)
        return pair

    def test_variable_conversion_duration_does_not_shift_playback(self):
        pair = self.pair()
        for i, cost in enumerate((90, 178, 36, 149, 58, 136)):
            pair.send(i, cost, 180)
        pair.pull(2000)
        out = pair.audio()
        # 180 ms main lead + 50 ms offset - 10 ms output queue.
        self.assertEqual(pair.monitor.prefilled_samples, 130 * 48)
        np.testing.assert_array_equal(out[:220*48], 0)
        for i in range(6):
            section = out[(220 + i*300)*48:(520 + i*300)*48]
            np.testing.assert_array_equal(section, (i+1)/32.)
        self.assertEqual((pair.monitor.inserted_samples, pair.monitor.dropped_samples, pair.monitor.aligned_samples), (0, 0, 0))

    def test_only_primary_stall_moves_the_presentation_time(self):
        pair = self.pair()
        for i, (cost, lead) in enumerate(((70, 100), (90, 100), (190, 100), (80, 190), (140, 190))):
            pair.send(i, cost, lead)
        pair.pull(1710)
        a = pair.audio()
        np.testing.assert_array_equal(a[740*48:830*48], 0)
        np.testing.assert_array_equal(a[830*48:1130*48], 3/32.)
        np.testing.assert_array_equal(a[1130*48:1430*48], 4/32.)
        np.testing.assert_array_equal(a[1430*48:], 5/32.)
        self.assertEqual(pair.monitor.aligned_samples + pair.monitor.inserted_samples, 90*48)
        self.assertEqual(pair.monitor.expired_samples, 0)

    def test_early_blocks_ignore_driver_queue_wobble(self):
        pair = self.pair()
        for i, lead in enumerate((120, 140, 120, 110, 140, 120)):
            pair.send(i, 70, lead)
        pair.pull(1930)
        self.assertEqual((pair.monitor.inserted_samples, pair.monitor.aligned_samples, pair.monitor.dropped_samples), (0, 0, 0))
        for i in range(6):
            self.assertEqual(pair.audio()[(160 + 300*i)*48], (i+1)/32.)

    def test_missing_primary_time_preserves_frame_count(self):
        for lead, other in [(None, 10), (None, None), (0, 10), (float('nan'), 10),
                            (-1, 10), (100000, 10), (None, float('inf'))]:
            with self.subTest(lead=lead, other=other):
                pair = self.pair()
                pair.send(0, 80, lead, other)
                pair.send(1, 160, lead, other)
                pair.send(2, 65, lead, other)
                pair.pull(1000, other)
                self.assertEqual(pair.monitor.inserted_samples, 30*48)
                self.assertEqual(pair.monitor.expired_samples, 30*48)
                np.testing.assert_array_equal(pair.audio()[430*48:460*48], 0)
                np.testing.assert_array_equal(pair.audio()[460*48:730*48], 2/32.)
                np.testing.assert_array_equal(pair.audio()[730*48:], 3/32.)

    def test_main_clock_alone_tracks_stalls_without_inventing_monitor_latency(self):
        for other in (None, 0, -1, float("inf"), 100000):
            with self.subTest(other=other):
                pair = self.pair()
                pair.send(0, 80, 120, other)
                pair.send(1, 160, 120, other)
                pair.send(2, 65, 160, other)
                pair.pull(1100, other)
                out = pair.audio()
                # The second block missed its main deadline by 40 ms. Play
                # the same gap with no lost samples and a fixed 50 ms offset.
                np.testing.assert_array_equal(out[:170*48], 0)
                np.testing.assert_array_equal(out[170*48:470*48], 1/32.)
                np.testing.assert_array_equal(out[470*48:510*48], 0)
                np.testing.assert_array_equal(out[510*48:810*48], 2/32.)
                np.testing.assert_array_equal(out[810*48:], 3/32.)
                m = pair.monitor
                self.assertEqual((m.aligned_samples, m.dropped_samples, m.inserted_samples), (40*48, 0, 0))

    def test_late_monitor_clock_does_not_move_the_origin(self):
        pair = self.pair()
        pair.send(0, 80, 120, None)
        pair.send(1, 90, 120, None)
        for i in range(2, 55):
            pair.send(i, 90, 120, 35)
        pair.pull(16500, 35)
        m = pair.monitor
        self.assertEqual((m.clock_samples, m.aligned_samples, m.dropped_samples), (0, 0, 0))
        self.assertEqual(np.flatnonzero(pair.audio())[0], 170 * 48)

    def test_zero_time_and_unreadable_fields_do_not_break_audio(self):
        for stamp in (None, object(), times(0, 90), times(-1, 500), times(5, -1),
                      SimpleNamespace(currentTime='?', outputBufferDacTime='?')):
            self.assertIsNone(mo._output_lead(stamp, .6))

    def test_delay_setting_is_an_exact_addition_at_valid_times(self):
        for value in (0, 5, 23, 50, 100, 300):
            with self.subTest(value=value):
                pair = self.pair(value)
                pair.send(0, 80, 140)
                pair.pull(540)
                first = int(np.flatnonzero(pair.audio())[0])
                self.assertEqual(first, (130 + value)*48)

    def test_low_latency_bypasses_clocks_and_delay(self):
        pair = self.pair(300, True)
        pair.send(0, 80, 200)
        pair.pull(120)
        self.assertEqual(np.flatnonzero(pair.audio())[0], 80*48)
        self.assertEqual(pair.monitor.prefilled_samples, 0)
        self.assertEqual(pair.monitor.stats()['delay_ms'], 0)

    def test_changing_delay_flushes_only_the_old_generation(self):
        pair = self.pair()
        m = pair.monitor
        m.feed(np.ones(BLOCK, 'f'))
        stream = m.stream
        m.set_delay(50)
        self.assertEqual(len(m._pending.queue), 1)
        m.set_delay(85)
        self.assertIs(m.stream, stream)
        self.assertFalse(m._pending.queue)
        m.feed(np.full(BLOCK, .25, 'f'))
        pair.pull(160, None)
        np.testing.assert_array_equal(pair.audio()[:85*48], 0)
        np.testing.assert_array_equal(pair.audio()[85*48:], .25)
        self.assertEqual(m.stats()['delay_ms'], 85)
        self.assertFalse(m.overruns)

    def test_pause_lasting_many_blocks_cannot_discard_fresh_audio(self):
        pair = self.pair()
        m = pair.monitor
        m.feed(np.ones(BLOCK, 'f'))
        pair.pull(1370, None)
        before = len(pair.blocks)*PERIOD
        m.feed(np.full(BLOCK, .25, 'f'))
        pair.pull(1670, None)
        m.feed(np.full(BLOCK, .5, 'f'))
        pair.pull(1970, None)
        samples = pair.audio()[before:]
        np.testing.assert_array_equal(samples[50*48:350*48], .25)
        np.testing.assert_array_equal(samples[350*48:], .5)
        self.assertEqual(m.expired_samples, 0)
        self.assertEqual(m.inserted_samples, 1020*48)

    def test_clockless_fractional_period_makes_no_unscheduled_cut(self):
        pair = self.pair(5)
        m = pair.monitor
        m.feed(np.arange(BLOCK, dtype='f'))
        out = np.empty((512, 2), np.float32)
        m._callback(out, 512, None, None)
        np.testing.assert_array_equal(out[:240], 0)
        np.testing.assert_array_equal(out[240:, 0], np.arange(272))
        self.assertEqual(m.dropped_samples, 0)


class IndependentClocks(unittest.TestCase):
    def simulate(self, ppm, *, missing_first=False, callback=480, offset=50):
        m = mo.MonitorOutput(_Device(), 1, RATE, BLOCK, delay_ms=offset)
        self.addCleanup(m.close)
        m.set_enabled(True)
        inp = np.full(BLOCK, .2, dtype='f')
        out = np.empty((callback, 2), dtype='f')
        period = callback / (RATE * (1 + ppm / 1e6))
        tick = 0
        # The main callback starts every 300 ms. Its cost varies by 32 ms.
        # A device gives no render time, or starts reporting it after startup.
        costs = (90, 88, 114, 82, 91, 100, 95, 92, 89, 103)
        fake_time = SimpleNamespace(perf_counter=lambda: now)
        with patch.object(mo, 'time', fake_time):
            for i in range(401):
                start = 100. + .3 * i
                ready = start + costs[i % len(costs)] / 1000.
                while 100. + tick * period < ready - 1e-9:
                    now = 100. + tick * period
                    stamp = times(now + 50000, 10) if missing_first and i > 0 else None
                    m._callback(out, callback, stamp, None)
                    self.assertIsNone(m.error)
                    tick += 1
                if i == 0:
                    # Startup callbacks before any data count as device time.
                    startup = m.played_samples
                    self.assertEqual(startup, tick * callback)
                if i < 400:
                    now = ready
                    stamp = times(start + 50, 150) if missing_first and i > 0 else None
                    m.feed(inp, started_at=start, times=stamp)
        return m, startup

    def test_inference_jitter_does_not_mask_clock_drift(self):
        for ppm in (100, 0, -100):
            with self.subTest(ppm=ppm):
                m, startup = self.simulate(ppm)
                self.assertEqual((m.inserted_samples, m.dropped_samples), (0, 0))
                self.assertAlmostEqual(m.clock_samples / RATE, ppm * 120 / 1e6, delta=.002)
                self.assertEqual(m.played_samples - startup + m._count,
                                 400 * BLOCK + m.prefilled_samples + m.clock_samples)

    def test_late_timestamp_availability_cannot_rebase_the_session(self):
        m, _ = self.simulate(0, missing_first=True)
        self.assertEqual((m.clock_samples, m.aligned_samples, m.expired_samples), (0, 0, 0))
        self.assertEqual(m.prefilled_samples, RATE // 20)

    def test_long_callback_and_explicit_offset(self):
        for ppm in (-100, 100):
            m, _ = self.simulate(ppm, callback=2048, offset=75)
            self.assertEqual((m.inserted_samples, m.dropped_samples), (0, 0))
            self.assertEqual(m.prefilled_samples, RATE * 75 // 1000)
