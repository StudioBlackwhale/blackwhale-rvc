import ast
import dataclasses
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "rvc_ui_layout_prototype"))
import realtime_backend as backend
from rvc_ui_layout_prototype.monitor_output import MonitorOutput


class FakeStream:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.active = False
        self.closed = False
        self.starts = 0

    def start(self):
        self.starts += 1
        self.active = True

    def abort(self):
        self.active = False

    def close(self):
        self.closed = True


class FakeAudio:
    def __init__(self):
        self.devices = [dict(name="Main", max_output_channels=2),
                        dict(name="Headphones", max_output_channels=2)]
        self.streams = []

    def query_devices(self, index=None, kind=None):
        return self.devices if index is None else self.devices[index]

    def check_output_settings(self, **kwargs):
        pass

    def OutputStream(self, **kwargs):
        stream = FakeStream(**kwargs)
        self.streams.append(stream)
        return stream


class MonitorBufferTests(unittest.TestCase):
    def setUp(self):
        self.audio = FakeAudio()
        # Ring-buffer mechanics; the buffered cushion is covered in test_monitor_buffer.
        self.monitor = MonitorOutput(self.audio, 1, 48000, 480, low_latency=True)
        self.monitor.set_enabled(True)
        self.addCleanup(self.monitor.close)

    def read(self, count):
        out = np.empty((count, 2), dtype=np.float32)
        self.monitor._callback(out, count, None, None)
        return out

    def test_variable_callback_sizes_preserve_order_and_channels(self):
        source = np.arange(900, dtype=np.float32)
        self.monitor.feed(np.repeat(source[:, None], 2, axis=1))
        actual = np.concatenate([self.read(127), self.read(513), self.read(260)])
        np.testing.assert_array_equal(actual, np.repeat(source[:, None], 2, axis=1))

    def test_underflow_is_zero_filled(self):
        self.monitor.feed(np.ones((7, 2), dtype=np.float32))
        out = self.read(32)
        np.testing.assert_array_equal(out[:7], 1)
        np.testing.assert_array_equal(out[7:], 0)

    def test_volume_applies_to_buffered_monitor_audio_without_mutating_source(self):
        source = np.ones((20, 2), dtype=np.float32)
        self.monitor.feed(source)
        self.monitor.volume = 0.25
        np.testing.assert_array_equal(self.read(10), 0.25)
        self.monitor.volume = 0
        np.testing.assert_array_equal(self.read(10), 0)
        np.testing.assert_array_equal(source, 1)

    def test_invalid_monitor_volume_is_bounded_and_finite(self):
        for value, expected in ((float("nan"), 1), (float("inf"), 1), (None, 1), (-1, 0), (2, 1)):
            self.monitor.volume = value
            self.monitor.feed(np.ones(10, dtype=np.float32))
            np.testing.assert_array_equal(self.read(10), expected)

    def test_overflow_drops_oldest_audio_and_stays_bounded(self):
        capacity = self.monitor._capacity
        self.monitor.feed(np.ones(capacity, dtype=np.float32))
        self.monitor.feed(np.full(5, 2, dtype=np.float32))
        # Blocks reach the ring when the monitor callback drains the queue.
        out = self.read(capacity)
        self.assertEqual(self.monitor.overruns, 1)
        self.assertEqual(self.monitor._count, 0)
        np.testing.assert_array_equal(out[-5:], 2)

    def test_toggles_clear_stale_audio_without_reopening_stream(self):
        for _ in range(30):
            self.monitor.feed(np.ones(50, dtype=np.float32))
            self.monitor.set_enabled(False)
            np.testing.assert_array_equal(self.read(50), 0)
            self.monitor.set_enabled(True)
            np.testing.assert_array_equal(self.read(50), 0)
        self.assertEqual(len(self.audio.streams), 1)
        self.assertEqual(self.audio.streams[0].starts, 1)

    def test_callbacks_never_wait_for_a_contended_buffer_lock(self):
        with self.monitor._lock:
            self.monitor.feed(np.ones(5, dtype=np.float32))
            np.testing.assert_array_equal(self.read(5), 0)

    def test_unsupported_rate_fails_before_opening_an_output(self):
        audio = FakeAudio()
        audio.check_output_settings = MagicMock(side_effect=ValueError("unsupported"))
        with self.assertRaisesRegex(RuntimeError, "44100"):
            MonitorOutput(audio, 1, 44100, 441)
        self.assertEqual(audio.streams, [])

    def test_failed_start_closes_partial_stream(self):
        audio = FakeAudio()
        with patch.object(FakeStream, "start", side_effect=RuntimeError("removed")):
            with self.assertRaises(RuntimeError):
                MonitorOutput(audio, 1, 48000, 480)
        self.assertTrue(audio.streams[0].closed)


class FanoutTests(unittest.TestCase):
    def setUp(self):
        self.audio = FakeAudio()
        self.patch = patch.object(backend, "sd", self.audio)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        backend.np = np
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        model = Path(self.temp.name) / "test.pth"
        model.touch()
        self.settings = backend.RealtimeSettings.from_state({
            "model_path": str(model), "audio_input": "Mic", "audio_output": "Main",
            "audio_monitor": "Headphones", "audio_monitor_index": 1,
            "output_enabled": True, "monitor_enabled": True,
            # Routing and levels only; the buffered monitor's cushion is in test_monitor_buffer.
            "monitor_low_latency": True,
        })
        self.engine = backend.HeadlessRealtimeEngine()
        self.engine.settings = self.settings
        self.engine.stream = FakeStream()
        self.engine.stream.start()
        self.main = self.engine.stream
        self.engine._running = True
        self.engine._stream_started = True
        self.engine.output_device_index = 0
        self.engine.samplerate = 48000
        self.engine.block_frame = 16
        self.engine.channels = 2
        self.engine._process_rvc_block = MagicMock(side_effect=lambda audio, settings: np.repeat((audio + 1)[:, None], 2, axis=1))
        self.addCleanup(self.engine.stop)

    def process(self):
        out = np.empty((16, 2), dtype=np.float32)
        self.engine.audio_callback(np.ones((16, 2), dtype=np.float32), out, 16, None, None)
        self.assertIsNone(self.engine.take_runtime_error())
        return out

    def test_all_four_routes_use_exactly_one_inference_per_block(self):
        for main_on, monitor_on in ((True, False), (False, True), (True, True), (False, False)):
            with self.subTest(main=main_on, monitor=monitor_on):
                self.settings.output_enabled = main_on
                self.settings.monitor_enabled = monitor_on
                self.engine.sync_monitor()
                self.engine._process_rvc_block.reset_mock()
                out = self.process()
                np.testing.assert_array_equal(out, 2 if main_on else 0)
                self.engine._process_rvc_block.assert_called_once()
                if self.engine.monitor_output:
                    tapped = np.empty_like(out)
                    self.engine.monitor_output._callback(tapped, 16, None, None)
                    np.testing.assert_array_equal(tapped, 2 if monitor_on else 0)

    def test_route_toggles_do_not_restart_either_stream_or_require_structural_restart(self):
        self.engine.sync_monitor()
        monitor = self.engine.monitor_output.stream
        for i in range(30):
            new = dataclasses.replace(self.settings, output_enabled=bool(i % 2), monitor_enabled=bool(i % 3))
            self.assertFalse(backend._settings_need_restart(self.settings, new))
            self.engine.update_settings(new)
            self.assertIs(self.engine.stream, self.main)
            self.assertIs(self.engine.monitor_output.stream, monitor)
        self.assertEqual(self.main.starts, 1)
        self.assertEqual(monitor.starts, 1)

    def test_same_endpoint_is_not_opened_twice_or_amplified(self):
        self.settings.audio_monitor = "Main"
        self.settings.audio_monitor_index = 0
        self.engine.sync_monitor()
        self.assertEqual(self.audio.streams, [])
        np.testing.assert_array_equal(self.process(), 2)
        self.settings.output_enabled = False
        np.testing.assert_array_equal(self.process(), 2)

    def test_runtime_volume_keeps_main_audio_streams_and_single_inference(self):
        self.engine.sync_monitor()
        stream = self.engine.monitor_output.stream
        for volume in (0.0, 0.25, 0.75, 1.0, 0.0, 1.0):
            new = dataclasses.replace(self.settings, monitor_volume=volume)
            self.assertFalse(backend._settings_need_restart(self.settings, new))
            self.engine.update_settings(new)
            self.engine._process_rvc_block.reset_mock()
            np.testing.assert_array_equal(self.process(), 2)
            self.engine._process_rvc_block.assert_called_once()
            out = np.empty((16, 2), dtype=np.float32)
            self.engine.monitor_output._callback(out, 16, None, None)
            np.testing.assert_array_equal(out, 2 * volume)
            self.assertIs(self.engine.monitor_output.stream, stream)
            self.assertIs(self.engine.stream, self.main)
        self.assertEqual(stream.starts, 1)

    def test_monitor_failure_does_not_silence_main(self):
        self.engine.sync_monitor()
        self.engine.monitor_output.feed = MagicMock(side_effect=RuntimeError("removed"))
        np.testing.assert_array_equal(self.process(), 2)
        self.engine.check_output_health()
        self.assertIsNone(self.engine.monitor_output)
        self.assertTrue(self.main.active)
        self.assertIn("removed", self.engine.monitor_error)

    def test_ambiguous_same_name_alias_is_not_silently_duplicated(self):
        self.audio.devices[1]["name"] = "Main"
        self.settings.audio_monitor = "Main"
        self.engine.sync_monitor()
        self.assertTrue(self.engine.monitor_error)
        self.assertEqual(self.audio.streams, [])

    def test_main_disconnect_uses_existing_runtime_error_path(self):
        self.engine.sync_monitor()
        self.main.active = False
        self.engine.check_output_health()
        self.assertTrue(self.engine.take_runtime_error())
        self.engine.stop()
        self.assertTrue(self.audio.streams[0].closed)

    def test_startup_inactive_stream_is_not_mistaken_for_disconnect(self):
        self.engine._stream_started = False
        self.main.active = False
        self.engine.check_output_health()
        self.assertIsNone(self.engine.take_runtime_error())

    def test_disconnect_and_explicit_toggle_retry_are_isolated(self):
        self.engine.sync_monitor()
        old = self.engine.monitor_output.stream
        old.active = False
        self.engine.check_output_health()
        self.assertTrue(old.closed)
        self.assertIsNone(self.engine.monitor_output)
        self.settings.monitor_enabled = False
        self.engine.sync_monitor()
        self.settings.monitor_enabled = True
        self.engine.sync_monitor()
        self.assertIsNotNone(self.engine.monitor_output)
        self.assertIs(self.engine.stream, self.main)

    def test_missing_device_is_reported_and_stale_id_never_selects_another_device(self):
        self.settings.audio_monitor_index = 0
        self.engine.sync_monitor()
        self.assertEqual(self.engine.monitor_output.device, 1)
        self.settings.audio_monitor = "Removed"
        self.engine.sync_monitor()
        self.assertIsNone(self.engine.monitor_output)
        self.assertTrue(self.engine.monitor_error)
        np.testing.assert_array_equal(self.process(), 2)

    def test_loopback_monitoring_is_rejected(self):
        self.settings.audio_input = "Stereo Mix"
        self.engine.sync_monitor()
        self.assertTrue(self.engine.monitor_error)
        self.assertEqual(self.audio.streams, [])

    def test_engine_stop_separates_callback_deadlines_and_monitor_status(self):
        self.engine.sync_monitor()
        self.engine._callback_timings.reset(300.0)
        self.engine._callback_timings.record(310.0)
        self.engine._record_stream_status("input overflow")
        m = self.engine.monitor_output
        data = np.empty((16, 2), dtype=np.float32)
        m.feed(np.ones(16, dtype=np.float32))
        m._callback(data, 16, None, MagicMock(output_underflow=True))
        m._callback(data, 16, None, None)
        with patch.object(backend, "_logger") as log:
            self.engine.stop()  # restart and window close both bypass controller.stop
            self.engine.stop()
        records = [c.args for c in log.info.call_args_list]
        main, = [r[1] for r in records if r[0] == "Main callback final: %r"]
        monitor, = [r[1] for r in records if r[0] == "Monitor final: %r"]
        self.assertEqual(main["deadline_misses"], 1)
        self.assertEqual(main["processing_lock_misses"], 0)
        self.assertEqual(monitor["device_underflows"], 1)
        self.assertEqual(monitor["underruns"], 1)
        self.assertIn(("Audio callback status: %s (count=%s)", "input overflow", 1), records)
        self.assertEqual(self.engine.take_stream_status_counts(), {})
        log.exception.assert_not_called()

    def test_stop_closes_both_outputs(self):
        self.engine.sync_monitor()
        monitor = self.engine.monitor_output.stream
        self.engine.stop()
        self.assertTrue(self.main.closed)
        self.assertTrue(monitor.closed)

    def test_routing_settings_round_trip_but_are_not_model_presets(self):
        from model_settings import snapshot
        state = backend._settings_to_state(self.settings)
        restored = backend.RealtimeSettings.from_state(state)
        for key in ("output_enabled", "monitor_enabled", "audio_monitor", "audio_monitor_index"):
            self.assertEqual(getattr(restored, key), getattr(self.settings, key))
            self.assertNotIn(key, snapshot(state))

    def test_monitor_module_has_no_model_or_inference_dependencies(self):
        source = (ROOT / "rvc_ui_layout_prototype" / "monitor_output.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        imports = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertFalse(any(name and ("infer" in name or "torch" in name) for name in imports))
        self.assertNotIn(".infer(", source)


if __name__ == "__main__":
    unittest.main()
