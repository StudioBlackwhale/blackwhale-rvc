import os
import pathlib
import sys
import threading
import time
import tracemalloc
import unittest
import weakref
import gc
from dataclasses import replace
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np


ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if __package__:
    from .realtime_audio_worker import RealtimeAudioWorker
else:
    from realtime_audio_worker import RealtimeAudioWorker
from rvc_ui_layout_prototype import realtime_backend


def _wait_for(predicate, timeout=2.0):
    deadline = time.perf_counter() + timeout
    while time.perf_counter() < deadline:
        if predicate():
            return True
        time.sleep(0.002)
    return predicate()


class RealtimeAudioWorkerTests(unittest.TestCase):
    def test_blocks_are_processed_once_in_order_on_one_worker_thread(self):
        block_frames = 64
        seen = []
        thread_ids = []

        def process(block):
            seen.append(block.copy())
            thread_ids.append(threading.get_ident())
            return np.repeat(block[:, None], 2, axis=1)

        worker = RealtimeAudioWorker(block_frames, 2, 48000, process)
        worker.start()
        try:
            delivered = []
            for value in range(6):
                block = np.full(block_frames, value + 1, dtype=np.float32)
                if value > 0:
                    self.assertTrue(
                        _wait_for(
                            lambda: worker.performance_snapshot()[
                                "output_depth_blocks"
                            ]
                            > 0
                        )
                    )
                out = np.empty((block_frames, 2), dtype=np.float32)
                submitted, was_delivered = worker.exchange(block, out)
                self.assertTrue(submitted)
                self.assertTrue(was_delivered)
                if value == 0:
                    np.testing.assert_array_equal(out, 0.0)
                else:
                    delivered.append(out.copy())

            self.assertTrue(
                _wait_for(
                    lambda: worker.performance_snapshot()["processed_samples"]
                    == 6 * block_frames
                )
            )
            out = np.empty((block_frames, 2), dtype=np.float32)
            self.assertTrue(worker.read_into(out))
            delivered.append(out.copy())

            self.assertEqual(len(seen), 6)
            self.assertEqual(len(set(thread_ids)), 1)
            self.assertNotEqual(thread_ids[0], threading.get_ident())
            for index, block in enumerate(seen):
                np.testing.assert_array_equal(block, float(index + 1))
            for index, block in enumerate(delivered):
                np.testing.assert_array_equal(block, float(index + 1))

            stats = worker.performance_snapshot()
            self.assertEqual(stats["submitted_samples"], 6 * block_frames)
            self.assertEqual(stats["processed_samples"], 6 * block_frames)
            self.assertEqual(stats["delivered_samples"], 7 * block_frames)
            self.assertEqual(stats["sequence_errors"], 0)
            self.assertEqual(stats["input_overruns"], 0)
            self.assertEqual(stats["output_underruns"], 0)
        finally:
            worker.stop()

    def test_input_queue_is_bounded_and_reports_overrun(self):
        entered = threading.Event()
        release = threading.Event()

        def process(block):
            entered.set()
            release.wait(2.0)
            return block[:, None]

        worker = RealtimeAudioWorker(32, 1, 48000, process, queue_blocks=2)
        worker.start()
        try:
            self.assertTrue(worker.submit(np.zeros(32, dtype=np.float32)))
            self.assertTrue(entered.wait(1.0))
            self.assertTrue(worker.submit(np.ones(32, dtype=np.float32)))
            self.assertTrue(worker.submit(np.full(32, 2.0, dtype=np.float32)))
            self.assertFalse(worker.submit(np.full(32, 3.0, dtype=np.float32)))
            stats = worker.performance_snapshot()
            self.assertEqual(stats["input_depth_blocks"], 2)
            self.assertEqual(stats["input_overruns"], 1)
            self.assertLessEqual(stats["input_high_water_blocks"], 2)
        finally:
            release.set()
            worker.stop()

    def test_two_startup_blocks_absorb_initial_processing_jitter_in_order(self):
        block_frames = 32
        entered = threading.Event()
        release = threading.Event()

        def process(block):
            entered.set()
            release.wait(2.0)
            return block[:, None]

        worker = RealtimeAudioWorker(
            block_frames,
            1,
            48000,
            process,
            queue_blocks=3,
            startup_blocks=2,
        )
        worker.start()
        try:
            first = np.empty((block_frames, 1), dtype=np.float32)
            submitted, delivered = worker.exchange(
                np.full(block_frames, 1.0, dtype=np.float32), first
            )
            self.assertTrue(submitted)
            self.assertTrue(delivered)
            np.testing.assert_array_equal(first, 0.0)
            self.assertTrue(entered.wait(1.0))

            second = np.empty((block_frames, 1), dtype=np.float32)
            submitted, delivered = worker.exchange(
                np.full(block_frames, 2.0, dtype=np.float32), second
            )
            self.assertTrue(submitted)
            self.assertTrue(delivered)
            np.testing.assert_array_equal(second, 0.0)

            release.set()
            self.assertTrue(
                _wait_for(
                    lambda: worker.performance_snapshot()["output_depth_blocks"] > 0
                )
            )
            third = np.empty((block_frames, 1), dtype=np.float32)
            submitted, delivered = worker.exchange(
                np.full(block_frames, 3.0, dtype=np.float32), third
            )
            self.assertTrue(submitted)
            self.assertTrue(delivered)
            np.testing.assert_array_equal(third, 1.0)

            stats = worker.performance_snapshot()
            self.assertEqual(stats["startup_blocks"], 2)
            self.assertEqual(stats["pipeline_latency_samples"], 2 * block_frames)
            self.assertEqual(stats["output_underruns"], 0)
            self.assertEqual(stats["sequence_errors"], 0)
            self.assertLessEqual(
                stats["output_high_water_blocks"], worker._output_capacity
            )
        finally:
            release.set()
            worker.stop()

    def test_thirty_minute_mme_timeline_stays_exact_and_bounded(self):
        block_frames = 16
        block_count = 30 * 60 * 10 // 8
        worker = RealtimeAudioWorker(
            block_frames,
            1,
            48000,
            lambda block: block[:, None],
            queue_blocks=3,
            startup_blocks=2,
        )
        worker.start()
        try:
            for sequence in range(block_count):
                if sequence >= 2:
                    self.assertTrue(
                        _wait_for(
                            lambda: worker.performance_snapshot()[
                                "output_depth_blocks"
                            ]
                            > 0
                        )
                    )
                output = np.empty((block_frames, 1), dtype=np.float32)
                submitted, delivered = worker.exchange(
                    np.full(block_frames, sequence + 1, dtype=np.float32),
                    output,
                )
                self.assertTrue(submitted)
                self.assertTrue(delivered)
                expected = 0.0 if sequence < 2 else float(sequence - 1)
                np.testing.assert_array_equal(output, expected)

            self.assertTrue(
                _wait_for(
                    lambda: worker.performance_snapshot()["processed_samples"]
                    == block_count * block_frames
                )
            )
            for sequence in range(block_count - 2, block_count):
                output = np.empty((block_frames, 1), dtype=np.float32)
                self.assertTrue(worker.read_into(output))
                np.testing.assert_array_equal(output, float(sequence + 1))

            stats = worker.performance_snapshot()
            self.assertEqual(stats["submitted_samples"], block_count * block_frames)
            self.assertEqual(stats["processed_samples"], block_count * block_frames)
            self.assertEqual(
                stats["delivered_samples"],
                (block_count + worker.startup_blocks) * block_frames,
            )
            self.assertEqual(stats["input_overruns"], 0)
            self.assertEqual(stats["output_underruns"], 0)
            self.assertEqual(stats["sequence_errors"], 0)
            self.assertLessEqual(stats["input_high_water_blocks"], worker.queue_blocks)
            self.assertLessEqual(
                stats["output_high_water_blocks"], worker._output_capacity
            )
        finally:
            worker.stop()

    def test_processing_exception_is_fatal_and_does_not_retry(self):
        calls = []
        errors = []

        def process(block):
            calls.append(block.copy())
            raise RuntimeError("synthetic worker failure")

        worker = RealtimeAudioWorker(
            32, 1, 48000, process, error_callback=errors.append
        )
        worker.start()
        try:
            self.assertTrue(worker.submit(np.zeros(32, dtype=np.float32)))
            self.assertTrue(_wait_for(lambda: worker.fatal_error is not None))
            self.assertEqual(len(calls), 1)
            self.assertEqual(len(errors), 1)
            self.assertIn("synthetic worker failure", worker.fatal_error)
            self.assertFalse(worker.submit(np.zeros(32, dtype=np.float32)))
        finally:
            worker.stop()

    def test_callback_exchange_never_waits_for_lifecycle_lock(self):
        worker = RealtimeAudioWorker(
            32,
            1,
            48000,
            lambda block: block[:, None],
        )
        output = np.empty((32, 1), dtype=np.float32)
        worker._lifecycle_lock.acquire()
        try:
            started = time.perf_counter()
            submitted, delivered = worker.exchange(
                np.zeros(32, dtype=np.float32), output
            )
            elapsed = time.perf_counter() - started
        finally:
            worker._lifecycle_lock.release()
        self.assertTrue(submitted)
        self.assertFalse(delivered)
        self.assertLess(elapsed, 0.02)
        np.testing.assert_array_equal(output, 0.0)

    def test_stop_timeout_keeps_live_worker_owned_until_it_exits(self):
        entered = threading.Event()
        release = threading.Event()

        def process(block):
            entered.set()
            release.wait(2.0)
            return block[:, None]

        worker = RealtimeAudioWorker(32, 1, 48000, process)
        worker.start()
        self.assertTrue(worker.submit(np.zeros(32, dtype=np.float32)))
        self.assertTrue(entered.wait(1.0))
        self.assertFalse(worker.stop(timeout=0.001))
        self.assertIsNotNone(worker._thread)
        self.assertTrue(worker._thread.is_alive())
        release.set()
        self.assertTrue(worker.stop(timeout=1.0))
        self.assertIsNone(worker._thread)

    def test_stop_then_start_creates_a_fresh_stream_sequence(self):
        def process(block):
            return block[:, None]

        worker = RealtimeAudioWorker(16, 1, 48000, process)
        for value in (3.0, 7.0):
            worker.start()
            try:
                self.assertTrue(worker.submit(np.full(16, value, dtype=np.float32)))
                startup = np.empty((16, 1), dtype=np.float32)
                self.assertTrue(worker.read_into(startup))
                np.testing.assert_array_equal(startup, 0.0)
                self.assertTrue(
                    _wait_for(
                        lambda: worker.performance_snapshot()[
                            "output_depth_blocks"
                        ]
                        > 0
                    )
                )
                output = np.empty((16, 1), dtype=np.float32)
                self.assertTrue(worker.read_into(output))
                np.testing.assert_array_equal(output, value)
            finally:
                worker.stop()


class _FakeWorker:
    def __init__(self, output):
        self.output = output
        self.submitted = []
        self.read_calls = 0

    def submit(self, block):
        self.submitted.append(np.asarray(block).copy())
        return True

    def read_into(self, outdata):
        self.read_calls += 1
        outdata[:, :] = self.output
        return True

    def exchange(self, block, outdata):
        submitted = self.submit(block)
        delivered = self.read_into(outdata)
        return submitted, delivered


class RealtimeCallbackBoundaryTests(unittest.TestCase):
    def setUp(self):
        realtime_backend.np = np

    def test_enabled_callback_enhances_and_runs_rvc_in_the_same_block(self):
        engine = realtime_backend.HeadlessRealtimeEngine()
        engine._running = True
        engine.settings = SimpleNamespace(dpdfnet_enabled=True)
        engine.block_frame = 8
        engine.channels = 2
        calls = []

        class Enhancer:
            latency_seconds = 0.06

            def process_exact(self, mono):
                calls.append(("enhancer", mono.copy()))
                return mono + 1.0

        def process_rvc(mono, settings):
            calls.append(("rvc", mono.copy()))
            return np.repeat(mono[:, None], 2, axis=1)

        engine.input_enhancer = Enhancer()
        engine._process_rvc_block = process_rvc
        indata = np.column_stack(
            (
                np.arange(8, dtype=np.float32),
                np.arange(8, dtype=np.float32) + 100.0,
            )
        )
        outdata = np.empty((8, 2), dtype=np.float32)
        engine.audio_callback(indata, outdata, 8, None, None)

        expected_mono = indata.mean(axis=1)
        self.assertEqual([item[0] for item in calls], ["enhancer", "rvc"])
        np.testing.assert_array_equal(calls[0][1], expected_mono)
        np.testing.assert_array_equal(calls[1][1], expected_mono + 1.0)
        np.testing.assert_array_equal(
            outdata, np.repeat((expected_mono + 1.0)[:, None], 2, axis=1)
        )
        accounting = engine.sample_accounting_snapshot()
        self.assertEqual(accounting["microphone_input_total_samples"], 8)
        self.assertEqual(accounting["rvc_input_total_samples"], 8)
        self.assertEqual(accounting["final_output_total_samples"], 8)
        self.assertEqual(accounting["whole_block_queue_samples"], 0)
        callback = engine._callback_timings.snapshot()
        self.assertEqual(callback["callbacks"], 1)
        self.assertGreaterEqual(callback["average_ms"], 0.0)

    def test_callback_timing_reports_budget_percentiles_and_deadline_misses(self):
        stats = realtime_backend._CallbackTimingStats(window_size=32)
        stats.reset(800.0)
        for elapsed_ms in (100.0, 200.0, 400.0, 801.0):
            stats.record(elapsed_ms)

        snapshot = stats.snapshot()
        self.assertEqual(snapshot["callbacks"], 4)
        self.assertEqual(snapshot["window_callbacks"], 4)
        self.assertEqual(snapshot["average_ms"], 375.25)
        self.assertEqual(snapshot["p95_ms"], 801.0)
        self.assertEqual(snapshot["p99_ms"], 801.0)
        self.assertEqual(snapshot["max_ms"], 801.0)
        self.assertEqual(snapshot["budget_ms"], 800.0)
        self.assertEqual(snapshot["deadline_misses"], 1)

    def test_disabled_callback_preserves_direct_zero_worker_path(self):
        engine = realtime_backend.HeadlessRealtimeEngine()
        engine._running = True
        engine.settings = object()
        engine.block_frame = 8
        engine.channels = 2
        processed = []

        def process_direct(mono, settings):
            processed.append(mono.copy())
            return np.repeat(mono[:, None], 2, axis=1)

        engine._process_rvc_block = process_direct
        indata = np.column_stack(
            (
                np.arange(8, dtype=np.float32),
                np.arange(8, dtype=np.float32) + 10.0,
            )
        )
        outdata = np.empty((8, 2), dtype=np.float32)
        engine.audio_callback(indata, outdata, 8, None, None)

        self.assertEqual(len(processed), 1)
        expected_mono = indata.mean(axis=1)
        np.testing.assert_array_equal(processed[0], expected_mono)
        np.testing.assert_array_equal(outdata, np.repeat(expected_mono[:, None], 2, axis=1))

    def test_pre_rvc_enhancer_returns_the_same_sample_count(self):
        engine = realtime_backend.HeadlessRealtimeEngine()

        class Enhancer:
            def process_exact(self, mono):
                return mono + 1.0

        engine.input_enhancer = Enhancer()
        output, _ = engine._process_pre_rvc_audio(np.ones(8, dtype=np.float32))
        self.assertEqual(output.size, 8)
        np.testing.assert_array_equal(output, 2.0)

    def test_active_backend_has_no_whole_block_audio_worker(self):
        engine = realtime_backend.HeadlessRealtimeEngine()
        self.assertFalse(hasattr(engine, "audio_worker"))
        self.assertFalse(hasattr(engine, "_start_audio_worker"))

    def test_reported_delay_adds_only_measured_enhancer_samples(self):
        engine = realtime_backend.HeadlessRealtimeEngine()
        engine.stream = SimpleNamespace(latency=(0.0, 0.1))
        engine.settings = SimpleNamespace(block_time=0.8, fade_time=0.04, lookahead_time=0.08)
        engine.input_enhancer = SimpleNamespace(latency_seconds=0.06)
        engine.block_frame = 38400
        engine.samplerate = 48000
        engine.context_tail_frame = 5760
        engine.sola_search_frame = 480
        engine._sola_offset = 0

        engine._update_delay_time(SimpleNamespace(
            inputBufferAdcTime=100.0, currentTime=100.05, outputBufferDacTime=100.1,
        ))

        self.assertAlmostEqual(engine.delay_time, 0.29)


class RealtimeEnhancerConfigurationTests(unittest.TestCase):
    def _set_up_model_asset(self, directory):
        # These tests replace the enhancer factory. Only its input path is real.
        project_root = pathlib.Path(directory) / "project"
        asset = project_root / "assets" / "dpdfnet" / "dpdfnet2_48khz_hr.onnx"
        asset.parent.mkdir(parents=True)
        asset.touch()
        project_patch = patch.object(realtime_backend, "PROJECT_ROOT", project_root)
        project_patch.start()
        self.addCleanup(project_patch.stop)
        return asset

    @staticmethod
    def _state(model_path, **overrides):
        state = {
            "model_path": str(model_path),
            "index_path": "",
            "audio_host": "test host",
            "audio_input": "test input",
            "audio_output": "test output",
            "sample_rate": 48000,
            "dpdfnet_enabled": False,
            "parameters": {"Index使用率": 0.0},
        }
        state.update(overrides)
        return state

    def test_mix_configuration_round_trips_and_only_toggle_requires_restart(self):
        with TemporaryDirectory() as directory:
            model_path = pathlib.Path(directory) / "voice.pth"
            model_path.write_bytes(b"test")
            settings = realtime_backend.RealtimeSettings.from_state(
                self._state(
                    model_path,
                    dpdfnet_enabled=True,
                    input_noise_mix=0.35,
                    input_noise_fade_ms=12.0,
                )
            )
            self.assertTrue(settings.dpdfnet_enabled)
            self.assertAlmostEqual(settings.input_noise_mix, 0.35)
            self.assertAlmostEqual(settings.input_noise_fade_ms, 12.0)

            runtime_state = realtime_backend._settings_to_state(settings)
            self.assertAlmostEqual(runtime_state["input_noise_mix"], 0.35)
            self.assertAlmostEqual(runtime_state["input_noise_fade_ms"], 12.0)
            self.assertFalse(
                realtime_backend._settings_need_restart(
                    settings, replace(settings, input_noise_mix=0.8)
                )
            )
            self.assertTrue(
                realtime_backend._settings_need_restart(
                    settings, replace(settings, dpdfnet_enabled=False)
                )
            )
            self.assertTrue(
                realtime_backend._settings_need_restart(
                    settings, replace(settings, audio_input="another input")
                )
            )
            self.assertTrue(
                realtime_backend._settings_need_restart(
                    settings, replace(settings, sample_rate=44100)
                )
            )

    def test_dpdfnet_uses_selected_cuda_device_only_when_requested(self):
        cb = realtime_backend.compute_backend
        with TemporaryDirectory() as directory:
            self._set_up_model_asset(directory)
            model_path = pathlib.Path(directory) / "voice.pth"
            model_path.write_bytes(b"test")
            settings = realtime_backend.RealtimeSettings.from_state(
                self._state(model_path, dpdfnet_enabled=True))
            engine = realtime_backend.HeadlessRealtimeEngine()
            engine.config = SimpleNamespace(device="cuda:2")
            engine.samplerate = 48000
            engine.block_frame = 4800
            with patch.object(realtime_backend, "create_dpdfnet_input_enhancer",
                              return_value=SimpleNamespace(is_ready=True)) as factory:
                for mode, enabled, expected in [(cb.CUDA, "1", "cuda:2"), (cb.CUDA, "0", None),
                                                (cb.CPU, "1", None), (cb.WINDOWS_ML, "1", None)]:
                    env = {cb.ENV_BACKEND: mode, cb.ENV_DPDFNET_CUDA: enabled, cb.ENV_BLOCKED: ""}
                    with patch.dict(os.environ, env):
                        engine._initialize_input_enhancer(settings)
                    self.assertEqual(factory.call_args.kwargs["cuda_device"], expected)

    def test_disabled_backend_does_not_construct_dpdfnet(self):
        with TemporaryDirectory() as directory:
            model_path = pathlib.Path(directory) / "voice.pth"
            model_path.write_bytes(b"test")
            settings = realtime_backend.RealtimeSettings.from_state(
                self._state(model_path, dpdfnet_enabled=False)
            )
            engine = realtime_backend.HeadlessRealtimeEngine()
            engine.samplerate = 48000
            engine.block_frame = 4800
            original = realtime_backend.create_dpdfnet_input_enhancer
            calls = []
            realtime_backend.create_dpdfnet_input_enhancer = (
                lambda **kwargs: calls.append(kwargs)
            )
            try:
                self.assertIsNone(engine._initialize_input_enhancer(settings))
            finally:
                realtime_backend.create_dpdfnet_input_enhancer = original
            self.assertEqual(calls, [])

    def test_unavailable_model_keeps_worker_disabled_and_records_reason(self):
        with TemporaryDirectory() as directory:
            self._set_up_model_asset(directory)
            model_path = pathlib.Path(directory) / "voice.pth"
            model_path.write_bytes(b"test")
            settings = realtime_backend.RealtimeSettings.from_state(
                self._state(model_path, dpdfnet_enabled=True)
            )
            engine = realtime_backend.HeadlessRealtimeEngine()
            engine.samplerate = 48000
            engine.block_frame = 4800

            class UnavailableEnhancer:
                is_ready = False
                last_error = "model missing"

                def __init__(self):
                    self.closed = False

                def close(self):
                    self.closed = True

            unavailable = UnavailableEnhancer()
            original = realtime_backend.create_dpdfnet_input_enhancer
            realtime_backend.create_dpdfnet_input_enhancer = lambda **kwargs: unavailable
            try:
                self.assertIsNone(engine._initialize_input_enhancer(settings))
            finally:
                realtime_backend.create_dpdfnet_input_enhancer = original
            self.assertTrue(unavailable.closed)
            self.assertEqual(engine._input_enhancer_startup_error, "model missing")
            self.assertEqual(engine.dpdfnet_status, "initialization_failed")
            self.assertFalse(settings.dpdfnet_enabled)
            self.assertFalse(hasattr(engine, "audio_worker"))

    def test_packaged_model_path_is_absolute_and_independent_of_working_directory(self):
        with TemporaryDirectory() as directory:
            expected = self._set_up_model_asset(directory)
            model_path = pathlib.Path(directory) / "voice.pth"
            model_path.write_bytes(b"test")
            settings = realtime_backend.RealtimeSettings.from_state(
                self._state(model_path, dpdfnet_enabled=True)
            )
            engine = realtime_backend.HeadlessRealtimeEngine()
            engine.samplerate = 48000
            engine.block_frame = 4800
            captured = []

            class ReadyEnhancer:
                is_ready = True

            original_factory = realtime_backend.create_dpdfnet_input_enhancer
            original_cwd = pathlib.Path.cwd()
            realtime_backend.create_dpdfnet_input_enhancer = (
                lambda **kwargs: captured.append(kwargs) or ReadyEnhancer()
            )
            try:
                os.chdir(directory)
                result = engine._initialize_input_enhancer(settings)
            finally:
                os.chdir(original_cwd)
                realtime_backend.create_dpdfnet_input_enhancer = original_factory
            self.assertIsNotNone(result)
            resolved = pathlib.Path(captured[0]["model_path"])
            self.assertTrue(resolved.is_absolute())
            self.assertTrue(resolved.is_file())
            self.assertEqual(resolved, expected)

    def test_stop_closes_the_owned_enhancer_without_a_block_queue(self):
        engine = realtime_backend.HeadlessRealtimeEngine()

        class Enhancer:
            def __init__(self):
                self.close_calls = 0

            def close(self):
                self.close_calls += 1

        enhancer = Enhancer()
        engine.input_enhancer = enhancer
        self.assertTrue(engine.stop())
        self.assertIsNone(engine.input_enhancer)
        self.assertEqual(enhancer.close_calls, 1)

    def test_stop_during_enabled_initialization_preserves_requested_state(self):
        engine = realtime_backend.HeadlessRealtimeEngine()
        settings = SimpleNamespace(dpdfnet_enabled=True)
        engine.settings = settings
        engine._dpdfnet_status = "disabled"

        self.assertTrue(engine.stop())
        self.assertEqual(engine.dpdfnet_status, "stopped")
        self.assertTrue(settings.dpdfnet_enabled)

    def test_release_closes_enhancer_once_without_worker_lifecycle(self):
        engine = realtime_backend.HeadlessRealtimeEngine()

        class Enhancer:
            def __init__(self):
                self.close_calls = 0

            def close(self):
                self.close_calls += 1

        enhancer = Enhancer()
        engine.input_enhancer = enhancer

        self.assertTrue(engine.release())
        self.assertIsNone(engine.input_enhancer)
        self.assertEqual(enhancer.close_calls, 1)

    def test_missing_dpdfnet_field_defaults_false_and_ignores_legacy_alias(self):
        with TemporaryDirectory() as directory:
            model_path = pathlib.Path(directory) / "voice.pth"
            model_path.write_bytes(b"test")
            state = self._state(model_path)
            state.pop("dpdfnet_enabled")
            state["input_noise_cancel"] = True
            settings = realtime_backend.RealtimeSettings.from_state(state)
            self.assertFalse(settings.dpdfnet_enabled)
            self.assertFalse(realtime_backend._settings_to_state(settings)["dpdfnet_enabled"])

    def test_missing_model_bypasses_without_calling_enhancer_factory(self):
        with TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            model_path = root / "voice.pth"
            model_path.write_bytes(b"test")
            settings = realtime_backend.RealtimeSettings.from_state(
                self._state(model_path, dpdfnet_enabled=True)
            )
            engine = realtime_backend.HeadlessRealtimeEngine()
            engine.settings = settings
            engine.samplerate = 48000
            engine.block_frame = 4800
            original_root = realtime_backend.PROJECT_ROOT
            original_factory = realtime_backend.create_dpdfnet_input_enhancer
            calls = []
            realtime_backend.PROJECT_ROOT = root
            realtime_backend.create_dpdfnet_input_enhancer = (
                lambda **kwargs: calls.append(kwargs)
            )
            try:
                self.assertIsNone(engine._initialize_input_enhancer(settings))
            finally:
                realtime_backend.PROJECT_ROOT = original_root
                realtime_backend.create_dpdfnet_input_enhancer = original_factory
            self.assertEqual(calls, [])
            self.assertEqual(engine.dpdfnet_status, "model_missing")
            self.assertFalse(settings.dpdfnet_enabled)
            self.assertIsNone(engine.input_enhancer)

    def test_twenty_enable_stop_cycles_leave_no_enhancer_instances(self):
        with TemporaryDirectory() as directory:
            self._set_up_model_asset(directory)
            model_path = pathlib.Path(directory) / "voice.pth"
            model_path.write_bytes(b"test")
            settings = realtime_backend.RealtimeSettings.from_state(
                self._state(model_path, dpdfnet_enabled=True)
            )
            engine = realtime_backend.HeadlessRealtimeEngine()
            engine.samplerate = 48000
            engine.block_frame = 4800
            original_factory = realtime_backend.create_dpdfnet_input_enhancer
            references = []
            thread_count_before = threading.active_count()
            tracemalloc.start()
            gc.collect()
            memory_before = tracemalloc.get_traced_memory()[0]

            class ReadyEnhancer:
                active = 0
                created = 0
                closed = 0

                def __init__(self):
                    type(self).active += 1
                    type(self).created += 1
                    self.is_ready = True
                    self.closed = False
                    self.fifo_depth_samples = 0
                    references.append(weakref.ref(self))

                def close(self):
                    if not self.closed:
                        self.closed = True
                        type(self).active -= 1
                        type(self).closed += 1
                        self.fifo_depth_samples = 0

            realtime_backend.create_dpdfnet_input_enhancer = lambda **kwargs: ReadyEnhancer()
            try:
                for _ in range(20):
                    cycle_settings = replace(settings, dpdfnet_enabled=True)
                    engine.settings = cycle_settings
                    engine.begin_operation()
                    engine.input_enhancer = engine._initialize_input_enhancer(
                        cycle_settings
                    )
                    self.assertIsNotNone(engine.input_enhancer)
                    self.assertEqual(ReadyEnhancer.active, 1)
                    self.assertTrue(engine.stop())
                    self.assertIsNone(engine.input_enhancer)
                    self.assertEqual(ReadyEnhancer.active, 0)
            finally:
                realtime_backend.create_dpdfnet_input_enhancer = original_factory
            gc.collect()
            memory_after = tracemalloc.get_traced_memory()[0]
            tracemalloc.stop()
            self.assertEqual(len(references), 20)
            self.assertTrue(all(reference() is None for reference in references))
            self.assertEqual(ReadyEnhancer.created, 20)
            self.assertEqual(ReadyEnhancer.closed, 20)
            self.assertEqual(ReadyEnhancer.active, 0)
            self.assertEqual(threading.active_count(), thread_count_before)
            self.assertLess(memory_after - memory_before, 1024 * 1024)

    def test_sample_rate_restart_rebuilds_exactly_one_enhancer(self):
        with TemporaryDirectory() as directory:
            self._set_up_model_asset(directory)
            model_path = pathlib.Path(directory) / "voice.pth"
            model_path.write_bytes(b"test")
            settings = realtime_backend.RealtimeSettings.from_state(
                self._state(model_path, dpdfnet_enabled=True)
            )
            engine = realtime_backend.HeadlessRealtimeEngine()
            captured = []
            active = []

            class ReadyEnhancer:
                is_ready = True

                def __init__(self):
                    self.closed = False
                    active.append(self)

                def close(self):
                    self.closed = True

            original_factory = realtime_backend.create_dpdfnet_input_enhancer
            realtime_backend.create_dpdfnet_input_enhancer = (
                lambda **kwargs: captured.append(kwargs) or ReadyEnhancer()
            )
            try:
                engine.settings = settings
                engine.samplerate = 48000
                engine.block_frame = 38400
                engine.input_enhancer = engine._initialize_input_enhancer(settings)
                first = engine.input_enhancer
                self.assertEqual(len(active), 1)
                self.assertTrue(engine.stop())
                self.assertTrue(first.closed)

                changed = replace(settings, sample_rate=44100)
                engine.settings = changed
                engine.samplerate = 44100
                engine.block_frame = 35280
                engine.input_enhancer = engine._initialize_input_enhancer(changed)
                second = engine.input_enhancer
                self.assertIsNot(first, second)
                self.assertEqual(len([item for item in active if not item.closed]), 1)
                self.assertTrue(engine.stop())
                self.assertTrue(second.closed)
            finally:
                realtime_backend.create_dpdfnet_input_enhancer = original_factory

            self.assertEqual(
                [item["sample_rate"] for item in captured], [48000, 44100]
            )

    def test_input_device_restart_rebuilds_exactly_one_enhancer(self):
        with TemporaryDirectory() as directory:
            self._set_up_model_asset(directory)
            model_path = pathlib.Path(directory) / "voice.pth"
            model_path.write_bytes(b"test")
            settings = realtime_backend.RealtimeSettings.from_state(
                self._state(model_path, dpdfnet_enabled=True)
            )
            engine = realtime_backend.HeadlessRealtimeEngine()
            active = []

            class ReadyEnhancer:
                is_ready = True

                def __init__(self):
                    self.closed = False
                    active.append(self)

                def close(self):
                    self.closed = True

            original_factory = realtime_backend.create_dpdfnet_input_enhancer
            realtime_backend.create_dpdfnet_input_enhancer = (
                lambda **kwargs: ReadyEnhancer()
            )
            try:
                engine.settings = settings
                engine.samplerate = 48000
                engine.block_frame = 38400
                engine.input_enhancer = engine._initialize_input_enhancer(settings)
                first = engine.input_enhancer
                self.assertTrue(engine.stop())
                self.assertTrue(first.closed)

                changed = replace(settings, audio_input="another input")
                engine.settings = changed
                engine.input_enhancer = engine._initialize_input_enhancer(changed)
                second = engine.input_enhancer
                self.assertIsNot(first, second)
                self.assertEqual(len([item for item in active if not item.closed]), 1)
                self.assertTrue(engine.stop())
                self.assertTrue(second.closed)
            finally:
                realtime_backend.create_dpdfnet_input_enhancer = original_factory

            self.assertEqual(len(active), 2)

    def test_running_toggle_restarts_the_single_stream_in_order(self):
        with TemporaryDirectory() as directory:
            model_path = pathlib.Path(directory) / "voice.pth"
            model_path.write_bytes(b"test")
            disabled = realtime_backend.RealtimeSettings.from_state(
                self._state(model_path, dpdfnet_enabled=False)
            )
            enabled_state = self._state(model_path, dpdfnet_enabled=True)
            events = []

            class FakeEngine:
                def __init__(self):
                    self.settings = disabled
                    self.streams = 1
                    self.max_streams = 1
                    self.dpdfnet_status = "disabled"

                @property
                def is_running(self):
                    return self.streams == 1

                def stop(self):
                    events.append("stop")
                    self.streams = 0
                    return True

                def begin_operation(self):
                    events.append("begin")

                def start(self, settings):
                    events.append("start")
                    if self.streams:
                        raise AssertionError("a second microphone stream was opened")
                    self.streams += 1
                    self.max_streams = max(self.max_streams, self.streams)
                    self.settings = settings
                    self.dpdfnet_status = (
                        "running" if settings.dpdfnet_enabled else "disabled"
                    )
                    return True

            controller = realtime_backend.RealtimeBackendController()
            controller._metrics_timer.stop()
            fake_engine = FakeEngine()
            controller.engine = fake_engine
            controller.update(enabled_state)
            controller._restart_timer.stop()
            self.assertIsNotNone(controller._pending_restart_settings)
            controller._restart_for_pending_settings()
            controller._thread.join(2.0)

            self.assertEqual(events[:3], ["stop", "begin", "start"])
            self.assertEqual(fake_engine.max_streams, 1)
            self.assertEqual(fake_engine.streams, 1)
            self.assertTrue(fake_engine.settings.dpdfnet_enabled)
            self.assertEqual(fake_engine.dpdfnet_status, "running")

if __name__ == "__main__":
    unittest.main()
