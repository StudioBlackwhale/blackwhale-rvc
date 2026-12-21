"""Check the shared HuBERT contract without a network or model download."""

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import torch

from infer.lib import hubert


class HubertBundleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        files = {
            "config.json": b"{}",
            "preprocessor_config.json": b'{"sampling_rate": 16000, "do_normalize": false}',
            "model.safetensors": b"test-tensors",
        }
        digests = {}
        for name, data in files.items():
            (self.folder / name).write_bytes(data)
            digests[name] = hashlib.sha256(data).hexdigest()
        override = patch.dict(hubert.HUBERT_SHA256, digests)
        override.start()
        self.addCleanup(override.stop)

    def test_verify_all_files_before_loading(self):
        self.assertEqual(hubert.verify_hubert_assets(self.folder), self.folder)
        for name in hubert.HUBERT_SHA256:
            with self.subTest(name=name):
                path = self.folder / name
                original = path.read_bytes()
                path.write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    hubert._load_transformers(self.folder, "eager")
                path.write_bytes(original)

    def test_default_model_is_relative_to_project_not_cwd(self):
        config = SimpleNamespace(device="cpu", is_half=False)
        with patch.object(hubert, "LEGACY_FAIRSEQ", False), patch.object(hubert, "_load_transformers") as load:
            hubert.load_hubert(config)
        self.assertEqual(load.call_args.args[0], Path(hubert.__file__).resolve().parents[2] / hubert.HUBERT_DIR)

    def test_no_legacy_or_remote_fallback(self):
        (self.folder / "model.safetensors").unlink()
        config = SimpleNamespace(device="cpu", is_half=False)
        with patch.object(hubert, "LEGACY_FAIRSEQ", False), patch.object(hubert, "_load_legacy") as legacy:
            with self.assertRaises(FileNotFoundError):
                hubert.load_hubert(config, self.folder)
            legacy.assert_not_called()

    def test_no_extra_adapters_or_alternate_weights(self):
        for name in ("adapter_config.json", "pytorch_model.bin", "model.safetensors.index.json"):
            with self.subTest(name=name):
                path = self.folder / name
                path.write_bytes(b"{}")
                with self.assertRaisesRegex(ValueError, "Unexpected"):
                    hubert.verify_hubert_assets(self.folder)
                path.unlink()

    def test_unexpected_preprocessing_fails_even_with_matching_hash(self):
        path = self.folder / "preprocessor_config.json"
        for payload in (b'{"sampling_rate":16000, "do_normalize":true}', b'{"sampling_rate":48000}'):
            path.write_bytes(payload)
            hubert.HUBERT_SHA256[path.name] = hashlib.sha256(payload).hexdigest()
            with self.assertRaisesRegex(ValueError, "16 kHz"):
                hubert.verify_hubert_assets(self.folder)

    def test_default_attention_and_eval(self):
        for device, impl in (("cpu", "sdpa"), ("cuda:0", "sdpa")):
            config = SimpleNamespace(device=device, is_half=False)
            with self.subTest(device=device), patch.object(hubert, "LEGACY_FAIRSEQ", False), \
                    patch.object(hubert, "_load_transformers") as load:
                hubert.load_hubert(config, self.folder)
                load.assert_called_once_with(self.folder, impl)
                load.return_value.to.return_value.float.return_value.eval.assert_called_once()

    def test_winml_export_explicit_eager_on_cpu(self):
        config = SimpleNamespace(device="cpu", is_half=False)
        with patch.object(hubert, "LEGACY_FAIRSEQ", False), patch.object(hubert, "_load_transformers") as load:
            hubert.load_hubert(config, self.folder, attention="eager")
            load.assert_called_once_with(self.folder, "eager")

    def test_loading_is_offline_and_strict(self):
        model = SimpleNamespace(
            config=SimpleNamespace(num_hidden_layers=12, hidden_size=768,
                                   do_stable_layer_norm=False, _attn_implementation="eager"),
            encoder=SimpleNamespace(layers=[None] * 12),
            feature_extractor=SimpleNamespace(conv_layers=[SimpleNamespace(layer_norm=torch.nn.GroupNorm(2, 2))]),
            final_proj=SimpleNamespace(weight=SimpleNamespace(shape=(256, 768))),
        )
        load = Mock(return_value=(model, {}))
        fake = SimpleNamespace(HubertModel=type("Encoder", (), {"from_pretrained": load}))
        with patch.dict(sys.modules, {"transformers": fake}):
            self.assertIs(hubert._load_transformers(self.folder, "eager"), model)
            self.assertEqual(load.call_args.args, (str(self.folder.resolve()),))
            self.assertEqual(load.call_args.kwargs, dict(
                local_files_only=True, use_safetensors=True, attn_implementation="eager",
                dtype=torch.float32, output_loading_info=True,
            ))
            for key in ("missing_keys", "unexpected_keys", "mismatched_keys", "error_msgs"):
                with self.subTest(key=key):
                    load.return_value = (model, {key: ["final_proj.weight"]})
                    with self.assertRaisesRegex(ValueError, key):
                        hubert._load_transformers(self.folder, "eager")
            load.return_value = (model, {})
            model.final_proj.weight.shape = (768, 256)
            with self.assertRaisesRegex(ValueError, "v1"):
                hubert._load_transformers(self.folder, "eager")


class HubertFeatureTests(unittest.TestCase):
    def test_v1_projects_layer_nine_and_v2_requests_only_last(self):
        x = torch.randn(1, 1600, requires_grad=True)
        v1 = torch.randn(1, 4, 256)
        v2 = torch.randn(1, 4, 768)
        model = Mock(_rvc_attention="eager")
        model.return_value = SimpleNamespace(last_hidden_state=v2, hidden_states=[None] * 9 + ["layer9"])
        model.final_proj.return_value = v1
        for version, expected in (("v1", v1), ("v2", v2)):
            actual = hubert.extract_hubert_features(model, x, version, padding_mask=torch.zeros_like(x, dtype=torch.bool))
            self.assertIs(actual, expected)
            self.assertTrue(model.call_args.kwargs["attention_mask"].bool().all())
            model.assert_called_with(input_values=x, attention_mask=model.call_args.kwargs["attention_mask"],
                                     output_hidden_states=version == "v1", return_dict=True)
        model.final_proj.assert_called_once_with("layer9")

    def test_early_projection_and_fairseq_padding(self):
        for frames in (39, 40):
            for realtime in (False, True):
                for version, depth in (("v1", 9), ("v2", 12)):
                    with self.subTest(frames=frames, realtime=realtime, version=version):
                        self._single_wave(frames, realtime, version, depth)

    def _single_wave(self, frames, realtime, version, depth):
        masks = []

        def layer(h, attention_mask, output_attentions):
            masks.append(attention_mask)
            self.assertFalse(output_attentions)
            self.assertFalse(torch.is_grad_enabled())
            return (h + 1,)

        model = SimpleNamespace(
            _rvc_attention="sdpa", training=False,
            config=SimpleNamespace(num_attention_heads=2),
            feature_extractor=lambda wave: wave.unsqueeze(1),
            feature_projection=lambda x: x,
            final_proj=lambda x: x * 10,
            encoder=SimpleNamespace(
                pos_conv_embed=torch.zeros_like, dropout=lambda x: x,
                layer_norm=lambda x: x, layers=[layer] * 12,
            ),
        )
        x = torch.zeros(1, frames)
        out = hubert.extract_hubert_features(model, x, version, realtime=realtime)
        self.assertEqual(len(masks), depth)
        self.assertEqual(tuple(out.shape), (1, frames, 1))
        self.assertTrue((out == (90 if version == "v1" else 12)).all())
        for mask in masks:
            if realtime and frames % 2 == 0:
                self.assertIsNone(mask)
            else:
                self.assertEqual(tuple(mask.shape), (1, 2, 1, 40))
                self.assertTrue((mask[..., :frames] == 0).all())
                if frames % 2:
                    self.assertTrue(torch.isneginf(mask[..., frames:]).all())

    def test_group_norm_keeps_parameter_names_and_casts_in_fp32(self):
        base = torch.nn.GroupNorm(2, 2).half()
        norm = hubert._fairseq_group_norm(base)
        self.assertEqual(set(norm.state_dict()), set(base.state_dict()))
        self.assertIs(norm.weight, base.weight)
        x = torch.linspace(-1, 1, 64).half().view(1, 2, 32)
        expected = torch.nn.functional.group_norm(
            x.float(), 2, base.weight.float(), base.bias.float(), base.eps,
        ).half()
        self.assertEqual(norm(x).dtype, torch.float16)
        self.assertTrue(torch.equal(norm(x), expected))

    def test_legacy_masks_and_projection(self):
        x = torch.randn(1, 1600)
        model = SimpleNamespace(extract_features=Mock(return_value=("features",)), final_proj=Mock())
        hubert.extract_hubert_features(model, x, "v1")
        args = model.extract_features.call_args.kwargs
        self.assertEqual(args["output_layer"], 9)
        self.assertTrue(torch.equal(args["padding_mask"], torch.zeros_like(x, dtype=torch.bool)))
        model.final_proj.assert_called_once_with("features")
        self.assertEqual(hubert.extract_hubert_features(model, x, "v2", realtime=True), "features")
        model.extract_features.assert_called_with(source=x, padding_mask=None, output_layer=12)

    def test_graph_namespace_and_explicit_mask(self):
        x = torch.randn(1, 1600)
        model = Mock(_rvc_attention="eager")
        with patch("tools.cuda_graph.run_cuda_graph") as graph:
            for backend in ("eager", "sdpa", None):
                model._rvc_attention = backend
                for version in ("v1", "v2"):
                    hubert.extract_hubert_features(model, x, version, realtime=True)
            self.assertEqual(len({call.args[1] for call in graph.call_args_list}), 6)
            model._rvc_attention = "eager"
            padded = torch.zeros_like(x, dtype=torch.bool)
            padded[:, 1200:] = True
            hubert.extract_hubert_features(model, x, "v2", realtime=True, padding_mask=padded)
            self.assertEqual(graph.call_count, 6)
            self.assertTrue(torch.equal(model.call_args.kwargs["attention_mask"], (~padded).long()))


if __name__ == "__main__":
    unittest.main()
