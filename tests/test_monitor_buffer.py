"""Buffered monitor: a small cushion against late blocks and catch-up after gaps."""
import unittest

import numpy as np

import test_model_settings as fixtures  # noqa: F401  (sys.path setup)
from test_output_fanout import FakeAudio
from rvc_ui_layout_prototype import monitor_output as mo
from rvc_ui_layout_prototype.monitor_output import MonitorOutput

SR = 48000
BLOCK = 31200            # 650 ms, as in the measured session
PERIOD = 480             # 10 ms monitor callback


class Sim:
    """One sample clock: block n lands at n*BLOCK (+ lateness); the monitor pulls 10 ms periods."""

    def __init__(self, low_latency=False, voice=0.2):
        self.m = MonitorOutput(FakeAudio(), 1, SR, BLOCK, low_latency=low_latency)
        self.m.set_enabled(True)
        self.voice = voice
        self.blocks = 0
        self.next_period = 0
        self.out = []

    def block(self, quiet_tail):
        data = np.full(BLOCK, self.voice, dtype=np.float32)
        if quiet_tail:
            data[-quiet_tail:] = 0.0
        return data

    def pull_until(self, t):
        while self.next_period < t:
            buf = np.empty((PERIOD, 2), dtype=np.float32)
            self.m._callback(buf, PERIOD, None, None)
            self.out.append(buf[:, 0].copy())
            self.next_period += PERIOD

    def run(self, blocks, late=None, quiet_tail=0):
        """late: {block number (counted from this call): 10 ms periods late}."""
        late = late or {}
        for n in range(blocks):
            arrival = self.blocks * BLOCK + late.get(n, 0) * PERIOD
            self.pull_until(arrival)
            self.m.feed(self.block(quiet_tail))
            self.blocks += 1
        self.pull_until(self.blocks * BLOCK)
        return self

    def trough_ms(self):
        return 1000.0 * self.m._count / SR


class BufferedMonitorTests(unittest.TestCase):
    def test_default_mode_is_buffered_and_starts_with_the_cushion(self):
        sim = Sim()
        self.assertFalse(sim.m.low_latency)
        sim.run(1)
        first = np.concatenate(sim.out)
        cushion = int(SR * mo.PREFILL_MS / 1000)
        np.testing.assert_array_equal(first[:cushion], 0)
        self.assertTrue(np.all(first[cushion:] > 0))
        self.assertAlmostEqual(sim.trough_ms(), mo.PREFILL_MS, delta=1)

    def test_one_late_period_is_absorbed_without_a_gap(self):
        buffered = Sim().run(6, late={3: 1})
        self.assertEqual(buffered.m.underruns, 0)
        legacy = Sim(low_latency=True).run(6, late={3: 1})
        self.assertGreaterEqual(legacy.m.underruns, 1)

    def test_low_latency_mode_matches_the_original_ring(self):
        sim = Sim(low_latency=True).run(2)
        out = np.concatenate(sim.out)
        self.assertTrue(np.all(out > 0))           # no cushion in front
        self.assertEqual(sim.m.prefilled_samples, 0)
        self.assertEqual(sim.m._drop_pending, 0)

    def test_gap_delay_is_caught_up_in_quiet_steps(self):
        # A long stall (more than the cushion) inserts silence and adds delay ...
        sim = Sim().run(4, late={2: 8}, quiet_tail=int(0.2 * SR))
        self.assertGreaterEqual(sim.m.underruns, 1)
        sim.run(mo.TROUGH_HISTORY + 4, quiet_tail=int(0.2 * SR))
        # ... and the excess is dropped again from quiet audio only.
        self.assertGreater(sim.m.dropped_samples, 0)
        self.assertAlmostEqual(sim.trough_ms(), mo.PREFILL_MS, delta=mo.CATCH_UP_SLACK_MS + 1)

    def test_without_quiet_audio_catch_up_waits_then_crossfades(self):
        sim = Sim().run(4, late={2: 8})
        sim.run(mo.TROUGH_HISTORY + 2)
        self.assertGreater(sim.m._drop_pending, 0)        # nothing quiet yet
        self.assertEqual(sim.m.dropped_samples, 0)
        sim.run(int(mo.FORCE_AFTER_S / 0.65) + 3)
        self.assertGreater(sim.m.dropped_samples, 0)      # forced, cross-faded cuts
        out = np.concatenate(sim.out[-200:])
        self.assertLess(np.max(np.abs(np.diff(out))), 0.05)   # no hard step at the cuts

    def test_switching_modes_restarts_cleanly(self):
        sim = Sim().run(2)
        sim.m.set_low_latency(True)
        self.assertEqual(sim.m._count, 0)
        self.assertTrue(sim.m.low_latency)
        sim.m.set_low_latency(False)
        sim.run(1)
        self.assertEqual(sim.m.prefilled_samples, 2 * int(SR * mo.PREFILL_MS / 1000))

    def test_events_and_stats_report_gaps(self):
        sim = Sim(low_latency=True).run(4, late={2: 2})
        events = sim.m.take_events()
        self.assertTrue(any(kind == "underrun" for kind, _, _ in events))
        self.assertEqual(sim.m.take_events(), [])
        stats = sim.m.stats()
        self.assertEqual(stats["mode"], "low_latency")
        self.assertGreater(stats["inserted_ms"], 0)


class MonitorGainTests(unittest.TestCase):
    def test_boost_is_clipped_and_db_conversion_round_trips(self):
        m = MonitorOutput(FakeAudio(), 1, SR, BLOCK, low_latency=True)
        m.set_enabled(True)
        m.volume = mo.monitor_db_to_volume(30)
        m.feed(np.full(PERIOD, 0.5, dtype=np.float32))
        buf = np.empty((PERIOD, 2), dtype=np.float32)
        m._callback(buf, PERIOD, None, None)
        np.testing.assert_array_equal(buf, 1.0)
        for db in (-30, -6, 0, 12, 30):
            self.assertEqual(mo.monitor_volume_to_db(mo.monitor_db_to_volume(db)), db)


class MonitorEventTests(unittest.TestCase):
    def test_silence_before_the_first_block_is_not_a_gap(self):
        m = MonitorOutput(FakeAudio(), 1, SR, BLOCK)
        m.set_enabled(True)
        buf = np.empty((PERIOD, 2), dtype=np.float32)
        for _ in range(5):
            m._callback(buf, PERIOD, None, None)
        self.assertEqual((m.underruns, m.take_events()), (0, []))

    def test_feed_never_takes_the_ring_lock_in_either_mode(self):
        for low_latency in (False, True):
            with self.subTest(low_latency=low_latency):
                m = MonitorOutput(FakeAudio(), 1, SR, BLOCK, low_latency=low_latency)
                m.set_enabled(True)
                with m._lock:                   # a lock holder must not matter ...
                    m.feed(np.full(BLOCK, 0.5, dtype=np.float32))
                self.assertEqual(m._count, 0)   # ... the block waits for the callback
                buf = np.empty((PERIOD, 2), dtype=np.float32)
                m._callback(buf, PERIOD, None, None)
                self.assertEqual(m.lock_misses, 0)
                cushion = 0 if low_latency else int(SR * mo.PREFILL_MS / 1000)
                self.assertEqual(m._count, BLOCK + cushion - PERIOD)

    def test_lock_miss_is_reported(self):
        m = MonitorOutput(FakeAudio(), 1, SR, BLOCK)
        m.set_enabled(True)
        m.feed(np.ones(BLOCK, dtype=np.float32))
        buf = np.empty((PERIOD, 2), dtype=np.float32)
        m._callback(buf, PERIOD, None, None)    # takes the block in
        m.take_events()
        with m._lock:                           # e.g. a mode switch resetting the ring
            m._callback(buf, PERIOD, None, None)
        np.testing.assert_array_equal(buf, 0)
        self.assertEqual(m.lock_misses, 1)
        self.assertEqual([kind for kind, _, _ in m.take_events()], ["lock_miss"])


class LowLatencySettingTests(unittest.TestCase):
    def setUp(self):
        from ui_i18n import set_language
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, "ja_JP")
        self.window = self.fixture.window

    def test_checkbox_defaults_off_and_reaches_the_backend(self):
        from program_settings import ProgramSettingsDialog
        import realtime_backend as backend
        dialog = ProgramSettingsDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        audio = dialog.tabs.widget(1)
        self.assertTrue(audio.isAncestorOf(dialog.low_latency_monitor_check))
        self.assertFalse(dialog.low_latency_monitor_check.isChecked())
        self.assertFalse(self.window._collect_runtime_state()["monitor_low_latency"])
        dialog.low_latency_monitor_check.setChecked(True)
        dialog.accept()
        self.assertTrue(self.window.program_preferences["low_latency_monitor"])
        state = self.window._collect_runtime_state()
        self.assertTrue(state["monitor_low_latency"])
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / "m.pth"
            model.touch()
            self.assertTrue(backend.RealtimeSettings.from_state(dict(
                model_path=str(model), audio_input="Mic", audio_output="Main",
                monitor_low_latency=state["monitor_low_latency"])).monitor_low_latency)
        self.assertNotIn("monitor_low_latency", backend.STRUCTURAL_SETTING_FIELDS)

    def test_preference_survives_a_restart(self):
        from program_settings import preferences
        self.assertTrue(preferences({"low_latency_monitor": True})["low_latency_monitor"])
        self.assertFalse(preferences({})["low_latency_monitor"])


if __name__ == "__main__":
    unittest.main()
