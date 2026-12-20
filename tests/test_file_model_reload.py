"""File conversion engine: a failed model load must not leave the previous model marked as loaded."""
import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import test_model_settings as fixtures
import file_conversion


class FakeNet:
    def __init__(self, *config, is_half=False):
        self.enc_q = object()

    def load_state_dict(self, weights, strict=False):
        if weights.get("broken"):
            raise RuntimeError("size mismatch")

    def eval(self):
        return self

    def to(self, device):
        return self

    def half(self):
        return self

    def float(self):
        return self


class ModelReloadTests(unittest.TestCase):
    def setUp(self):
        self.folder = fixtures.tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.good = Path(self.folder.name) / "a.pth"
        self.bad = Path(self.folder.name) / "b.pth"
        self.good.write_bytes(b"a")
        self.bad.write_bytes(b"bb")
        self.loads = []
        self.rate = 40000

        def torch_load(path, map_location=None):
            self.loads.append(Path(path).name)
            weights = {"emb_g.weight": types.SimpleNamespace(shape=(1, 256))}
            if Path(path) == self.bad:
                weights["broken"] = True
            return {"config": [0, 0, 0, self.rate], "weight": weights, "f0": 1, "version": "v2"}
        models = types.ModuleType("infer.lib.infer_pack.models")
        for name in ("SynthesizerTrnMs256NSFsid", "SynthesizerTrnMs256NSFsid_nono",
                     "SynthesizerTrnMs768NSFsid", "SynthesizerTrnMs768NSFsid_nono"):
            setattr(models, name, FakeNet)
        compat = types.ModuleType("infer.lib.path_compat")
        compat.torch_load = torch_load
        pipeline = types.ModuleType("infer.modules.vc.pipeline")
        pipeline.Pipeline = lambda tgt_sr, config: types.SimpleNamespace(tgt_sr=tgt_sr)
        torch = types.ModuleType("torch")
        torch.cuda = types.SimpleNamespace(is_available=lambda: False, empty_cache=lambda: None)
        p = patch.dict(sys.modules, {"infer.lib.infer_pack.models": models, "infer.lib.path_compat": compat,
                                     "infer.modules.vc.pipeline": pipeline, "torch": torch})
        p.start()
        self.addCleanup(p.stop)
        self.engine = file_conversion.FileConversionEngine()
        self.engine.config = types.SimpleNamespace(is_half=False, device="cpu")

    def test_previous_model_is_loaded_again_after_a_failed_switch(self):
        self.engine._ensure_model(str(self.good))
        self.assertIsNotNone(self.engine.net_g)
        with self.assertRaises(RuntimeError):
            self.engine._ensure_model(str(self.bad))
        self.assertIsNone(self.engine.net_g)
        self.assertIsNone(self.engine.model_key)
        self.engine._ensure_model(str(self.good))
        self.assertIsNotNone(self.engine.net_g)
        self.assertEqual(self.loads, ["a.pth", "b.pth", "a.pth"])

    def test_checkpoint_rate_alias_is_normalized_for_file_pipeline(self):
        for rate, hz in (("32k", 32000), ("40k", 40000), ("48K", 48000), ("40000", 40000)):
            with self.subTest(rate=rate):
                self.rate = rate
                self.engine.model_key = None
                self.engine._ensure_model(str(self.good))
                self.assertEqual(self.engine.target_sr, hz)
                self.assertEqual(self.engine.pipeline.tgt_sr, hz)
                self.assertIsInstance(self.engine.pipeline.tgt_sr, int)

    def test_replaced_model_with_matching_size_and_time_is_reloaded(self):
        self.engine._ensure_model(str(self.good))
        stamp = self.good.stat()
        other = self.good.with_name("replacement.pth")
        other.write_bytes(b"b")
        os.utime(other, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        other.replace(self.good)
        self.engine._ensure_model(str(self.good))
        self.assertEqual(self.loads, ["a.pth", "a.pth"])

    def test_model_changed_while_loading_is_not_cached(self):
        compat = sys.modules["infer.lib.path_compat"]
        load = compat.torch_load

        def change_checkpoint(*args, **kwargs):
            weights = load(*args, **kwargs)
            self.good.write_bytes(b"new")
            return weights

        with patch.object(compat, "torch_load", side_effect=change_checkpoint):
            with self.assertRaisesRegex(file_conversion.FileConversionError, "再検査"):
                self.engine._ensure_model(str(self.good))
        self.assertIsNone(self.engine.model_key)
        self.assertIsNone(self.engine.net_g)
        self.engine._ensure_model(str(self.good))
        self.assertEqual(self.loads, ["a.pth", "a.pth"])

    def test_same_model_is_not_loaded_twice(self):
        self.engine._ensure_model(str(self.good))
        self.engine._ensure_model(str(self.good))
        self.assertEqual(self.loads, ["a.pth"])


if __name__ == "__main__":
    unittest.main()
