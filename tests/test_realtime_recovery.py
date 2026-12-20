"""Realtime failure boundaries. No audio endpoints, worker GPU or real models."""
from dataclasses import replace
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PySide6.QtWidgets import QApplication

from configs import compute_backend as cb
import realtime_backend as rb


class RealtimeRecovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {cb.ENV_BACKEND: cb.CPU}))
        os.environ.pop(cb.ENV_BLOCKED, None)
        self.enterContext(patch.object(cb, "_pending_failure", None))
        self.enterContext(patch.object(rb, "np", np))
        self.enterContext(patch.object(rb, "get_diagnostics", return_value=Mock()))
        self.enterContext(patch.object(rb, "sd"))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(rb, "PROJECT_ROOT", self.root))
        voice = self.root / "shared.pth"
        voice.touch()
        self.state = dict(model_path=str(voice), audio_input="Mic", audio_output="Old speaker",
                          output_mode="both", preset_id="a", algorithm="rmvpe")
        self.c = rb.RealtimeBackendController()
        self.c._metrics_timer.stop()
        self.addCleanup(self.c.deleteLater)
        self.addCleanup(self.c._restart_timer.stop)
        self.e = self.c.engine
        self.addCleanup(self.e.stop)
        self.e.settings = rb.RealtimeSettings.from_state(self.state)
        self.e.samplerate, self.e.block_frame, self.e.channels = 48000, 480, 2
        self.e.stream = Mock(active=True)
        self.e._running = self.e._stream_started = True
        self.errors = []
        self.c.error.connect(self.errors.append)

    def callback(self):
        value = np.full((480, 2), .2, dtype=np.float32)
        out = np.full_like(value, np.nan)
        self.e.audio_callback(value, out, len(value), None, None)
        return out

    def test_denoiser_failure_only_disables_denoising_on_latest_request(self):
        new = self.root / "new.pth"
        new.touch()
        self.e.settings.dpdfnet_enabled = True
        self.e.input_enhancer = Mock(latency_seconds=.1)
        self.e.input_enhancer.take_failure.return_value = "failed"
        self.c.update(dict(self.state, audio_output="New speaker", model_path=str(new),
                           preset_id="b", dpdfnet_enabled=True))
        requested = self.c._pending_restart_settings
        self.assertIsNotNone(requested)
        self.c._flush_metrics()
        with patch.object(self.c, "_submit_model_request") as submit:
            self.c._restart_for_pending_settings()
        expected = replace(requested, dpdfnet_enabled=False)
        self.assertEqual(submit.call_args.args[0], expected)
        self.assertEqual(rb._settings_to_state(expected)["preset_id"], "b")
        self.assertTrue(requested.dpdfnet_enabled)

    def test_restart_timer_never_overrides_a_newer_model_worker(self):
        self.c.update(dict(self.state, audio_output="New speaker"))
        self.c._model_worker_active = True
        with patch.object(self.c, "_submit_model_request") as submit:
            self.c._restart_for_pending_settings()
        submit.assert_not_called()
        self.assertIsNone(self.c._pending_restart_settings)

    def test_nonfinite_block_is_rejected_before_monitor_and_main(self):
        for sample in (np.nan, np.inf, -np.inf):
            with self.subTest(sample=sample):
                self.e.begin_operation()
                self.e._running = True
                self.e.monitor_output = Mock()
                block = np.full((480, 2), .1, dtype=np.float32)
                block[-1, -1] = sample
                self.e._process_rvc_block = Mock(return_value=block)
                np.testing.assert_array_equal(self.callback(), 0)
                self.e.monitor_output.feed.assert_not_called()
                self.assertIn("音声データ", self.e.take_runtime_error())
                self.assertFalse(self.e.is_running)

    def test_valid_output_is_unchanged(self):
        self.e.monitor_output = Mock()
        block = np.full((480, 2), .1, dtype=np.float32)
        self.e._process_rvc_block = Mock(return_value=block)
        np.testing.assert_array_equal(self.callback(), block)
        np.testing.assert_array_equal(self.e.monitor_output.feed.call_args.args[0], block)
        self.assertIsNone(self.e.take_runtime_error())

    def test_failure_is_delivered_to_ui_after_the_stream_starts(self):
        self.e.stop()
        states = []
        self.c.dpdfnet_status_changed.connect(states.append)
        self.enterContext(patch.object(self.e, "_validate_stream_settings", return_value=None))
        self.enterContext(patch.object(rb, "create_dpdfnet_input_enhancer",
                                       return_value=Mock(is_ready=False, last_error="init failed")))
        asset = self.root / "assets/dpdfnet/dpdfnet2_48khz_hr.onnx"
        for expected in ("model_missing", "initialization_failed"):
            if expected == "initialization_failed":
                asset.parent.mkdir(parents=True)
                asset.touch()
            self.e.begin_operation()
            self.e.settings = replace(self.e.settings, dpdfnet_enabled=True, monitor_enabled=False)
            self.assertTrue(self.e.start_stream())
            self.c._finish_model_request(self.c._model_generation, True, True, "")
            self.assertEqual(states[-1], expected)
            self.assertTrue(self.e._input_enhancer_startup_error)
            self.e.stop()

    def test_gpu_failure_is_recorded_and_model_released_on_control_thread(self):
        os.environ[cb.ENV_BACKEND] = cb.CUDA
        self.e.rvc = object()
        self.e._prepared_signature = ("old",)
        self.e._process_rvc_block = Mock(side_effect=RuntimeError("CUDA out of memory"))
        called = []
        original = cb.record_device_failure

        def record(error):
            called.append(threading.get_ident())
            original(error)

        with patch.object(cb, "record_device_failure", side_effect=record):
            output = []
            thread = threading.Thread(target=lambda: output.append(self.callback()))
            thread.start()
            thread.join(5)
            self.assertFalse(thread.is_alive())
            np.testing.assert_array_equal(output[0], 0)
            self.assertFalse(called)
            self.assertIsNone(cb.take_failure())
            self.assertFalse(self.e.begin_operation())
            self.c._flush_metrics()
        self.assertEqual(called, [threading.get_ident()])
        self.assertIn("CUDA out of memory", cb.take_failure())
        self.assertIsNone(self.e.rvc)
        self.assertIsNone(self.e._prepared_signature)
        self.assertIn("CUDA out of memory", self.errors[-1])

    def test_onnx_failure_waits_for_native_owner_then_releases_binding(self):
        os.environ[cb.ENV_BACKEND] = cb.WINDOWS_ML
        self.e._windows_ml = object()
        binding = self.e._winml_binding = Mock()
        self.e._process_rvc_block = Mock(side_effect=cb.ComputeUnavailableError("backend lost"))
        self.c._model_worker_active = True
        self.callback()
        self.c._flush_metrics()
        binding.close.assert_not_called()
        self.c._model_worker_active = False
        self.c._flush_metrics()
        binding.close.assert_called_once()
        self.assertIsNone(self.e._winml_binding)
        self.assertEqual(cb.take_failure(), "backend lost")

    def test_unrelated_audio_error_does_not_retire_model_or_offer_cpu(self):
        os.environ[cb.ENV_BACKEND] = cb.CUDA
        owner = self.e.rvc = object()
        self.e._process_rvc_block = Mock(side_effect=RuntimeError("wrong block length"))
        self.callback()
        self.c._flush_metrics()
        self.assertIs(self.e.rvc, owner)
        self.assertIsNone(cb.take_failure())
        self.assertTrue(self.errors)

    def test_extractor_and_formant_use_worker_but_pitch_stays_live(self):
        with patch.object(self.e, "update_settings") as hot:
            for state in (dict(self.state, algorithm="fcpe"),
                          dict(self.state, parameters={"音色": .75})):
                self.c.update(state)
                self.assertTrue(self.c._restart_timer.isActive())
                self.assertEqual(self.c._pending_restart_settings, rb.RealtimeSettings.from_state(state))
                hot.assert_not_called()
            self.c.update(dict(self.state, parameters={"ピッチ": 14}))
            self.assertFalse(self.c._restart_timer.isActive())
            hot.assert_called_once()
