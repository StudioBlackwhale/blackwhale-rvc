"""Synthetic provider placement tests. No native GPU, network or model required."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from infer.modules.onnx import graph_verification as verification
from infer.modules.onnx import hubert_runtime, realtime_runtime, winml_session
from tools import prepare_onnx_cache as cache


AMD = "AMDGPUExecutionProvider"
INTEL = "OpenVINOExecutionProvider"
CPU = "CPUExecutionProvider"


def adapter(provider=AMD, **overrides):
    return {"provider": provider, "version": "1.0", "LUID": "35",
            "Description": "GPU 1", "DeviceId": "128", **overrides}


class ProviderVerificationTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.profile = self.root / "profile.json"
        self.session = Mock(profile=self.profile, device=adapter())
        self.session.get_providers.return_value = [AMD, CPU]
        self.device_info = self.enterContext(patch.object(winml_session, "device_info",
                                                          return_value=adapter()))
        self.create = self.enterContext(patch.object(winml_session, "open_session",
                                                     return_value=self.session))

    def trace(self, *nodes):
        events = [{"cat": "Node", "args": {"provider": provider, "op_name": op}}
                  for provider, op in nodes]
        self.profile.write_text(json.dumps(events), encoding="utf-8")

    def probe(self, device_id=0):
        with verification.probe_session("test.onnx", device_id, self.root) as (session, report):
            session.run(None, {})
        return report

    def test_expected_gpu_must_have_compute_nodes_for_both_vendors(self):
        for name in (AMD, INTEL):
            with self.subTest(provider=name):
                self.session.device = self.device_info.return_value = adapter(name)
                self.session.get_providers.return_value = [name, CPU]
                self.trace((name, "MemcpyFromHost"), (CPU, "Shape"), (name, "Conv"))
                report = self.probe()
                self.assertEqual(report["execution_counts"], {name: 1, CPU: 1})
                self.assertEqual(report["device"], adapter(name))
                self.create.assert_called_with("test.onnx", 0)
                self.session.close.assert_called_once_with()
                self.session.reset_mock()

    def test_foreign_provider_no_nodes_and_copies_alone_all_fail(self):
        for nodes in ((), ((AMD, "MemcpyToHost"), (CPU, "MatMul")),
                      ((AMD, "Conv"), (INTEL, "Conv")), ((CPU, "Shape"),), ((AMD, ""),)):
            self.trace(*nodes)
            with self.subTest(nodes=nodes), self.assertRaises(RuntimeError):
                self.probe()
            self.session.close.assert_called_once_with()
            self.session.reset_mock()

    def test_wrong_or_unexpected_providers_fail_before_execution(self):
        for providers in ([CPU], [CPU, AMD], [AMD, INTEL, CPU], []):
            self.session.get_providers.return_value = providers
            with self.subTest(providers=providers), self.assertRaises(RuntimeError):
                self.probe()
            self.session.run.assert_not_called()
            self.session.close.assert_called_once()
            self.session.reset_mock()

    def test_invalid_devices_fail_before_open(self):
        for provider in (adapter("unrelated"), adapter(version=""), adapter(LUID=None)):
            self.device_info.return_value = provider
            with self.assertRaises(RuntimeError):
                self.probe()
            self.create.assert_not_called()

    def test_swapped_device_closed_before_execution(self):
        self.session.device = adapter(LUID="36")
        with self.assertRaisesRegex(RuntimeError, "different device"):
            self.probe()
        self.session.run.assert_not_called()
        self.session.close.assert_called_once()

    def test_explicit_cpu_control_needs_no_gpu_discovery_or_profiling(self):
        self.session.get_providers.return_value = [CPU]
        with patch.object(winml_session, "profile_sessions") as profile:
            self.assertEqual(self.probe(None), {"device": None, "providers": [CPU]})
        self.device_info.assert_not_called()
        profile.assert_not_called()
        self.session.close.assert_called_once()

    def test_all_graph_keys_distinguish_provider_version_and_adapter(self):
        window = realtime_runtime.Window(128, 64, 30, 30)
        model = self.root / "test.pth"
        model.touch()
        with patch.object(hubert_runtime.hubert, "verify_hubert_assets"), \
                patch.object(winml_session, "ort_distribution_version", return_value="1.32.0") as runtime, \
                patch.object(winml_session.metadata, "version", return_value="test"):
            for identity in (lambda: cache.identity(model, 0),
                             lambda: realtime_runtime._identity(model, window, 0),
                             lambda: hubert_runtime._identity(self.root, 0)):
                self.device_info.return_value = adapter()
                original = identity()
                disk = verification.cache_key(original)
                self.assertEqual(disk["versions"]["onnxruntime"], "1.32.0")
                self.assertNotIn("onnxruntime-windowsml", disk["versions"])
                runtime.return_value = "1.33.0"
                self.assertNotEqual(verification.cache_key(identity()), disk)
                runtime.return_value = "1.32.0"
                for changed in (adapter(INTEL), adapter(version="2.0"), adapter(DeviceId="77"),
                                adapter(Description="other GPU")):
                    self.device_info.return_value = changed
                    self.assertNotEqual(verification.cache_key(identity()), disk)
                self.device_info.return_value = adapter(LUID="44")
                reboot = identity()
                self.assertNotEqual(reboot, original)
                self.assertEqual(verification.cache_key(reboot), disk)
                self.assertNotIn("LUID", disk["device"])

    def test_only_vendor_verification_failure_can_offer_cpu(self):
        key = {"model": "hash", "opset": 18, "device_id": 3, "device": adapter()}
        (self.root / "cpu.json").write_text('{"model_sha256":"hash","opsets":{"":18}}', encoding="utf-8")
        failed = subprocess.CalledProcessError(9, "verification worker")
        for results, expected in (([failed], subprocess.CalledProcessError),
                                  ([None, failed], cache.ComputeUnavailableError)):
            with patch.object(cache, "_run", side_effect=results), self.assertRaises(expected):
                cache.verify_synth(self.root, self.root, key, lambda: False, lambda _: None)

    def test_file_and_realtime_checks_compare_the_worker_device(self):
        key = {"model": "hash", "opset": 18, "device_id": 3, "device": adapter()}
        stages = []

        def worker(work, cancel, *args):
            target = args[args.index("--report") + 1]
            if target.name == "winml.json":
                self.assertEqual(args[-3:], ("--winml", "--device-id", 3))
            data = {"model_sha256": "hash", "opsets": {"": 18}, "device": adapter(INTEL)}
            target.write_text(json.dumps(data), encoding="utf-8")

        with patch.object(cache, "_run", side_effect=worker), self.assertRaisesRegex(cache.ComputeUnavailableError, "GPU changed"):
            cache.verify_synth(self.root, self.root, key, lambda: False, stages.append)
        self.assertEqual(stages, ["verify-cpu", "verify-winml"])


if __name__ == "__main__":
    unittest.main()
