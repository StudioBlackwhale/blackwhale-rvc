"""Exercise the ONNX GPU file binding and session ownership without external hardware."""
from concurrent.futures import CancelledError, ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
import os
from configs import compute_backend as cb
from unittest.mock import Mock, patch

import numpy as np
import torch

from file_conversion import FileConversionEngine, FileSettings, FileConversionAborted, FileConversionError
from infer.modules.onnx import winml_session as ws
from infer.modules.onnx.winml_backend import FileSynth, WindowsML


class SessionTests(unittest.TestCase):
    def test_device_is_hardware_and_mapped_by_explicit_index(self):
        fake = Mock()
        fake.get_ep_devices.return_value = [SimpleNamespace(
            ep_name="AMDGPUExecutionProvider", ep_metadata={"hip_ordinal": str(1 - i), "arch": "gfx1100"},
            device=SimpleNamespace(type=fake.OrtHardwareDeviceType.GPU, vendor_id=cb.VENDOR_AMD,
                                   device_id=123, metadata={"DxgiAdapterNumber": str(i),
                                           "Description": "same", "LUID": str(i+10)}))
            for i in (1, 0)]
        adapters = [SimpleNamespace(name="same", vendor_id=cb.VENDOR_AMD, software=False) for _ in range(2)]
        with patch("configs.compute_backend.enumerate_adapters", return_value=adapters), \
                patch.object(ws.vendor_ep, "_register", return_value="1"):
            self.assertEqual(ws.device_info(1, fake)["LUID"], "11")
            adapters[1].software = True
            for index in (1, 3):
                with self.assertRaises(cb.ComputeUnavailableError):
                    ws.device_info(index, fake)
            for index in (True, -1):
                with self.assertRaises(ValueError):
                    ws.device_info(index, fake)
            adapters[0].name = "other"
            with self.assertRaises(cb.ComputeUnavailableError):
                ws.device_info(0, fake)

    def test_adapter_failure_routes_to_cpu_offer_but_invalid_input_does_not(self):
        fake = Mock()
        fake.get_ep_devices.return_value = []
        available = [SimpleNamespace(name='adapter', vendor_id=cb.VENDOR_INTEL, software=False)]
        with patch.dict(os.environ, {cb.ENV_BACKEND: cb.WINDOWS_ML, cb.ENV_BLOCKED: ""}), \
                patch.object(cb, "_pending_failure", None), \
                patch.object(ws.vendor_ep, "_register", return_value="1"), \
                patch.object(cb, "enumerate_adapters", return_value=available):
            cb.record_device_failure(ValueError("Invalid synthesis output"))
            self.assertIsNone(cb.take_failure())
            with self.assertRaises(cb.ComputeUnavailableError) as caught:
                ws.device_info(0, fake)
            cb.record_device_failure(caught.exception)
            self.assertTrue(os.environ[cb.ENV_BLOCKED])
            self.assertTrue(cb.take_failure())
            self.assertIsNone(cb.take_failure())

    def test_cpu_substitution_is_rejected(self):
        import onnxruntime as ort
        opened = Mock()
        opened.get_providers.return_value = ["CPUExecutionProvider"]
        device = {"LUID": "A", "provider": ws.vendor_ep.INTEL, "version": "1"}
        with patch.object(ws.vendor_ep, "resolve", return_value=(device, Mock(), {})), \
                patch.object(ort, "SessionOptions"), \
                patch.object(ort, "InferenceSession", return_value=opened):
            with self.assertRaisesRegex(cb.ComputeUnavailableError, "requested provider"):
                ws.open_session("file.onnx", 0)
            opened.disable_fallback.assert_called_once()

    def test_close_cannot_release_a_running_session(self):
        entered, proceed = Event(), Event()
        native = Mock()
        native.get_inputs.return_value = native.get_outputs.return_value = []
        native.get_providers.return_value = [ws.vendor_ep.INTEL]

        def call(*args):
            entered.set()
            self.assertTrue(proceed.wait(4))
            return [42]

        native.run.side_effect = call
        wrapped = ws.Session(native, {}, profiling=True)
        with ThreadPoolExecutor(max_workers=3) as threads:
            first = threads.submit(wrapped.run, None, {})
            self.assertTrue(entered.wait(2))
            queued = threads.submit(wrapped.run, None, {})
            closing = threads.submit(wrapped.close)
            try:
                self.assertTrue(wrapped._closed.wait(2))
                self.assertFalse(closing.done())
                native.end_profiling.assert_not_called()
            finally:
                proceed.set()
            self.assertEqual(first.result(), [42])
            with self.assertRaisesRegex(RuntimeError, "closed"):
                queued.result()
            closing.result()
        wrapped.close()
        native.run.assert_called_once()
        native.end_profiling.assert_called_once()


class FileBindingTests(unittest.TestCase):
    def setUp(self):
        storage = TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        root = Path(storage.name)
        self.settings = []
        for name in ("one", "two"):
            path = root / (name + ".pth")
            path.write_bytes(b"fixture")
            self.settings.append(FileSettings(model_path=str(path)))
        self.backend = Mock(spec=WindowsML)
        self.backend.file_config.return_value = WindowsML.file_config()
        self.hubert, self.pitch = Mock(), Mock()
        self.hubert.session.device = self.pitch.session.device = {"LUID": "abc"}
        self.backend.prepare_shared.return_value = (self.hubert, self.pitch)
        self.voice = Mock(sample_rate=48000)
        self.voice.session.device = {"LUID": "abc"}
        self.backend.prepare_file.return_value = self.voice
        self.eng = FileConversionEngine(windows_ml=self.backend)
        self.addCleanup(self.eng.release)

    def test_no_automatic_activation(self):
        self.assertIsNone(FileConversionEngine().windows_ml)
        with self.assertRaises(ValueError):
            WindowsML("relative", 0)
        with self.assertRaises(ValueError):
            WindowsML(Path.cwd(), -1)

    def test_switch_reuses_encoders_only(self):
        self.eng.prepare(self.settings[0])
        self.eng.prepare(self.settings[0])
        self.backend.prepare_file.assert_called_once()
        second = Mock(sample_rate=40000)
        second.session.device = self.pitch.session.device
        self.backend.prepare_file.return_value = second
        self.eng.prepare(self.settings[1])
        self.assertIs(self.eng.pipeline.model_rmvpe, self.pitch)
        self.backend.prepare_shared.assert_called_once()
        self.voice.close.assert_called_once()
        self.eng.release()
        self.eng.release()
        for component in (second, self.hubert, self.pitch):
            component.close.assert_called_once()

    def test_replaced_checkpoint_invalidates_voice_with_same_size_and_time(self):
        self.eng.prepare(self.settings[0])
        path = Path(self.settings[0].model_path)
        stamp = path.stat()
        replacement = path.with_name("replacement.pth")
        replacement.write_bytes(b"changed")
        os.utime(replacement, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        replacement.replace(path)
        second = Mock(sample_rate=48000)
        second.session.device = self.pitch.session.device
        self.backend.prepare_file.return_value = second
        self.eng.prepare(self.settings[0])
        self.assertIs(self.eng.net_g, second)
        self.assertEqual(self.backend.prepare_file.call_count, 2)
        self.voice.close.assert_called_once()
        self.backend.prepare_shared.assert_called_once()

    def test_checkpoint_changed_during_preparation_closes_unpublished_voice(self):
        def change_checkpoint(path, **kwargs):
            path.write_bytes(b"new")
            return self.voice

        self.backend.prepare_file.side_effect = change_checkpoint
        with self.assertRaisesRegex(FileConversionError, "再検査"):
            self.eng.prepare(self.settings[0])
        self.voice.close.assert_called_once()
        self.assertIsNone(self.eng.model_key)
        self.assertIsNone(self.eng.net_g)
        self.assertIsNone(self.eng.pipeline)

    def test_switch_failure_never_uses_old_voice(self):
        self.eng.prepare(self.settings[0])
        self.backend.prepare_file.side_effect = RuntimeError("bad graph")
        with self.assertRaisesRegex(RuntimeError, "bad graph"):
            self.eng.prepare(self.settings[1])
        self.assertIsNone(self.eng.model_key)
        self.assertIsNone(self.eng.net_g)
        self.assertIsNone(self.eng.pipeline)

    def test_changed_device_is_rejected(self):
        self.voice.session.device = {"LUID": "changed"}
        with self.assertRaisesRegex(cb.ComputeUnavailableError, "device changed"):
            self.eng.prepare(self.settings[0])
        for component in (self.voice, self.pitch, self.hubert):
            component.close.assert_called_once()
        self.assertIsNone(self.eng.net_g)
        self.assertIsNone(self.eng.hubert)

    def test_cancel_propagates_without_model_error(self):
        self.backend.prepare_file.side_effect = CancelledError()
        with self.assertRaises(FileConversionAborted):
            self.eng._infer_audio(np.zeros(400), "recording", self.settings[0])
        self.assertIsNone(self.eng.model_key)

    def test_invalid_synthesis_results_are_rejected(self):
        synth = object.__new__(FileSynth)
        synth.source = lambda f, up: (torch.zeros(1, 16 * up, 1),)
        synth.channels, synth.upp = 192, 400
        synth.session = Mock()
        args = (torch.zeros(1, 16, 768), torch.tensor([16]), torch.ones(1, 16).long(),
                torch.zeros(1, 16), torch.tensor([0]))
        for invalid in (np.zeros((1, 1, 6399)), np.full((1, 1, 6400), np.nan)):
            synth.session.run.return_value = (invalid,)
            with self.assertRaisesRegex(RuntimeError, "Invalid synthesis"):
                synth.infer(*args)
