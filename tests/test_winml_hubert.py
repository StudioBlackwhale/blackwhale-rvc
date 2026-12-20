"""Contract and transactional checks for HuBERT. No GPU, microphone or download."""

from concurrent.futures import CancelledError
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import numpy as np
import torch

from infer.lib.hubert import extract_hubert_features
from infer.modules.onnx import hubert_runtime as runtime


class EncoderTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.encoder = runtime.HubertEncoder(self.session, Path("encoder.onnx"), True)

    def test_hubert_contract_for_odd_even_short_long(self):
        def run(outputs, feed):
            wave = feed["waveform"]
            self.assertTrue(wave.flags.c_contiguous)
            n = wave.shape[1]
            width = {"v1": 256, "v2": 768}[outputs[0]]
            return [np.full((1, 1 + (n - 400) // 320, width), 3, np.float32)]

        self.session.run.side_effect = run
        for realtime in (False, True):
            for n in (400, 719, 720, 12800, 13120):
                # Input can be a non-contiguous view.
                wave = torch.linspace(-1, 1, n * 2).reshape(1, -1)[:, ::2]
                for version, width in (("v1", 256), ("v2", 768)):
                    features = extract_hubert_features(self.encoder, wave, version, realtime=realtime)
                    self.assertEqual(tuple(features.shape), (1, 1 + (n - 400) // 320, width))
                    self.assertTrue(torch.all(features == 3).item())
                    self.assertEqual(self.session.run.call_args.args[0], [version])
        self.assertIs(self.encoder.to(torch.device("cpu")).float().eval(), self.encoder)
        self.encoder.close()
        self.session.close.assert_called_once_with()

    def test_invalid_inputs_do_not_enter_ort(self):
        good = torch.zeros(1, 400)
        for wave in (good.half(), good[0], torch.zeros(2, 400), torch.zeros(1, 399)):
            with self.assertRaises(ValueError):
                self.encoder.extract_features(wave)
        for mask in (good, torch.ones_like(good, dtype=torch.bool), torch.zeros(400, dtype=torch.bool)):
            with self.assertRaises(ValueError):
                self.encoder.extract_features(good, padding_mask=mask)
        with self.assertRaises(ValueError):
            self.encoder.extract_features(good, output_layer=11)
        with self.assertRaises(ValueError):
            self.encoder.half()
        with self.assertRaises(ValueError):
            self.encoder.to("cuda")
        with self.assertRaises(ValueError):
            self.encoder.final_proj(torch.zeros(1, 1, 768))
        self.session.run.assert_not_called()

    def test_reject_invalid_features(self):
        for value in (np.zeros((1, 1, 768), np.float16), np.zeros((1, 2, 768), np.float32),
                      np.full((1, 1, 768), np.nan, np.float32)):
            self.session.run.return_value = [value]
            with self.assertRaises(ValueError):
                self.encoder.extract_features(torch.zeros(1, 400))


class CacheTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.cache = Path(temporary.name)
        self.key = {"graph": "hubert", "code": "a", "device": {
            "LUID": "test", "provider": "OpenVINOExecutionProvider", "version": "1.0",
            "Description": "test", "DeviceId": "1"}}
        self.verified = self.key["device"]
        self.stages = []
        self.events = []
        self.session = Mock(device=self.verified)
        for name, value in (("_identity", Mock(return_value=self.key)),
                            ("_worker", self.worker), ("_open_session", Mock(return_value=self.session))):
            context = patch.object(runtime, name, value)
            context.start()
            self.addCleanup(context.stop)

    def worker(self, work, stage, source, device, cancel):
        self.stages.append((stage, device))
        if stage == "export":
            for name in runtime._FILES:
                (work / "graph" / name).write_bytes(name.encode())
        elif device is not None:
            (work / "winml.json").write_text(json.dumps({"device": self.verified}), encoding="utf-8")

    def load(self, **opts):
        return runtime.prepare_hubert(self.cache, self.cache / "cache", progress=self.events.append,
                                      **opts)

    def test_validates_cpu_and_selected_device_before_publication(self):
        first = self.load(device_id=2)
        self.assertFalse(first.reused)
        self.assertEqual(self.stages, [("export", None), ("verify", None), ("verify", 2)])
        self.assertEqual(self.events, ["identify", "export", "verify-cpu", "verify-winml", "created"])
        self.assertEqual(first.path.name, "encoder.onnx")
        self.assertTrue(first.path.with_suffix(".onnx.data").is_file())
        second = self.load(device_id=2)
        self.assertTrue(second.reused)
        self.assertEqual(first.path, second.path)
        self.assertEqual(len(self.stages), 3)
        runtime._open_session.assert_called_with(second.path, 2)
        self.assertEqual(self.events[-1], "reused")

    def test_source_change_and_corrupt_external_data_do_not_reuse(self):
        old = self.load()
        self.assertEqual(self.stages, [("export", None), ("verify", None)])
        old.path.with_suffix(".onnx.data").write_bytes(b"bad")
        rebuilt = self.load()
        self.assertFalse(rebuilt.reused)
        self.assertNotEqual(old.path, rebuilt.path)
        runtime._identity.return_value = {**self.key, "code": "b"}
        next_version = self.load()
        self.assertNotEqual(next_version.path, rebuilt.path)
        self.assertTrue(rebuilt.path.exists())

    def test_cancel_before_start_and_before_and_after_publication(self):
        with self.assertRaises(CancelledError):
            self.load(cancel=lambda: True)
        with self.assertRaises(CancelledError):
            self.load(cancel=lambda: "export" in self.events)
        self.assertFalse(list(self.cache.rglob("current.json")))
        with self.assertRaises(CancelledError):
            self.load(cancel=lambda: runtime._open_session.called)
        self.session.close.assert_called_once_with()
        self.assertTrue(self.load().reused)

    def test_failed_validation_is_not_committed(self):
        runtime._identity.side_effect = [self.key, {**self.key, "code": "b"}]
        with self.assertRaisesRegex(ValueError, "changed"):
            self.load()
        runtime._open_session.assert_not_called()
        self.assertFalse(list(self.cache.rglob("current.json")))

    def test_reuse_rechecks_live_adapter_and_closes_swapped_device(self):
        self.load(device_id=2)
        self.session.device = {**self.verified, "LUID": "other"}
        with self.assertRaisesRegex(RuntimeError, "different device"):
            self.load(device_id=2)
        self.session.close.assert_called_once()

    def test_wrong_device_verification_cannot_publish(self):
        self.verified = {"LUID": "another"}
        with self.assertRaisesRegex(runtime.ComputeUnavailableError, "GPU changed"):
            self.load(device_id=2)
        self.assertFalse(list(self.cache.rglob("current.json")))

    def test_invalid_devices(self):
        for device in (-1, True, "0"):
            with self.assertRaises(ValueError):
                self.load(device_id=device)
        self.assertFalse(self.stages)

    def test_cache_rejects_nonlocal_files(self):
        for names in ((), ("a", "a"), ("../x",), (r"foo\bar",)):
            with self.assertRaises(ValueError):
                runtime.artifact_cache.prepare(self.cache, {}, Mock(), Mock(), files=names)


if __name__ == "__main__":
    unittest.main()
