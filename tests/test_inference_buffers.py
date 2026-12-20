"""Unicode voice indexes and bounded phase-vocoder memory, on CPU only."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import faiss
import numpy as np
import torch

from infer.lib.path_compat import read_faiss_index
import realtime_backend as backend


class VoiceIndexPaths(unittest.TestCase):
    def test_replaced_index_with_unchanged_name_size_and_time_uses_new_vectors(self):
        # Two RVC-style IVF indexes with identical geometry but different data.
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "테스트・音声.index"
            originals = np.arange(256, dtype=np.float32).reshape(64, 4)
            for i in range(2):
                data = originals + i
                index = faiss.IndexIVFFlat(faiss.IndexFlatL2(4), 4, 1)
                index.train(data)
                index.add(data)
                tmp = path.with_suffix(".tmp")
                tmp.write_bytes(faiss.serialize_index(index).tobytes())
                if i:
                    os.utime(tmp, ns=(first.st_atime_ns, first.st_mtime_ns))
                os.replace(tmp, path)
                if not i:
                    first = path.stat()
                self.assertEqual(path.stat().st_mtime_ns, first.st_mtime_ns)
                self.assertEqual(path.stat().st_size, first.st_size)
                with patch("shutil.copy2", side_effect=AssertionError("stale copy")):
                    loaded = read_faiss_index(path)
                np.testing.assert_array_equal(loaded.reconstruct_n(0, len(data)), data)
            path.unlink()  # the reader must not retain the input handle on Windows

    def test_unicode_input_errors_close_file_and_preserve_missing_path(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "不存在.index"
            with self.assertRaises(FileNotFoundError):
                read_faiss_index(path)
            path.write_bytes(b"")
            with self.assertRaises(RuntimeError):
                read_faiss_index(path)
            path.unlink()


def original_phase_vocoder(a, b, fade_out, fade_in):
    window = torch.sqrt(fade_out * fade_in)
    fa = torch.fft.rfft(a * window)
    fb = torch.fft.rfft(b * window)
    absab = torch.abs(fa) + torch.abs(fb)
    n = a.shape[0]
    if n % 2 == 0:
        absab[1:-1] *= 2
    else:
        absab[1:] *= 2
    phia = torch.angle(fa)
    deltaphase = torch.angle(fb) - phia
    deltaphase = deltaphase - 2 * np.pi * torch.floor(deltaphase / 2 / np.pi + 0.5)
    w = 2 * np.pi * torch.arange(n // 2 + 1).to(a) + deltaphase
    t = torch.arange(n).unsqueeze(-1).to(a) / n
    return (a * (fade_out ** 2) + b * (fade_in ** 2)
            + torch.sum(absab * torch.cos(w * t + phia), -1) * window / n)


class VocoderMemory(unittest.TestCase):
    def test_full_frequency_reduction_matches_unbounded_reference(self):
        rng = torch.Generator().manual_seed(761)
        with patch.object(backend, "torch", torch), patch.object(backend, "np", np):
            for n in (256, 441, 4096, 4101):
                with self.subTest(n=n):
                    a = torch.randn(n, generator=rng)
                    b = torch.randn(n, generator=rng)
                    fade = torch.linspace(0, 1, n).square()
                    reference = original_phase_vocoder(a, b, 1 - fade, fade)
                    output = backend.phase_vocoder(a, b, 1 - fade, fade)
                    torch.testing.assert_close(output, reference, rtol=0, atol=0)

    def test_192khz_150ms_never_allocates_full_cosine_matrix(self):
        # Meta tensors exercise the 28,800 x 14,401 shape without allocating it.
        size = 28_800
        a = torch.empty(size, device="meta")
        tiles = []
        original = torch.Tensor.cos_

        def measure(tile):
            tiles.append(tuple(tile.shape))
            return original(tile)

        with patch.object(backend, "torch", torch), patch.object(backend, "np", np), \
                patch.object(torch.Tensor, "cos_", measure):
            result = backend.phase_vocoder(a, a, a, a)
        self.assertEqual(result.shape, (size,))
        self.assertEqual(sum(rows for rows, _ in tiles), size)
        for rows, columns in tiles:
            self.assertEqual(columns, size // 2 + 1)
            self.assertLessEqual(rows * columns * a.element_size(), 32 * 1024**2)
