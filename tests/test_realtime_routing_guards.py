"""Realtime routing must remain safe while model changes are pending or rejected."""
from pathlib import Path
import os
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, MagicMock, patch

import numpy as np
from PySide6.QtCore import QCoreApplication
import realtime_backend as rb


class RoutingGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.model = Path(self.temp.name) / "voice.pth"
        self.model.touch()
        self.state = dict(model_path=str(self.model), audio_input="mic", audio_output="main",
                          passthrough=True, parameters={"サンプリング長さ": .30})
        self.c = rb.RealtimeBackendController()
        self.c._metrics_timer.stop()
        self.c._diagnostics = Mock()
        self.c._diagnostics.bind.side_effect = lambda f, _: f
        self.addCleanup(self.c.shutdown)
        self.e = e = self.c.engine
        e.settings = rb.RealtimeSettings.from_state(self.state)
        e.samplerate, e.block_frame, e.channels = 48000, 14400, 1
        e.function = "im"
        e.stream = Mock(active=True)
        e._stream_started = e._running = True
        e._process_rvc_block = Mock(side_effect=lambda mono, _: mono[:, None])
        e._emit_metrics = Mock()

    def audio(self):
        data = np.ones((14400, 1), dtype=np.float32)
        out = np.empty_like(data)
        with patch.object(rb, "np", np):
            self.e.audio_callback(data, out, len(data), None, None)
        self.assertIsNone(self.e.take_runtime_error())
        return out

    def test_missing_model_still_allows_muting_and_closing_both_routes(self):
        self.model.unlink()
        self.e.monitor_output = Mock()
        self.e.settings.monitor_enabled = True
        self.c.update(dict(self.state, output_mode="off", output_muted=True, passthrough=False))
        self.assertFalse(self.e.settings.output_enabled or self.e.settings.monitor_enabled)
        self.assertTrue(self.e.settings.output_muted)
        self.assertEqual(self.e.function, "vc")
        self.e.monitor_output.set_enabled.assert_called_with(False)
        np.testing.assert_array_equal(self.audio(), 0)
        self.e.monitor_output.feed.assert_not_called()
        self.c.update(self.state)
        np.testing.assert_array_equal(self.audio(), 0)

    def test_missing_index_does_not_bypass_protection(self):
        self.c.update(dict(self.state, index_path=str(self.model.with_suffix(".index")),
                           parameters={"Index使用率": .25}, input_muted=True))
        self.assertTrue(self.e.settings.input_muted)
        np.testing.assert_array_equal(self.audio(), 0)

    def test_invalid_winml_algorithm_cannot_block_mute(self):
        with patch.dict(os.environ, {rb.compute_backend.ENV_BACKEND: "winml"}):
            self.c.update(dict(self.state, algorithm="harvest", output_muted=True))
            self.assertEqual(self.e.settings.f0method, "rmvpe")
            np.testing.assert_array_equal(self.audio(), 0)
            self.c.update(self.state)
            np.testing.assert_array_equal(self.audio(), 1)

    def test_restart_debounce_does_not_defer_mute(self):
        new = dict(self.state, parameters={"サンプリング長さ": .50})
        self.c.update(new)
        self.assertTrue(self.c._restart_timer.isActive())
        self.c.update(dict(new, output_muted=True, passthrough=False))
        self.assertTrue(self.e.settings.output_muted)
        self.assertFalse(self.e.settings.passthrough)
        self.assertEqual(self.e.settings.block_time, .30)
        self.assertEqual(self.c._pending_restart_settings.block_time, .50)
        np.testing.assert_array_equal(self.audio(), 0)

    def test_block_already_in_progress_cannot_deliver_revoked_dry_voice(self):
        def revoke(mono, settings):
            self.e.restrict_routes(dict(self.state, passthrough=False))
            return mono[:, None]
        self.e._process_rvc_block.side_effect = revoke
        np.testing.assert_array_equal(self.audio(), 0)

    def test_late_veto_during_monitor_copy_blocks_main_output(self):
        e = self.e
        for edit in (dict(output_muted=True), dict(output_enabled=False), dict(passthrough=False)):
            with self.subTest(edit=edit):
                state = dict(self.state, monitor_enabled=True)
                e.settings = rb.RealtimeSettings.from_state(state)
                e.function = "im"
                e.restrict_routes(state)
                e.monitor_output = Mock()
                e.monitor_output.feed.side_effect = lambda audio, **timing: e.restrict_routes(dict(state, **edit))
                np.testing.assert_array_equal(self.audio(), 0)
                e.monitor_output.feed.assert_called_once()

    def test_mute_during_gain_calculation_blocks_main_output(self):
        self.e.settings.output_gain_db = 1.0
        original = np.clip
        def clip(*args, **kwargs):
            result = original(*args, **kwargs)
            self.e.restrict_routes(dict(self.state, output_muted=True))
            return result
        with patch.object(np, "clip", side_effect=clip) as clipping:
            np.testing.assert_array_equal(self.audio(), 0)
            clipping.assert_called_once()

    def test_merged_start_controls_reach_first_callback(self):
        e = self.e
        e._running = e._stream_started = False
        e.stream = None
        entered, resume = threading.Event(), threading.Event()
        applied = []
        def prepare(settings, warmup):
            e.settings = settings
            e.rvc = Mock(adaptive_f0_runtime=None)
            entered.set()
            return resume.wait(5)
        def start():
            applied.append((e.function, e.settings.output_muted))
            e._running = True
            e.stream = Mock()
            return True
        with patch.object(e, 'prepare', side_effect=prepare), patch.object(e, 'start_stream', side_effect=start):
            self.c.start(self.state)
            try:
                self.assertTrue(entered.wait(3))
                self.c.update(dict(self.state, passthrough=False, output_muted=True))
            finally:
                resume.set()
                self.c._thread.join(5)
        self.assertEqual(applied, [("vc", True)])
        np.testing.assert_array_equal(self.audio(), 0)


class WarmupTests(unittest.TestCase):
    def test_gate_and_cpu_device(self):
        for device in ("cuda:1", "cpu"):
            e = rb.HeadlessRealtimeEngine()
            e.rvc = Mock()
            e.config = SimpleNamespace(device=device)
            e.samplerate, e.block_frame, e.zc = 48000, 14400, 480
            e.block_frame_16k, e.skip_head, e.return_length = 4800, 10, 35
            e.input_wav_res = Mock()
            e.resampler, e.resampler2 = Mock(), None
            calls = []
            fake = MagicMock()
            fake.zeros.side_effect = lambda n, **kw: np.zeros(n)
            with patch.object(rb, 'torch', fake), patch.object(e, '_run_resampler',
                        side_effect=lambda _, key, a: calls.append(key)):
                e._warmup_vc(SimpleNamespace(model_path="unused", f0method="rmvpe", use_pv=False))
            self.assertEqual(calls[0], "realtime-input-48000-15360")
            if device == "cpu":
                self.assertFalse(fake.cuda.mock_calls)
            else:
                self.assertIn("realtime-input-48000-16320", calls)
                fake.cuda.synchronize.assert_called_once_with(device)
