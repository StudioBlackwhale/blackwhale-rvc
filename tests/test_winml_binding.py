"""The opt-in realtime path owns resources outside audio callbacks and device handles."""
from concurrent.futures import CancelledError
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from threading import Event, Thread
from unittest.mock import Mock, patch

import numpy as np
import torch
import torchaudio.transforms as tat
import realtime_backend as rb
from infer.lib import rtrvc
from infer.modules.onnx import realtime_binding as binding


class BindingTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.path = Path(scratch.name) / "목소리.pth"
        self.path.touch()
        self.settings = replace(rb.RealtimeSettings.from_state(dict(
            audio_input="mic", audio_output="out", model_path=str(self.path))),
            formant=.5, block_time=.75, extra_time=3., fade_time=.04, lookahead_time=.16,
            rms_mix_rate=1., dpdfnet_enabled=False, output_noise_reduce=False, use_pv=False)
        self.config = SimpleNamespace(is_half=False, device="cpu", use_jit=False)
        self.synth = SimpleNamespace(sample_rate=40000, close=Mock(), infer=Mock(side_effect=self.infer))
        self.hubert = SimpleNamespace(close=Mock(), extract_features=Mock(
            return_value=(torch.zeros(1, 197, 768),)))
        self.pitch = SimpleNamespace(close=Mock(), infer_from_audio=Mock(
            side_effect=lambda audio, thred: np.ones(len(audio) // 160 + 1, dtype=np.float32) * 220))
        self.backend = SimpleNamespace(
            cache_root=self.path.parent, device_id=2,
            prepare_shared=Mock(return_value=(self.hubert, self.pitch)))
        self.timing = rb.RealtimeTiming.from_seconds(16000, .75, 3., .04, .16)
        for obj in self.synth, self.pitch, self.hubert:
            obj.session = SimpleNamespace(device={"LUID": "selected"})
        device = patch("infer.modules.onnx.winml_session.device_info", return_value={"LUID": "selected"})
        self.lookup = device.start()
        self.addCleanup(device.stop)
        p = patch("infer.modules.onnx.realtime_runtime.prepare_realtime", return_value=self.synth)
        self.prepare = p.start()
        self.addCleanup(p.stop)

    def infer(self, features, lengths, pitch, hz, speaker, head, length, adjusted):
        self.assertEqual(tuple(features.shape), (1, 396, 768))
        self.assertEqual((int(lengths.item()), int(head.item()), int(length.item()), int(adjusted.item())),
                         (396, 300, 80, 83))
        self.assertEqual(int(speaker.item()), 0)
        self.assertEqual(tuple(hz.shape), (1, 396))
        return (torch.full((1, 1, 83 * 400), .1),)

    def build(self, cancel=lambda: False):
        return binding.prepare_binding(self.backend, Path("assets"), self.settings,
                                       self.config, self.timing, cancel=cancel)

    def engine(self):
        patcher = patch.multiple(rb, torch=torch, np=np, F=torch.nn.functional,
                                 rvc_for_realtime=rtrvc, tat=tat)
        patcher.start()
        self.addCleanup(patcher.stop)
        engine = rb.HeadlessRealtimeEngine(windows_ml=self.backend)
        engine.config = self.config
        engine.settings = self.settings
        engine.get_device_samplerate = lambda: 48000
        engine.get_device_channels = lambda: 2
        engine._select_stream_samplerate = lambda _: 48000
        self.addCleanup(engine.release)
        return engine

    def test_formant_does_not_change_encoder_context(self):
        for rate in (16000, 40000, 44100, 48000, 192000):
            t = rb.RealtimeTiming.from_seconds(rate, .75, 3., .04, .16)
            self.assertEqual(binding.synthesis_shape(t, .5), (396, 300, 80, 83))
            self.assertEqual(binding.synthesis_shape(t, 0), (396, 300, 80, 80))

    def test_cpu_and_cuda_paths_stay_opt_in(self):
        engine = rb.HeadlessRealtimeEngine()
        with patch.object(engine, "_prepare_vc", return_value=True) as regular:
            self.assertTrue(engine._start_vc(self.settings, False, True))
            regular.assert_called_once_with(self.settings, False, True)
        self.prepare.assert_not_called()

    def test_reject_unsupported_before_opening_any_session(self):
        for value in ("fcpe", "pm", "harvest", "crepe"):
            with self.assertRaisesRegex(ValueError, "RMVPE"):
                binding.validate_settings(replace(self.settings, f0method=value))
        for field, value in (("device", "cuda:0"), ("is_half", True), ("use_jit", True)):
            with patch.object(self.config, field, value), self.assertRaises(ValueError):
                self.build()
        self.prepare.assert_not_called()

    def test_cancel_before_or_during_shared_session_creation(self):
        with self.assertRaises(CancelledError):
            self.build(lambda: True)
        self.prepare.assert_not_called()
        with self.assertRaises(CancelledError):
            self.build(lambda: self.backend.prepare_shared.called)
        for obj in self.pitch, self.hubert, self.synth:
            obj.close.assert_called_once()

    def test_mixed_device_generations_abort_preparation(self):
        self.hubert.session.device = {"LUID": "replacement"}
        with self.assertRaisesRegex(RuntimeError, "adapter changed"):
            self.build()
        for obj in self.pitch, self.hubert, self.synth:
            obj.close.assert_called_once()

    def test_ort_cpu_never_looks_up_dxgi(self):
        self.backend.device_id = None
        prepared = self.build()
        prepared.close()
        self.lookup.assert_not_called()

    def test_failed_shared_session_retires_synth(self):
        self.backend.prepare_shared.side_effect = RuntimeError("encoder failed")
        with self.assertRaisesRegex(RuntimeError, "encoder failed"):
            self.build()
        self.synth.close.assert_called_once()

    def test_queued_stop_is_observed_before_warmup(self):
        engine = self.engine()

        def synth(*args, **kwargs):
            engine.stop()
            self.assertTrue(kwargs["cancel"]())
            return self.synth

        self.prepare.side_effect = synth
        self.assertFalse(engine._start_vc(self.settings, False, True))
        self.synth.close.assert_called_once()
        self.backend.prepare_shared.assert_not_called()
        self.assertIsNone(engine.rvc)
        self.assertIsNone(engine._prepared_signature)

    def test_failed_warmup_closes_each_session(self):
        engine = self.engine()
        engine._warmup_vc = Mock(side_effect=ValueError("test"))
        with self.assertRaisesRegex(ValueError, "test"):
            engine._start_vc(self.settings, False, True)
        self.assertFalse(engine.is_prepared_for(self.settings))
        for obj in self.pitch, self.hubert, self.synth:
            obj.close.assert_called_once()

    def test_model_replaced_during_export_invalidates_preparation(self):
        engine = self.engine()

        def synth(*args, **kwargs):
            self.path.write_bytes(b"changed")
            return self.synth

        self.prepare.side_effect = synth
        with self.assertRaisesRegex(rb.BackendError, "changed"):
            engine._start_vc(self.settings, False, False)
        self.assertIsNone(engine.rvc)
        self.synth.close.assert_called_once()

    def test_release_waits_for_in_flight_processing(self):
        engine = self.engine()
        self.assertTrue(engine._start_vc(self.settings, False, False))
        engine._running = True
        active, resume, done = Event(), Event(), Event()
        sample = np.ones((engine.block_frame, 2), dtype=np.float32)

        def in_flight(block, settings):
            active.set()
            if not resume.wait(8):
                raise RuntimeError("release test timed out")
            return sample.copy()

        def release():
            engine.release()
            done.set()

        engine._process_rvc_block = in_flight
        callback = Thread(target=engine.audio_callback,
                          args=(sample, np.empty_like(sample), len(sample), None, None))
        worker = Thread(target=release)
        callback.start()
        try:
            self.assertTrue(active.wait(8))
            worker.start()
            self.assertTrue(engine._cancel_event.wait(8))
            self.assertFalse(done.is_set())
            for obj in self.pitch, self.hubert, self.synth:
                obj.close.assert_not_called()
        finally:
            resume.set()
            callback.join(8)
            if worker.ident is not None:
                worker.join(8)
        self.assertTrue(done.is_set())
        for obj in self.pitch, self.hubert, self.synth:
            obj.close.assert_called_once()

    def test_prepared_sessions_are_reused_through_callback_and_released_once(self):
        engine = self.engine()
        with patch.object(rtrvc, "load_hubert", side_effect=AssertionError("torch encoder")), \
             patch.object(rtrvc, "get_synthesizer", side_effect=AssertionError("torch synth")):
            self.assertTrue(engine._start_vc(self.settings, False, True))
            self.assertTrue(engine.is_prepared_for(self.settings))
            self.assertTrue(engine.prepare(self.settings))
            self.assertEqual(self.prepare.call_args.kwargs["device_id"], 2)
            self.assertEqual(self.synth.infer.call_count, 1)
            for change in (dict(formant=1.), dict(block_time=.2), dict(f0method="fcpe")):
                with self.assertRaises(rb.BackendError):
                    engine.update_settings(replace(self.settings, **change), prepared=True)
            self.assertEqual(engine.settings, self.settings)
            engine._running = True
            with self.assertRaisesRegex(rb.BackendError, "Stop"):
                engine._start_vc(self.settings, False, False)
            block = np.full((engine.block_frame, 2), .1, dtype=np.float32)
            output = np.zeros_like(block)
            with patch.object(rtrvc, "Resample", side_effect=AssertionError("callback resampler")):
                engine.audio_callback(block, output, len(block), None, None)
            self.assertIsNone(engine.take_runtime_error())
            self.assertTrue(np.isfinite(output).all())
            self.assertGreater(float(np.max(np.abs(output))), .01)
            self.assertEqual(engine._final_output_total_samples, engine.block_frame)
            self.assertEqual(engine._processing_lock_misses, 0)
        self.assertEqual(self.synth.infer.call_count, 2)
        self.prepare.assert_called_once()
        self.backend.prepare_shared.assert_called_once()
        self.assertTrue(engine.release())
        self.assertTrue(engine.release())
        for obj in self.pitch, self.hubert, self.synth:
            obj.close.assert_called_once()
