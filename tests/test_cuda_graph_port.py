import os
import pathlib
import sys
import unittest
from unittest import mock

import torch


ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from infer.lib.infer_pack.models import TextEncoder
from tools.cuda_graph import configure_cuda_graph, get_cuda_graph_stats, run_cuda_graph


class CudaGraphFallbackTests(unittest.TestCase):
    def test_cpu_tensor_always_uses_eager_path(self):
        owner = torch.nn.Identity()
        source = torch.arange(8, dtype=torch.float32)
        with mock.patch.dict(os.environ, {"RVC_CUDA_GRAPH": "1"}):
            result = run_cuda_graph(owner, "cpu-fallback", lambda value: value + 2, source)
        torch.testing.assert_close(result, source + 2)
        self.assertEqual(get_cuda_graph_stats(owner)["entries"], 0)

    def test_graph_safe_text_encoder_matches_tensor_skip_path(self):
        torch.manual_seed(7)
        encoder = TextEncoder(256, 8, 8, 16, 2, 1, 3, 0.0).eval()
        phone = torch.randn(1, 20, 256)
        pitch = torch.randint(1, 255, (1, 20))
        lengths = torch.tensor([20])
        eager = encoder(phone, pitch, lengths, torch.tensor([3]))
        graph_safe = encoder.forward_cuda_graph(phone, pitch, lengths, 3)
        for expected, actual in zip(eager, graph_safe):
            torch.testing.assert_close(actual, expected)


@unittest.skipUnless(torch.cuda.is_available(), "CUDA is required")
class CudaGraphRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not configure_cuda_graph(torch.device("cuda:0")):
            raise unittest.SkipTest("CUDA Graph probe failed")

    def test_capture_replays_with_new_input(self):
        owner = torch.nn.Identity().cuda()
        source = torch.arange(32, device="cuda", dtype=torch.float32)
        first = run_cuda_graph(owner, "square", lambda value: value.square(), source)
        second = run_cuda_graph(owner, "square", lambda value: value.square(), source + 1)
        torch.cuda.synchronize()
        torch.testing.assert_close(first.cpu(), source.cpu().square())
        torch.testing.assert_close(second.cpu(), (source.cpu() + 1).square())
        stats = get_cuda_graph_stats(owner)
        self.assertEqual(stats["captures"], 1)
        self.assertEqual(stats["replays"], 2)
        self.assertEqual(stats["fallbacks"], 0)

    def test_realtime_input_resamplers_capture_without_drift(self):
        from torchaudio.transforms import Resample

        for sample_rate, input_length in ((44100, 5292), (48000, 5760)):
            with self.subTest(sample_rate=sample_rate):
                resampler = Resample(sample_rate, 16000, dtype=torch.float32).cuda()
                source = torch.randn(input_length, device="cuda")
                expected = resampler(source)
                actual = run_cuda_graph(
                    resampler,
                    f"input-{sample_rate}",
                    lambda value: resampler(value),
                    source,
                )
                torch.cuda.synchronize()
                self.assertEqual(actual.shape[-1], 1920)
                torch.testing.assert_close(actual, expected, rtol=0, atol=0)

    def test_offline_audio_resampler_keeps_tensor_on_cuda(self):
        from infer.lib.audio import AUDIO_LOAD_BACKEND, resample_audio_tensor

        source = torch.sin(
            torch.arange(44100, dtype=torch.float32)
            * (2 * torch.pi * 220 / 44100)
        ).unsqueeze(0)
        result = resample_audio_tensor(source, 44100, 16000, force_mono=True)

        self.assertEqual(AUDIO_LOAD_BACKEND, "torchaudio_cuda")
        self.assertEqual(result.device.type, "cuda")
        self.assertEqual(tuple(result.shape), (16000,))
        self.assertTrue(bool(torch.isfinite(result).all()))


if __name__ == "__main__":
    unittest.main()
