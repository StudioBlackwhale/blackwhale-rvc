"""Passthrough path: dry microphone signal with conversion timing, live toggle, no gate."""
import dataclasses
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "rvc_ui_layout_prototype"))
import realtime_backend as backend
from test_output_fanout import FakeAudio, FakeStream


def _block_engine(function):
    """Engine wired like test_output_latency's alignment test (CPU torch, no model)."""
    import torch
    engine = backend.HeadlessRealtimeEngine()
    engine.settings = SimpleNamespace(threhold=-70, rms_mix_rate=1.0, use_pv=False, f0method="rmvpe")
    engine.function = function
    engine.samplerate = 48000
    engine.zc = 480
    engine.block_frame = 4800
    engine.block_frame_16k = 1600
    engine.extra_frame = 24000
    engine.context_tail_frame = 1920
    engine.sola_buffer_frame = 1920
    engine.sola_search_frame = 480
    engine.channels = 2
    engine.config = SimpleNamespace(device="cpu")
    total = engine.extra_frame + engine.context_tail_frame + engine.sola_search_frame + engine.block_frame
    engine.input_wav = torch.arange(-total, 0, dtype=torch.float32)
    engine.input_wav_res = torch.zeros(160 * (total // engine.zc))
    engine.rms_buffer = np.zeros(4 * engine.zc, dtype=np.float32)
    engine.sola_buffer = torch.zeros(engine.sola_buffer_frame)
    engine.sola_den_kernel = torch.ones(1, 1, engine.sola_buffer_frame)
    engine.fade_in_window = torch.ones(engine.sola_buffer_frame)
    engine.fade_out_window = torch.zeros(engine.sola_buffer_frame)
    engine.resampler = object()
    engine.resampler2 = None
    engine.output_denoiser = MagicMock(side_effect=AssertionError("output denoiser must be skipped"))
    engine.skip_head = engine.extra_frame // engine.zc
    engine.return_length = (engine.block_frame + engine.sola_buffer_frame + engine.sola_search_frame) // engine.zc
    # Identity "model": conversion and passthrough must then produce identical alignment.
    engine.rvc = SimpleNamespace(infer=MagicMock(side_effect=lambda *args:
        engine.input_wav[engine.extra_frame:engine.extra_frame + engine.return_length * engine.zc].clone()))
    engine._run_resampler = MagicMock(side_effect=lambda _, __, audio: torch.zeros(160 * (audio.shape[-1] // engine.zc)))
    return engine


def _run_block(engine, source):
    import torch
    import torch.nn.functional as functional
    with patch.multiple(backend, torch=torch, F=functional, np=np), \
            patch.object(torch, "argmax", return_value=torch.tensor(240)), \
            patch.object(backend.sys, "platform", "win32"):
        return engine._process_rvc_block(source, engine.settings)


class PassthroughBlockTests(unittest.TestCase):
    def test_passthrough_skips_model_and_keeps_conversion_timing(self):
        source = np.arange(4800, dtype=np.float32)
        converted = _block_engine("vc")
        converted.output_denoiser = None
        expected = _run_block(converted, source)
        dry = _block_engine("im")
        output = _run_block(dry, source)
        dry.rvc.infer.assert_not_called()
        dry.output_denoiser.assert_not_called()
        np.testing.assert_array_equal(output, expected)
        self.assertEqual(dry._sola_offset, converted._sola_offset)
        # The model's 16 kHz input history keeps moving so conversion can resume.
        dry._run_resampler.assert_called_once()

    def test_noise_gate_mutes_conversion_input_but_not_passthrough(self):
        quiet = np.full(4800, 0.001, dtype=np.float32)  # about -60 dBFS
        results = {}
        for function in ("vc", "im"):
            engine = _block_engine(function)
            engine.output_denoiser = None
            engine.settings.threhold = -30
            engine.input_wav.zero_()
            _run_block(engine, quiet.copy())
            results[function] = engine.input_wav[-4800:].numpy().copy()
            np.testing.assert_array_equal(engine.rms_buffer, quiet[-4 * engine.zc:])
        # The gate decides the newest half frame on the next block (existing behaviour).
        self.assertTrue(np.all(results["vc"][:-240] == 0))
        np.testing.assert_allclose(results["im"], 0.001)

    def test_function_is_read_once_per_block(self):
        engine = _block_engine("im")
        engine.output_denoiser = None
        original = engine._run_resampler.side_effect

        def flip(*args):
            engine.function = "vc"  # toggled by another thread mid-block
            return original(*args)

        engine._run_resampler.side_effect = flip
        _run_block(engine, np.zeros(4800, dtype=np.float32))
        engine.rvc.infer.assert_not_called()
        self.assertEqual(engine.function, "vc")


class PassthroughSettingsTests(unittest.TestCase):
    def setUp(self):
        self.audio = FakeAudio()
        self.patch = patch.object(backend, "sd", self.audio)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        model = Path(self.temp.name) / "test.pth"
        model.touch()
        self.state = {"model_path": str(model), "audio_input": "Mic", "audio_output": "Main"}

    def test_off_by_default_and_read_from_runtime_state(self):
        self.assertFalse(backend.RealtimeSettings.from_state(self.state).passthrough)
        self.assertTrue(backend.RealtimeSettings.from_state(dict(self.state, passthrough=True)).passthrough)
        on = backend.RealtimeSettings.from_state(dict(self.state, passthrough=True))
        self.assertEqual(backend.HeadlessRealtimeEngine._function_for_settings(on), "im")
        off = dataclasses.replace(on, passthrough=False)
        self.assertEqual(backend.HeadlessRealtimeEngine._function_for_settings(off), "vc")

    def test_toggle_never_reloads_model_or_reopens_audio(self):
        settings = backend.RealtimeSettings.from_state(self.state)
        toggled = dataclasses.replace(settings, passthrough=True)
        self.assertNotIn("passthrough", backend.STRUCTURAL_SETTING_FIELDS)
        self.assertNotIn("passthrough", backend.PREPARED_SETTING_FIELDS)
        self.assertFalse(backend._settings_need_restart(settings, toggled))
        self.assertEqual(backend._settings_signature(settings), backend._settings_signature(toggled))

    def test_logging_passthrough_does_not_drop_an_audio_block(self):
        engine = backend.HeadlessRealtimeEngine()
        engine.settings = backend.RealtimeSettings.from_state(self.state)
        engine.stream = FakeStream()
        engine.stream.start()
        engine._running = engine._stream_started = True
        engine.samplerate, engine.block_frame, engine.channels = 192000, 57600, 2
        engine._process_rvc_block = lambda mono, _: np.repeat(mono[:, None], 2, axis=1)
        self.addCleanup(engine.stop)
        source = np.full((engine.block_frame, 2), .25, np.float32)
        actual = np.empty_like(source)

        def on_log(message, *args):
            if message != "Passthrough %s":
                return
            # Deliver the callback while the logger still occupies the settings thread.
            worker = threading.Thread(target=engine.audio_callback,
                                      args=(source, actual, len(source), None, None))
            worker.start()
            worker.join(3)
            self.assertFalse(worker.is_alive())

        with patch.object(backend, "np", np), patch.object(backend._logger, "info", side_effect=on_log) as log:
            for enabled in (True, False):
                with self.subTest(passthrough=enabled):
                    actual.fill(np.nan)
                    engine.update_settings(dataclasses.replace(engine.settings, passthrough=enabled))
                    log.assert_any_call("Passthrough %s", "enabled" if enabled else "disabled")
                    self.assertEqual(engine._processing_lock_silence_samples, 0)
                    np.testing.assert_array_equal(actual, source)

    def test_live_update_switches_path_without_touching_streams(self):
        settings = backend.RealtimeSettings.from_state(self.state)
        engine = backend.HeadlessRealtimeEngine()
        engine.settings = settings
        engine.stream = FakeStream()
        engine.stream.start()
        main = engine.stream
        engine._running = True
        engine._stream_started = True
        engine.rvc = SimpleNamespace(change_key=MagicMock(), change_formant=MagicMock())
        self.addCleanup(engine.stop)
        for enabled in (True, False, True):
            new = dataclasses.replace(engine.settings, passthrough=enabled)
            engine.update_settings(new)
            self.assertEqual(engine.function, "im" if enabled else "vc")
            self.assertIs(engine.stream, main)
        self.assertEqual(main.starts, 1)
        engine.rvc.change_key.assert_not_called()
        engine.rvc.change_formant.assert_not_called()


if __name__ == "__main__":
    unittest.main()
