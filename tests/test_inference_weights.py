"""Keep incomplete checkpoints out of both PyTorch voice inference paths."""
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest

import torch
from infer.lib.infer_pack import models
from infer.lib.jit.get_synthesizer import get_synthesizer
from infer.lib.model_identity import INVALID_VOICE, load_voice_synthesizer
from file_conversion import FileConversionEngine


class InferenceWeightTests(unittest.TestCase):
    @staticmethod
    def checkpoint(version="v2", f0=1):
        cls = {
            ("v1", 1): models.SynthesizerTrnMs256NSFsid,
            ("v2", 1): models.SynthesizerTrnMs768NSFsid,
            ("v1", 0): models.SynthesizerTrnMs256NSFsid_nono,
            ("v2", 0): models.SynthesizerTrnMs768NSFsid_nono,
        }[version, f0]
        cfg = [9, 16, 8, 8, 16, 2, 1, 3, 0., "1", [3], [[1, 3, 5]],
               [20, 20], 16, [40, 40], 1, 4, 40000]
        state = cls(*cfg, is_half=False).state_dict()
        return {"config": cfg, "weight": state, "version": version, "f0": f0}

    def test_incomplete_decoder_fails_both_paths_without_caching(self):
        checkpoint = self.checkpoint()
        del checkpoint["weight"]["dec.conv_post.weight"]
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "incomplete.pth"
            torch.save(checkpoint, path)
            with self.assertRaisesRegex(ValueError, INVALID_VOICE):
                get_synthesizer(path)
            engine = FileConversionEngine()
            engine.config = SimpleNamespace(is_half=False, device="cpu")
            with self.assertRaisesRegex(ValueError, INVALID_VOICE):
                engine._ensure_model(path)
            self.assertIsNone(engine.model_key)
            self.assertIsNone(engine.net_g)

    def test_training_keys_and_all_supported_variants(self):
        for version in ("v1", "v2"):
            for f0 in (0, 1):
                with self.subTest(version=version, f0=f0):
                    ckpt = self.checkpoint(version, f0)
                    self.assertTrue(any(k.startswith("enc_q.") for k in ckpt["weight"]))
                    if (version, f0) == ("v1", 1):
                        del ckpt["version"], ckpt["f0"]
                    voice = load_voice_synthesizer(ckpt, is_half=False)
                    for key, tensor in voice.named_parameters():
                        self.assertTrue(torch.equal(tensor, ckpt["weight"][key]), key)

    def test_unknown_model_layout_is_not_silently_interpreted_as_v1(self):
        ckpt = self.checkpoint("v1")
        for variant in ({"version": "unknown"}, {"f0": 2}, {"weight": {}}):
            with self.assertRaisesRegex(ValueError, INVALID_VOICE):
                load_voice_synthesizer({**ckpt, **variant}, is_half=False)
