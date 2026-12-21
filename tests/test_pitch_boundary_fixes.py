"""CPU-only boundary checks for pitch decoding, worker seams and short audio."""
import os
from pathlib import Path
import queue
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import warnings

import numpy as np
import torch

from infer.fcpe import FCPEInfer
from infer.lib import jit, rmvpe, rtrvc
from infer.modules.vc import pipeline as vc
from tools.torchgate.torchgate import TorchGate


def pipeline():
    return vc.Pipeline(40000, SimpleNamespace(
        x_pad=1, x_query=6, x_center=38, x_max=41, is_half=False, device="cpu"))


class HarvestSeams(unittest.TestCase):
    def test_exact_global_pitch_indices_before_filter_for_all_ui_blocks(self):
        engine = object.__new__(rtrvc.RVC)
        engine.get_f0_post = lambda values: values
        engine.opt_q = queue.Queue()

        # Encode the global frame number into each sample. WORLD emits one
        # extra terminal estimate, so use the first sample to locate it too.
        def worker(args):
            idx, x, results, count, ts = args
            first = int(x[0])
            results[idx] = first + np.arange(len(x) // 160 + 1, dtype=np.float64)
            if len(results) == count:
                engine.opt_q.put(ts)

        engine.inp_q = SimpleNamespace(put=worker)
        cases = 0
        with patch.object(rtrvc, "manager_dict", dict), \
                patch.object(rtrvc.signal, "medfilt", lambda values, size: values):
            for ms in range(100, 2001, 10):
                intervals = ms // 10 + 5
                expected = np.arange(1., intervals + 2)
                x = torch.from_numpy(np.repeat(expected[:-1], 160))
                for workers in range(2, 9):
                    actual = engine.get_f0(x, 0, workers)
                    np.testing.assert_array_equal(actual, expected, err_msg=f"{ms}ms, {workers} workers")
                    cases += 1
        self.assertEqual(cases, 1337)

    def test_incomplete_result_does_not_broadcast_or_leave_a_hole(self):
        engine = object.__new__(rtrvc.RVC)
        engine.opt_q = queue.Queue()

        def worker(args):
            idx, _, results, count, ts = args
            results[idx] = np.array([220.])
            if len(results) == count:
                engine.opt_q.put(ts)

        engine.inp_q = SimpleNamespace(put=worker)
        with patch.object(rtrvc, "manager_dict", dict), self.assertRaises(RuntimeError):
            engine.get_f0(torch.zeros(2400), 0, 8)

    def test_pitch_shift_does_not_mutate_cached_file_estimates(self):
        cached = np.array([0., 100., 200.])
        pipe = pipeline()
        with patch.object(vc, "cache_harvest_f0", return_value=cached), \
                patch.object(vc, "input_audio_path2wav", {}):
            _, shifted = pipe.get_f0("example", np.zeros(480), 3, 12, "harvest", 0)
            _, unchanged = pipe.get_f0("example", np.zeros(480), 3, 0, "harvest", 0)
        np.testing.assert_array_equal(shifted, [0., 200., 400.])
        np.testing.assert_array_equal(unchanged, [0., 100., 200.])


class PitchSafety(unittest.TestCase):
    def test_fcpe_preserves_valid_weights_and_masks_invalid_frames(self):
        estimates = torch.zeros(1, 6, 11)
        estimates[0, 1] = .001
        estimates[0, 2, 5:7] = torch.tensor([.7, .3])
        estimates[0, 3, 4] = float("nan")
        estimates[0, 4, 2] = float("inf")
        estimates[0, 5, 0] = 1
        cents = 1200. + torch.arange(11) * 100.
        net = Mock(return_value=estimates, out_dims=11, cent_table=cents)
        decoder = object.__new__(FCPEInfer)
        decoder.infer_model = SimpleNamespace(model=net)
        decoder.local_offsets = torch.arange(9).view(1, 1, 9)
        expected = torch.tensor([0., 0., 10. * 2 ** (1730. / 1200.), 0., 0., 20.])
        for mode in ("argmax", "local_argmax"):
            result = decoder._graphable_model_infer(None, mode, .006)
            torch.testing.assert_close(result.reshape(-1), expected)

    def test_pitch_indices_and_continuous_input_remain_safe(self):
        values = np.array([0., -1., np.inf, -np.inf, np.nan, 50., 220., 1200.])
        engine = object.__new__(rtrvc.RVC)
        engine.device = "cpu"
        engine.f0_mel_min = 1127 * np.log(1 + 50 / 700)
        engine.f0_mel_max = 1127 * np.log(1 + 1100 / 700)
        coarse, pitch = engine.get_f0_post(values)
        np.testing.assert_array_equal(pitch[:5], np.zeros(5))
        np.testing.assert_array_equal(pitch[5:], values[5:])
        self.assertTrue(torch.all((1 <= coarse) & (coarse <= 255)))
        self.assertEqual(coarse[-1], 255)
        pipe = pipeline()
        pipe.model_rmvpe = Mock()
        pipe.model_rmvpe.infer_from_audio.return_value = values
        indices, hz = pipe.get_f0("x", np.zeros(1280), 8, 0, "rmvpe", 0)
        np.testing.assert_array_equal(hz, pitch)
        self.assertTrue(np.all((1 <= indices) & (indices <= 255)))

    def test_rmvpe_decoder_matches_valid_windows_and_silences_invalid_ones(self):
        engine = object.__new__(rmvpe.RMVPE)
        engine.cents_mapping = np.pad(20 * np.arange(360) + 1997.3794084376191, 4)
        salience = np.random.default_rng(10).random((50, 360), dtype=np.float32)
        salience[0, 0] = salience[1, -1] = 1.
        starts = np.argmax(salience, axis=1)
        padded = np.pad(salience, ((0, 0), (4, 4)))
        windows = np.stack([frame[i:i + 9] for frame, i in zip(padded, starts)])
        table = np.stack([engine.cents_mapping[i:i + 9] for i in starts])
        expected = (windows * table).sum(axis=1) / windows.sum(axis=1)
        np.testing.assert_array_equal(engine.to_local_average_cents(salience), expected)
        invalid = np.zeros((3, 360))
        invalid[1, 5], invalid[2, 8] = np.nan, np.inf
        with np.errstate(all="raise"):
            np.testing.assert_array_equal(engine.decode(invalid, thred=-1), np.zeros(3))

    def test_current_cuda_device_resolved_before_mel_and_model(self):
        mel, model = Mock(), Mock()
        model.float.return_value = model
        with patch.object(torch.cuda, "current_device", return_value=2), \
                patch.object(rmvpe, "MelSpectrogram", return_value=mel), \
                patch.object(rmvpe, "E2E", return_value=model), \
                patch.object(rmvpe, "torch_load", return_value={}):
            pitch = rmvpe.RMVPE("fixture", False, device="cuda")
        self.assertEqual(str(pitch.device), "cuda:2")
        mel.to.assert_called_once_with(pitch.device)
        model.to.assert_called_once_with(pitch.device)

    def test_precision_change_invalidates_cached_models(self):
        config = SimpleNamespace(device="cpu", use_jit=False, is_half=False)
        last = SimpleNamespace(model=object(), is_half=True, device="cpu", model_rmvpe=object())
        checkpoint = {"config": [1, 1, "40k"], "weight": {"emb_g.weight": torch.zeros(1)}}
        with patch.object(rtrvc, "get_synthesizer", return_value=(Mock(), checkpoint)), \
                patch.object(rtrvc, "load_hubert", return_value=object()) as hubert:
            engine = rtrvc.RVC(0, 0, "example.pth", "", 0, 1, None, None, config, last)
        hubert.assert_called_once_with(config)
        self.assertFalse(engine.is_half)
        self.assertFalse(hasattr(engine, "model_rmvpe"))

    def test_model_path_overrides_and_jit_extensions(self):
        with patch.dict(os.environ):
            os.environ.pop("rmvpe_root", None)
            self.assertEqual(Path(rmvpe.rmvpe_model_path()),
                             Path(rmvpe.__file__).resolve().parents[2] / "assets/rmvpe/rmvpe.pt")
            os.environ["rmvpe_root"] = str(Path.cwd() / "모델")
            self.assertEqual(Path(rmvpe.rmvpe_model_path()), Path.cwd() / "모델/rmvpe.pt")
        self.assertEqual(jit.model_jit_path("pitch.pt", False), "pitch.jit")
        self.assertEqual(jit.model_jit_path("path.pth", True), "path.half.jit")


class ShortInput(unittest.TestCase):
    def test_file_reports_boundary_before_filters_or_models(self):
        pipe = pipeline()
        with self.assertRaisesRegex(ValueError, "短すぎます"):
            pipe.pipeline(None, None, 0, np.zeros(18), "x", [0] * 3, 0,
                          "rmvpe", "", 0, 1, 3, 40000, 0, 1., "v2", .5)
        with self.assertRaisesRegex(ValueError, "pitch method"):
            pipe.get_f0("x", np.zeros(1600), 10, 0, "unknown", 0)

    def test_torchgate_handles_one_frame_and_exact_length(self):
        gate = TorchGate(16000, n_fft=640, prop_decrease=0.,
                         freq_mask_smooth_hz=None, time_mask_smooth_ms=None)
        denoiser = TorchGate(16000, n_fft=640)
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            for length in (0, 1, 85, 160, 1600, 1601):
                samples = torch.sin(torch.arange(length) * .15).unsqueeze(0)
                actual = gate(samples)
                torch.testing.assert_close(actual, samples)
                denoised = denoiser(samples)
                self.assertEqual(denoised.shape, samples.shape)
                self.assertTrue(torch.isfinite(denoised).all())
            torch.testing.assert_close(gate(samples, samples[:, :1]), samples)


if __name__ == "__main__":
    unittest.main()
