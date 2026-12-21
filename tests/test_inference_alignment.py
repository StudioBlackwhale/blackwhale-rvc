"""Offline regression tests for RVC timing, retrieval and checkpoint metadata."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
import torch

from infer.lib import rtrvc
from infer.lib.index_blend import VoiceIndexError, blend_index_features, load_voice_index
from infer.lib.model_identity import normalize_sample_rate
from infer.modules.vc import pipeline as vc


def engine(sr):
    config = SimpleNamespace(device="cpu", is_half=False, x_pad=1,
                             x_center=2, x_query=1, x_max=3)
    return vc.Pipeline(sr, config)


def convert(pipe, data, *, sr=40000, resample=0, name="", rate=0, pitch=False):
    return pipe.pipeline(None, None, 0, data, "sample", [0, 0, 0], 0, "rmvpe",
                         name, rate, int(pitch), 3, sr, resample, 1., "v2", .5,
                         None, float_output=True)


class FileAlignmentTests(unittest.TestCase):
    def test_retains_original_windows_but_crops_at_cumulative_boundaries(self):
        # A 10 ms offset between successive quiet regions alternates the cut parity.
        cuts = [32160, 64000, 96160]
        data = np.ones(113007, dtype=np.float32)
        for t in cuts:
            data[t - 80:t + 80] = 0
        for sr in (32000, 40000, 48000):
            for f0 in (False, True):
                with self.subTest(sr=sr, f0=f0):
                    pipe = engine(sr)
                    pipe.get_f0 = lambda key, x, n, *a: (np.ones(n), np.ones(n))
                    windows = []

                    def synth(model, net, sid, wave, coarse, continuous, *args):
                        frames = 2 * ((len(wave) - 80) // 320)
                        if f0:
                            self.assertGreaterEqual(coarse.shape[1], frames)
                            self.assertEqual(coarse.shape, continuous.shape)
                        else:
                            self.assertIsNone(coarse)
                        windows.append(len(wave))
                        # Each segment has a distinct, nonzero signal, including its context.
                        return np.full(frames * (sr // 100), len(windows) / 10, dtype=np.float32)

                    pipe.vc = synth
                    with patch.object(vc.signal, "filtfilt", side_effect=lambda b, a, x: x):
                        result = convert(pipe, data, sr=sr, pitch=f0)
                    points = [0, *cuts, len(data)]
                    self.assertEqual(len(result), round(len(data) * sr / 16000))
                    self.assertEqual(len(windows), 4)
                    for i, (start, end) in enumerate(zip(points, points[1:])):
                        self.assertEqual(windows[i], end - start + 32000 + (160 if i < 3 else 0))
                        block = result[round(start * sr / 16000):round(end * sr / 16000)]
                        self.assertTrue(np.all(block == np.float32((i + 1) / 10)))

    def test_resampling_rounds_to_original_duration(self):
        pipe = engine(40000)
        pipe.vc = lambda *args: np.full(120000, .25, dtype=np.float32)
        with patch.object(vc.librosa, "resample", side_effect=lambda y, **kw: np.full(
                int(np.ceil(len(y) * kw["target_sr"] / kw["orig_sr"])), .25, dtype=np.float32)):
            for samples in (16001, 16002, 16003):
                output = convert(pipe, np.ones(samples), resample=48000)
                self.assertEqual(len(output), 3 * samples)
                self.assertTrue(np.all(output == .25))

    def test_unexpected_short_synthesis_is_not_hidden(self):
        pipe = engine(40000)
        pipe.vc = lambda *args: np.ones(40000)
        with self.assertRaisesRegex(RuntimeError, "shorter"):
            convert(pipe, np.ones(16000))


class IndexTests(unittest.TestCase):
    def test_requested_index_must_load_before_synthesis(self):
        pipe = engine(40000)
        pipe.vc = Mock(side_effect=AssertionError("unexpected synthesis"))
        for name in ("", "bad.index"):
            with patch.object(vc, "read_faiss_index", side_effect=RuntimeError("invalid")):
                with self.assertRaises(VoiceIndexError):
                    convert(pipe, np.ones(16000), name=name, rate=.25)

    def test_rate_zero_never_reads_index(self):
        pipe = engine(40000)
        pipe.vc = lambda *args: np.ones(120000)
        with patch.object(vc, "read_faiss_index", side_effect=AssertionError("unexpected read")):
            self.assertEqual(len(convert(pipe, np.ones(16000), name="unused.index")), 40000)

    def test_wrong_index_width_fails_before_reconstruction(self):
        for version, width in (("v1", 768), ("v2", 256)):
            with self.subTest(version=version):
                idx = SimpleNamespace(ntotal=2, d=width, reconstruct_n=Mock())
                with self.assertRaises(VoiceIndexError):
                    load_voice_index("test", lambda _: idx, version=version)
                idx.reconstruct_n.assert_not_called()

    def test_compatible_l2_index_and_incompatible_inner_product(self):
        import faiss
        for version, width in (("v1", 256), ("v2", 768)):
            with self.subTest(version=version):
                rows = np.zeros((2, width), dtype=np.float32)
                rows[:, 0] = [1, -1]
                index = faiss.IndexFlatL2(width)
                index.add(rows)
                loaded, vectors = load_voice_index("test", lambda _: index, version=version)
                result = blend_index_features(rows[:1], loaded, vectors)
                np.testing.assert_allclose(result, rows[:1], atol=1e-6)
                # Inverse weighting of IP scores would select the opposite row.
                ip = faiss.IndexFlatIP(width)
                ip.add(rows)
                with self.assertRaises(VoiceIndexError):
                    load_voice_index("test", lambda _: ip, version=version)

    def test_wrong_index_not_published_on_realtime_toggle(self):
        obj = object.__new__(rtrvc.RVC)
        obj.version, obj.index_rate, obj.index_path = "v2", 0, "mismatch.index"
        idx = SimpleNamespace(ntotal=2, d=256, reconstruct_n=lambda *_: np.zeros((2, 256)))
        with patch.object(rtrvc, "read_faiss_index", return_value=idx):
            with self.assertRaises(VoiceIndexError):
                obj.change_index_rate(.5)
        self.assertEqual(obj.index_rate, 0)
        self.assertIsNone(getattr(obj, "index", None))

    def test_wrong_index_rejected_on_realtime_start_and_file(self):
        config = SimpleNamespace(device="cpu", use_jit=False, is_half=False)
        cpt = {"version": "v2", "config": [1, 1, 40000], "weight": {"emb_g.weight": torch.zeros(1)}}
        prev = SimpleNamespace(model=object(), pth_path="")
        ort = SimpleNamespace(hubert=object(), pitch=object(), synth=SimpleNamespace(sample_rate=40000))
        idx = SimpleNamespace(ntotal=2, d=256, reconstruct_n=Mock())
        with patch.object(rtrvc, "get_synthesizer", return_value=(Mock(), cpt)), \
                patch.object(rtrvc, "read_faiss_index", return_value=idx), \
                patch.object(rtrvc, "printt"):
            for binding in (None, ort):
                with self.assertRaises(VoiceIndexError):
                    rtrvc.RVC(0, 0, "mock.pth", "bad.index", .2, 1, None, None, config,
                              prev, winml_binding=binding)
        with patch.object(vc, "read_faiss_index", return_value=idx):
            with self.assertRaises(VoiceIndexError):
                convert(engine(40000), np.ones(16000), name="bad.index", rate=.25)
        idx.reconstruct_n.assert_not_called()

    def test_bad_reconstruction(self):
        for n in (0, 3):
            idx = SimpleNamespace(ntotal=n, reconstruct_n=lambda *a: np.zeros((2, 3)))
            with self.assertRaises(VoiceIndexError):
                load_voice_index("test", lambda _: idx)

    def test_realtime_search_failure_reaches_audio_error_handler(self):
        obj = object.__new__(rtrvc.RVC)
        obj.config = SimpleNamespace(is_half=False)
        obj.index = Mock()
        obj.index.search.side_effect = RuntimeError("search failed")
        obj.big_npy = np.ones((2, 3), dtype=np.float32)
        obj.model, obj.version, obj.index_rate, obj.if_f0 = None, "v2", .25, 1
        with patch.object(rtrvc, "_extract_hubert_features", return_value=torch.ones(1, 9, 3)):
            with self.assertRaises(VoiceIndexError):
                obj.infer(torch.zeros(3200), 1600, 2, 18, "rmvpe")
        obj.index.search.assert_called_once()

    def test_invalid_results_fail(self):
        idx = Mock()
        for distance, label in ((1., -1), (1., 2), (float("nan"), 1)):
            idx.search.return_value = np.array([[distance]]), np.array([[label]])
            with self.assertRaises(VoiceIndexError):
                blend_index_features(np.ones((1, 3)), idx, np.ones((2, 3)), 1)

    def test_old_positive_distance_mixture_is_bit_exact(self):
        rng = np.random.default_rng(42)
        score = rng.uniform(.01, 100, size=(40, 8)).astype("float32")
        ix = rng.integers(0, 100, size=(40, 8))
        rows = rng.standard_normal((100, 768), dtype="float32")
        x = rng.standard_normal((40, 768), dtype="float32")
        weights = np.square(1 / np.maximum(score, 1e-6))
        weights /= weights.sum(axis=1, keepdims=True)
        expected = np.sum(rows[ix] * weights[:, :, None], axis=1)
        fake = SimpleNamespace(search=lambda x, k: (score, ix))
        np.testing.assert_array_equal(blend_index_features(x, fake, rows), expected)


class CheckpointRateTests(unittest.TestCase):
    def test_realtime_load_produces_integer_hz(self):
        for rate in (32000, 40000, 48000):
            for value in (f"{rate // 1000}k", str(rate), rate):
                self.assertEqual(normalize_sample_rate(value), rate)
            config = SimpleNamespace(device="cpu", use_jit=False, is_half=False)
            prev = SimpleNamespace(model=object(), pth_path="")
            cpt = {"config": [1, 1, f"{rate // 1000}k"], "weight": {"emb_g.weight": torch.zeros(1)}}
            with patch.object(rtrvc, "get_synthesizer", return_value=(Mock(), cpt)):
                voice = rtrvc.RVC(0, 0, "mock.pth", "", 0, 1, None, None, config, prev)
            self.assertEqual(voice.tgt_sr, rate)
            self.assertIsInstance(voice.tgt_sr, int)

    def test_invalid_rates(self):
        for invalid in (None, True, False, 0, -1, 12.5, "unknown", "40kk", float("inf")):
            with self.assertRaises(ValueError):
                normalize_sample_rate(invalid)


if __name__ == "__main__":
    unittest.main()
