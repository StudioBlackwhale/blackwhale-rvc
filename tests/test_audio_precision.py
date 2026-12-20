"""The optional CUDA waveform loader must follow the engine before Config() exists."""
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import torch

from configs import compute_backend as cb
from configs.config import Config


class AudioPrecisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / "infer" / "lib" / "audio.py"
        spec = importlib.util.spec_from_file_location("_audio_precision_test", path)
        cls.audio = importlib.util.module_from_spec(spec)
        # No real CUDA probe, even when running this suite on a GPU host.
        with patch.dict(os.environ, RVC_AUDIO_FORCE_CPU="1"):
            spec.loader.exec_module(cls.audio)

    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        self.enterContext(patch.object(Config, "instance", None))
        self.cuda = MagicMock()
        self.cuda.is_available.return_value = True
        self.cuda.current_device.return_value = 0
        self.cuda.device_count.return_value = 1
        self.cuda.get_device_name.return_value = "NVIDIA RTX 4080 16GB"
        self.cuda.get_device_capability.return_value = (8, 9)
        self.cuda.get_device_properties.return_value = SimpleNamespace(total_memory=16 << 30)
        self.runtime = SimpleNamespace(cuda=self.cuda, device=torch.device, ones=MagicMock(),
                                       float16=torch.float16, float32=torch.float32)
        self.enterContext(patch.object(self.audio, "_TORCH", self.runtime))

    def select(self, backend=cb.CUDA, gpu=None, force=False, blocked=False):
        cb.apply_environment(cb.StartupPlan(cb.Preference(backend, gpu, force), backend, blocked))
        device, dtype = self.audio._select_audio_runtime()
        self.cuda.set_device.assert_not_called()
        return str(device), dtype

    def test_automatic_precision_uses_the_engine_model_capability_and_vram_rules(self):
        for name, capability, gib, dtype in (
            ("NVIDIA GeForce RTX 4060 Ti 16GB", (8, 9), 16, torch.float16),
            ("NVIDIA GeForce RTX 5080 16GB", (12, 0), 16, torch.float16),
            ("Tesla V100 16GB", (7, 0), 16, torch.float16),
            ("GeForce GTX 1660 Ti", (7, 5), 6, torch.float32),
            ("NVIDIA gtx1650 SUPER", (7, 5), 8, torch.float32),
            ("Tesla P40", (6, 1), 24, torch.float32),
            ("RTX A2000", (8, 6), 4.5, torch.float32),
            ("RTX A2000", (8, 6), 4.75, torch.float16),
        ):
            with self.subTest(gpu=name, gib=gib):
                self.cuda.get_device_name.return_value = name
                self.cuda.get_device_capability.return_value = capability
                self.cuda.get_device_properties.return_value.total_memory = int(gib * 1024**3)
                self.assertEqual(self.select(), ("cuda:0", dtype))

    def test_user_can_force_fp32_before_config_initialization(self):
        self.assertEqual(self.select(force=True), ("cuda:0", torch.float32))
        self.assertEqual(self.select(force=False), ("cuda:0", torch.float16))
        self.assertIsNone(Config.instance)

    def test_existing_config_is_authoritative_without_reprobing(self):
        for half, dtype in ((True, torch.float16), (False, torch.float32)):
            Config.instance = SimpleNamespace(device="cuda:2", is_half=half)
            self.assertEqual(self.select(), ("cuda:2", dtype))
        self.assertFalse(self.cuda.mock_calls)

    def test_explicit_device_and_missing_device_never_use_the_implicit_gpu(self):
        self.cuda.device_count.return_value = 2
        gpu = {"name": "NVIDIA RTX 4080 16GB", "ordinal": 1}
        self.assertEqual(self.select(gpu=gpu), ("cuda:1", torch.float16))
        self.cuda.get_device_properties.assert_called_once_with(1)
        self.cuda.device_count.return_value = 1
        self.assertEqual(self.select(gpu=gpu), ("cpu", torch.float32))
        self.runtime.ones.assert_called_once()
        self.cuda.current_device.assert_not_called()

    def test_auto_skips_unsupported_gpu_while_standalone_tools_keep_current_device(self):
        self.cuda.device_count.return_value = 2
        self.cuda.get_arch_list.return_value = ["sm_89"]
        self.cuda.get_device_capability.side_effect = lambda i: [(6, 1), (8, 9)][i]
        self.assertEqual(self.select(), ("cuda:1", torch.float16))
        self.assertEqual(self.select(backend=None), ("cuda:0", torch.float32))

    def test_cpu_onnx_and_blocked_backends_never_probe_cuda(self):
        for backend in (cb.CPU, cb.WINDOWS_ML):
            self.assertEqual(self.select(backend), ("cpu", torch.float32))
        self.assertEqual(self.select(blocked=True), ("cpu", torch.float32))
        self.assertFalse(self.cuda.mock_calls)

    def test_failed_cuda_probe_preserves_cpu_waveform_loader(self):
        self.cuda.synchronize.side_effect = RuntimeError("kernel unavailable")
        self.assertEqual(self.select(), ("cpu", torch.float32))
        self.assertEqual(cb.active_backend(), cb.CUDA)
        self.assertIsNone(cb.actual_backend())
