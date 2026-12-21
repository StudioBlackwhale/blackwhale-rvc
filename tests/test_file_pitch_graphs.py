"""Pitch extraction for files must not populate the realtime graph cache."""
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import torch

from infer.lib import rmvpe
from infer.modules.vc.pipeline import Pipeline


class FilePitchGraphs(unittest.TestCase):
    def test_file_pitch_uses_a_single_eager_instance_for_multiple_lengths(self):
        cfg = SimpleNamespace(x_pad=1, x_query=6, x_center=38, x_max=41,
                              is_half=True, device="cuda:0")
        pipeline = Pipeline(40000, cfg)
        with patch.dict(os.environ, rmvpe_root="assets/rmvpe"), patch.object(rmvpe, "RMVPE") as create:
            for seconds in (3, 7, 3):
                expected = np.full(seconds * 100, 220., np.float32)
                create.return_value.infer_from_audio.return_value = expected.copy()
                _, actual = pipeline.get_f0("sample.wav", np.zeros(seconds * 16000, np.float32),
                                            len(expected), 0, "rmvpe", 3)
                np.testing.assert_array_equal(actual, expected)
        create.assert_called_once_with("assets/rmvpe/rmvpe.pt", is_half=True, device="cuda:0",
                                       use_cuda_graph=False)

    def test_file_and_realtime_pitch_use_identical_operations(self):
        with patch.object(rmvpe, "MelSpectrogram", return_value=torch.nn.Identity()), \
                patch.object(rmvpe, "E2E", return_value=torch.nn.Identity()), \
                patch.object(rmvpe, "torch_load", return_value={}):
            file_pitch = rmvpe.RMVPE("fixture", False, device="cpu", use_cuda_graph=False)
            realtime_pitch = rmvpe.RMVPE("fixture", False, device="cpu")

        def mel(x, center):
            self.assertTrue(center)
            return x.unsqueeze(1)

        with patch.object(rmvpe, "run_cuda_graph", wraps=rmvpe.run_cuda_graph) as run:
            for engine in (file_pitch, realtime_pitch):
                engine.mel_extractor = mel
                engine.model = lambda x: x.transpose(1, 2).contiguous()
                x = torch.arange(65, dtype=torch.float32)
                hidden = engine.mel2hidden(engine.extract_mel(x))
                torch.testing.assert_close(hidden, x.reshape(1, 65, 1))
                if engine is file_pitch:
                    run.assert_not_called()
            self.assertEqual([c.args[1] for c in run.call_args_list],
                             ["rmvpe-mel-center-1", "rmvpe-network"])
