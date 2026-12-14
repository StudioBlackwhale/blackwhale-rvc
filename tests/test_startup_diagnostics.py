import ast
import inspect
import json
import os
from pathlib import Path
import queue
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "rvc_ui_layout_prototype")]
from PySide6.QtWidgets import QApplication
import realtime_backend as backend
import test_model_settings as model_tests
from test_output_fanout import FakeStream
from rvc_ui_layout_prototype import startup_diagnostics as diagnostics


class RecorderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.recorder = diagnostics.StartupDiagnostics(self.temp.name, start_thread=False)
        self.drain()

    def drain(self):
        result = []
        while not self.recorder._queue.empty():
            result.append(self.recorder._queue.get_nowait())
        return result

    def test_request_ids_are_unique_and_carried_by_events(self):
        first = self.recorder.new_request("start_requested")
        second = self.recorder.new_request("start_requested")
        self.assertNotEqual(first, second)
        self.assertEqual([item[3] for item in self.drain()], [first, second])

    def test_producer_never_opens_or_writes_a_file(self):
        with patch.object(diagnostics, "_QuietRotatingHandler", side_effect=AssertionError("disk access")):
            self.recorder.event("ui_start", "r1")
            self.recorder.heartbeat("r1", {"starting": True}, watch=True)
        self.assertEqual(self.drain()[0][2], "ui_start")

    def test_full_queue_drops_diagnostics_without_blocking(self):
        for _ in range(self.recorder.QUEUE_SIZE + 40):
            self.recorder.event("test")
        self.assertEqual(self.recorder._queue.qsize(), self.recorder.QUEUE_SIZE)
        self.assertEqual(self.recorder.dropped, 40)

    def test_logging_queue_error_does_not_escape(self):
        with patch.object(self.recorder._queue, "put_nowait", side_effect=OSError("unavailable")):
            self.recorder.event("test")
        self.assertEqual(self.recorder.dropped, 1)

    def test_worker_context_is_restored_after_exception(self):
        def fail():
            diagnostics.diagnostic_event("inside")
            raise ValueError("original")
        with self.assertRaisesRegex(ValueError, "original"):
            self.recorder.bind(fail, "r1")()
        diagnostics.diagnostic_event("outside")
        events = self.drain()
        self.assertEqual([(e[2], e[3]) for e in events], [("inside", "r1")])

    def test_worker_context_is_thread_local(self):
        barrier = threading.Barrier(2)
        def run():
            barrier.wait(timeout=2)
            diagnostics.diagnostic_event("worker")
        workers = [threading.Thread(target=self.recorder.bind(run, rid)) for rid in ("a", "b")]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(3)
            self.assertFalse(worker.is_alive())
        self.assertEqual({e[3] for e in self.drain()}, {"a", "b"})

    def test_normal_records_do_not_capture_stacks(self):
        self.recorder.event("normal", "r1")
        with patch.object(self.recorder, "_stacks", side_effect=AssertionError("expensive capture")):
            record = self.recorder._record(self.drain()[0])
        self.assertEqual(record["event"], "normal")

    def test_watchdog_reports_once_until_heartbeat_recovers(self):
        with patch.object(diagnostics.time, "monotonic", return_value=100):
            self.recorder.heartbeat("r1", {"pending_start": True}, watch=True)
        for now in (129, 130, 160, 180):
            self.recorder._watchdog(now)
        events = self.drain()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0][4]["reason"], "gui_heartbeat_delayed")
        with patch.object(diagnostics.time, "monotonic", return_value=181):
            self.recorder.heartbeat("r1", {}, watch=True)
        self.recorder._watchdog(181)
        self.assertEqual(self.drain()[0][2], "gui_heartbeat_resumed")
        self.recorder._watchdog(212)
        self.assertEqual(len(self.drain()), 1)

    def test_idle_and_shutdown_do_not_trigger_watchdog(self):
        self.recorder.heartbeat("r1", {}, watch=False)
        self.recorder._watchdog(float('inf'))
        self.recorder.suspend()
        self.recorder._watchdog(float('inf'))
        self.assertEqual(self.drain(), [])

    def test_stack_capture_is_rate_limited(self):
        with patch.object(self.recorder, "_stacks", return_value=[]) as stacks:
            for now in (100, 101, 161):
                self.recorder.incident("error", "r1", {})
                with patch.object(diagnostics.time, "monotonic", return_value=now):
                    record = self.recorder._record(self.drain()[0])
                if now == 101:
                    self.assertEqual(record["stack_capture"], "rate_limited")
            self.assertEqual(stacks.call_count, 2)

    def test_hourly_stack_limit_is_bounded(self):
        with patch.object(self.recorder, "_stacks", return_value=[]) as stacks:
            for i in range(20):
                self.recorder.incident("error", "r1", {})
                with patch.object(diagnostics.time, "monotonic", return_value=100 + i * 61):
                    self.recorder._record(self.drain()[0])
            self.assertEqual(stacks.call_count, self.recorder.MAX_DUMPS_PER_HOUR)

    def test_stack_capture_has_no_local_variables_or_audio(self):
        private_test_marker = "must_not_appear_in_the_log"
        stacks = self.recorder._stacks()
        self.assertNotIn(private_test_marker, json.dumps(stacks))
        for thread in stacks:
            for frame in thread["stack"]:
                self.assertEqual(set(frame), {"file", "line", "function"})

    def test_worker_flushes_valid_json_and_closes(self):
        recorder = diagnostics.StartupDiagnostics(self.temp.name)
        recorder.event("test", "r1", reason="device unavailable")
        recorder.close()
        self.assertFalse(recorder._thread.is_alive())
        records = [json.loads(line) for line in recorder.path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([r["event"] for r in records], ["session_started", "test", "session_closed"])

    def test_file_open_failure_does_not_escape_or_print(self):
        with patch.object(diagnostics._QuietRotatingHandler, "_open", side_effect=PermissionError("read only")), \
                patch.object(sys, "stderr") as stderr:
            recorder = diagnostics.StartupDiagnostics(self.temp.name)
            recorder.event("test")
            recorder.close()
        stderr.write.assert_not_called()
        self.assertFalse(recorder._thread.is_alive())

    def test_rotation_has_bounded_file_count(self):
        with patch.object(diagnostics.StartupDiagnostics, "MAX_BYTES", 2048):
            recorder = diagnostics.StartupDiagnostics(self.temp.name)
            for _ in range(80):
                recorder.event("test", text="x" * 500)
            recorder.close()
        files = list(Path(self.temp.name).glob("startup_diagnostics.log*"))
        self.assertEqual(len(files), 3)
        self.assertTrue(all(path.stat().st_size <= 2048 for path in files))

    def test_closed_recorder_discards_events(self):
        self.recorder.close()
        self.drain()
        self.recorder.event("late")
        self.assertEqual(self.drain(), [])


class ControllerDiagnosticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.recorder = diagnostics.StartupDiagnostics(self.temp.name, start_thread=False)
        with patch.object(backend, "get_diagnostics", return_value=self.recorder):
            self.controller = backend.RealtimeBackendController()
        self.controller._metrics_timer.stop()
        self.controller._restart_timer.stop()
        self.engine = self.controller.engine
        self.addCleanup(self.engine.stop)
        self.addCleanup(self.controller.deleteLater)
        model = Path(self.temp.name) / "fixture.pth"
        model.touch()
        self.state = {"model_path": str(model), "audio_host": "WASAPI", "audio_input": "Mic", "audio_output": "Main"}
        self.settings = backend.RealtimeSettings.from_state(self.state)
        self.records = []
        self.events()
        self.records.clear()

    def events(self):
        while not self.recorder._queue.empty():
            _, _, event, rid, fields = self.recorder._queue.get_nowait()
            self.records.append(dict(event=event, request=rid, **fields))
        return self.records

    def streaming(self):
        self.engine.stream = FakeStream()
        self.engine.stream.start()
        self.engine._running = True
        self.engine._stream_started = True
        self.engine.samplerate = 48000
        self.engine.block_frame = 32
        self.controller._diag_request_id = "active"

    def refresh(self, now):
        with patch.object(backend.time, "monotonic", return_value=now):
            self.controller.refresh_processing_status()

    def test_running_request_is_ignored_with_reason(self):
        self.streaming()
        self.controller.start(self.state, request_id="ignored")
        record = next(r for r in self.events() if r["event"] == "start_ignored")
        self.assertEqual((record["request"], record["reason"]), ("ignored", "already_running"))
        self.assertEqual(self.controller._diag_request_id, "active")

    def test_start_validation_failure_keeps_request_id(self):
        self.controller.start({}, request_id="invalid")
        record = next(r for r in self.events() if r["event"] == "start_validation_failed")
        self.assertEqual(record["request"], "invalid")
        self.assertTrue(record["error"])

    def test_preload_consumes_queued_request_and_starts_once(self):
        import threading
        entered, release = threading.Event(), threading.Event()
        def prepare(*args, **kwargs):
            entered.set()
            release.wait(2)
            return not self.engine._cancel_event.is_set()
        with patch.object(self.engine, "prepare", side_effect=prepare), \
                patch.object(self.engine, "start_stream", return_value=True) as start:
            self.controller.preload(self.state)
            self.assertTrue(entered.wait(1))
            self.controller.start(self.state, request_id="queued")
            release.set()
            self.controller._thread.join(2)
            self.assertFalse(self.controller._thread.is_alive())
            self.app.processEvents()
        start.assert_called_once()
        records = self.events()
        self.assertFalse(any(r["event"] == "model_request_superseded" for r in records))
        self.assertTrue(any(r["event"] == "controller_start_received" and r["request"] == "queued" for r in records))

    def test_starting_duplicate_does_not_cancel_active_request(self):
        import threading
        entered, release = threading.Event(), threading.Event()
        def start(*args):
            entered.set()
            release.wait(2)
            return True
        with patch.object(self.engine, "start", side_effect=start) as action:
            self.controller.start(self.state, request_id="first")
            self.assertTrue(entered.wait(1))
            generation = self.controller._model_generation
            self.controller.start(self.state, request_id="second")
            self.assertEqual(self.controller._model_generation, generation)
            self.assertFalse(self.engine._cancel_event.is_set())
            release.set()
            self.controller._thread.join(2)
            self.app.processEvents()
        action.assert_called_once()

    def test_worker_failure_preserves_exception_and_original_request(self):
        with patch.object(self.engine, "start", side_effect=RuntimeError("driver refused")):
            self.controller.start(self.state, request_id="failed")
            self.controller._thread.join(2)
            self.app.processEvents()
        record = next(r for r in self.events() if r["event"] == "start_failed")
        self.assertEqual(record["request"], "failed")
        self.assertIn("driver refused", record["traceback"])
        self.assertFalse(self.controller._starting)

    def test_first_input_and_output_logged_once_not_every_block(self):
        self.streaming()
        for i in range(100):
            self.engine._microphone_input_total_samples += 32
            self.engine._final_output_total_samples += 32
            self.refresh(i)
        names = [r["event"] for r in self.events()]
        self.assertEqual(names.count("first_input_observed"), 1)
        self.assertEqual(names.count("first_output_observed"), 1)
        self.assertEqual(names.count("processing_state"), 1)
        self.assertNotIn("incident", names)

    def test_stall_captures_pending_state_once_without_engine_commands(self):
        self.streaming()
        self.engine._microphone_input_total_samples = 64
        self.engine._final_output_total_samples = 32
        self.controller._pending_start_settings = self.settings
        self.controller._diag_pending_start = "pending"
        with patch.object(self.engine, "start") as start, patch.object(self.engine, "stop") as stop, \
                patch.object(self.engine, "update_settings") as update:
            for now in (0, 6, 7, 8):
                self.refresh(now)
            start.assert_not_called()
            stop.assert_not_called()
            update.assert_not_called()
        incidents = [r for r in self.events() if r["event"] == "incident"]
        self.assertEqual(len(incidents), 1)
        self.assertEqual(incidents[0]["snapshot"]["pending_start_request"], "pending")
        self.assertEqual(incidents[0]["snapshot"]["output_samples"], 32)

    def test_new_stream_gets_new_first_progress_events(self):
        for _ in range(2):
            self.streaming()
            self.engine._microphone_input_total_samples = 32
            self.engine._final_output_total_samples = 32
            self.refresh(0)
        self.assertEqual(sum(r["event"] == "first_output_observed" for r in self.events()), 2)

    def test_no_diagnostics_added_to_audio_or_inference_hot_path(self):
        for name in ("audio_callback", "_process_rvc_block", "_warmup_vc", "_run_resampler"):
            source = inspect.getsource(getattr(backend.HeadlessRealtimeEngine, name))
            self.assertNotIn("diagnostic", source, name)

    def test_stream_validation_and_open_stages_share_request(self):
        engine = self.engine
        engine.settings = self.settings
        engine.samplerate, engine.block_frame, engine.channels = 48000, 32, 2
        engine.input_device_index, engine.output_device_index = 0, 1
        engine.rvc = None
        audio = MagicMock()
        audio.Stream.return_value = FakeStream()
        with patch.object(backend, "sd", audio), \
                patch.object(engine, "_validate_stream_settings"), \
                patch.object(engine, "_update_delay_time"), patch.object(engine, "sync_monitor"):
            self.assertTrue(self.recorder.bind(engine.start_stream, "stream")())
        stages = [r["event"] for r in self.events()]
        self.assertLess(stages.index("stream_validation_complete"), stages.index("stream_create_begin"))
        self.assertLess(stages.index("stream_create_complete"), stages.index("stream_start_begin"))
        self.assertIn("stream_start_complete", stages)
        self.assertTrue(all(r["request"] == "stream" for r in self.records))
        self.assertEqual(audio.Stream.return_value.starts, 1)

    def test_stream_validation_failure_never_claims_stream_start(self):
        self.engine.settings = self.settings
        with patch.object(self.engine, "_validate_stream_settings", side_effect=ValueError("unsupported rate")):
            with self.assertRaisesRegex(ValueError, "unsupported rate"):
                self.recorder.bind(self.engine.start_stream, "bad-rate")()
        names = [r["event"] for r in self.events()]
        self.assertIn("stream_validation_begin", names)
        self.assertNotIn("stream_validation_complete", names)
        self.assertNotIn("stream_start_complete", names)


class UiDiagnosticsTests(unittest.TestCase):
    setUpClass = classmethod(model_tests.ModelSettingsUiTests.setUpClass.__func__)
    setUp = model_tests.ModelSettingsUiTests.setUp
    create_window = model_tests.ModelSettingsUiTests.create_window
    destroy_windows = model_tests.ModelSettingsUiTests.destroy_windows

    def test_ui_request_is_forwarded_with_same_id(self):
        controller = self.window.backend_controller
        controller.reset_mock()
        controller.trace_start_request.return_value = "ui-request"
        self.window.on_start_clicked()
        controller.trace_start_request.assert_called_once_with("ui")
        self.assertEqual(controller.start.call_args.kwargs["request_id"], "ui-request")
        self.assertEqual(controller.start.call_count, 1)

    def test_ui_guard_logs_why_start_was_not_dispatched(self):
        controller = self.window.backend_controller
        controller.is_starting = True
        controller.trace_start_request.return_value = "ignored"
        controller.reset_mock()
        self.window.on_start_clicked()
        controller.start.assert_not_called()
        controller.trace_start_event.assert_called_once_with("ui_start_ignored", "ignored", reason="already_starting")

    def test_ui_sync_failure_is_logged_without_swallowing_error(self):
        controller = self.window.backend_controller
        with patch.object(self.window, "_sync_runtime_state", side_effect=RuntimeError("sync failed")):
            with self.assertRaisesRegex(RuntimeError, "sync failed"):
                self.window.on_start_clicked()
        self.assertEqual(controller.trace_start_event.call_args.args[0], "ui_start_failed")
        controller.start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
