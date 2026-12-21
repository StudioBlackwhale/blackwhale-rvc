"""Shared RVC HuBERT loader. The application never fetches model files.

Only the old Python 3.9 client uses the Fairseq .pt checkpoint. The unified
client uses one local bundle for CPU, CUDA and ONNX export.
Keep imports light so the packaging check can verify the same files offline.
"""

import hashlib
import json
from pathlib import Path
import sys


LEGACY_FAIRSEQ = sys.version_info[:2] == (3, 9)
HUBERT_DIR = "assets/hubert/hubert_base"
LEGACY_HUBERT_PATH = HUBERT_DIR + ".pt"
# lj1995/VoiceConversionWebUI, hubert_base @ 1be9d36ece685661920e1a7cb36eb0437c1e5581
# pytorch_model.bin sha256 cc8c20f4b90a520757260197a3ff2505705a7adbd20ad9eeaa4e1a9b38442ef5
# Converted and checked tensor by tensor before packaging.
HUBERT_SHA256 = {
    "config.json": "0346950779dfb7f9316fa74ed846e2b8a22a08eedfdc5387b73f327cb1a4a7cf",
    "preprocessor_config.json": "7c1976a680fb7acc757cd36fb08eef878fa36c70b4c9d2d595df9c608bbbbf0e",
    "model.safetensors": "56383d2a4e01aca13aedb47252870e98d3a0e5d1d7161a9e2f2eb1a4e58a04a3",
}


def verify_hubert_assets(folder):
    """Check the pinned assets before Transformers can read any configuration."""
    root = Path(folder)
    for name, expected in HUBERT_SHA256.items():
        path = root / name
        digest = hashlib.sha256()
        with path.open("rb") as file:
            for block in iter(lambda: file.read(1024 * 1024), b""):
                digest.update(block)
        if digest.hexdigest() != expected:
            raise ValueError(f"HuBERT SHA-256 mismatch for {path}")
    # A local adapter or alternate checkpoint must not redirect the loader.
    for path in root.iterdir():
        if path.name not in HUBERT_SHA256 and path.suffix.lower() in {
            ".json", ".bin", ".pt", ".safetensors",
        }:
            raise ValueError(f"Unexpected HuBERT model file {path}")
    pre = json.loads((root / "preprocessor_config.json").read_text(encoding="utf-8"))
    if pre.get("do_normalize") is not False or pre.get("sampling_rate") != 16000:
        raise ValueError("RVC requires unnormalized 16 kHz HuBERT input")
    return root


def _fairseq_group_norm(norm):
    import torch

    if not isinstance(norm, torch.nn.GroupNorm):
        raise ValueError("HuBERT requires GroupNorm in its first convolution")

    class Fp32GroupNorm(torch.nn.Module):
        """Keep the checkpoint's parameter names and the original compute dtype."""
        def __init__(self, original):
            super().__init__()
            self.weight, self.bias = original.weight, original.bias
            self.num_groups, self.eps = original.num_groups, original.eps

        def forward(self, x):
            return torch.nn.functional.group_norm(
                x.float(), self.num_groups, self.weight.float(), self.bias.float(), self.eps,
            ).to(x.dtype)

    return Fp32GroupNorm(norm)


def _single_waveform(model, source, projection, realtime):
    """Mirror Fairseq's inference path for a single unpadded waveform.

    The original encoder rounds its frame count up to a multiple of two
    *after* the positional convolution. Fairseq also passes an additive
    mask for files when the waveform needs no padding. Preserving these
    choices keeps the same SDPA kernels, including during CUDA capture.
    """
    import torch.nn.functional as F

    if model.training:
        raise RuntimeError("RVC HuBERT must be in evaluation mode")
    encoder = model.encoder
    h = model.feature_projection(model.feature_extractor(source).transpose(1, 2))
    h = encoder.dropout(encoder.layer_norm(h + encoder.pos_conv_embed(h)))
    frames = h.shape[1]
    odd = frames % 2
    if odd:
        h = F.pad(h, (0, 0, 0, 1))
    mask = None
    if odd or not realtime:
        mask = h.new_zeros((1, 1, 1, frames + odd))
        if odd:
            mask[..., frames:] = float("-inf")
        mask = mask.expand(1, model.config.num_attention_heads, 1, frames + odd)
    for depth, layer in enumerate(encoder.layers, 1):
        h = layer(h, attention_mask=mask, output_attentions=False)[0]
        if projection and depth == 9:
            return model.final_proj(h[:, :frames])
    return h[:, :frames]


def _load_transformers(folder, attention):
    if attention not in ("eager", "sdpa"):
        raise ValueError(f"Unsupported HuBERT attention {attention}")
    root = verify_hubert_assets(folder)

    import torch
    from transformers import HubertModel

    class HubertModelWithFinalProj(HubertModel):
        def __init__(self, config):
            super().__init__(config)
            self.final_proj = torch.nn.Linear(config.hidden_size, config.classifier_proj_size)

    model, report = HubertModelWithFinalProj.from_pretrained(
        str(root.resolve()),
        local_files_only=True,
        use_safetensors=True,
        attn_implementation=attention,
        dtype=torch.float32,
        output_loading_info=True,
    )
    for key in ("missing_keys", "unexpected_keys", "mismatched_keys", "error_msgs"):
        if report.get(key):
            raise ValueError(f"Invalid HuBERT {key}: {report[key]}")
    if (model.config.num_hidden_layers != 12 or model.config.hidden_size != 768
            or model.config.do_stable_layer_norm or len(model.encoder.layers) != 12
            or tuple(model.final_proj.weight.shape) != (256, 768)):
        raise ValueError("The HuBERT encoder must support both v1 and v2")
    if model.config._attn_implementation != attention:
        raise RuntimeError(f"HuBERT could not enable {attention} attention")
    first_conv = model.feature_extractor.conv_layers[0]
    first_conv.layer_norm = _fairseq_group_norm(first_conv.layer_norm)
    model._rvc_attention = attention
    return model


def _load_legacy(path):
    from fairseq import checkpoint_utils
    return checkpoint_utils.load_model_ensemble_and_task([str(path)], suffix="")[0][0]


def load_hubert(config, model_path=None, *, attention=None):
    """Called once per engine, never from the audio callback."""
    if model_path is None:
        default = LEGACY_HUBERT_PATH if LEGACY_FAIRSEQ else HUBERT_DIR
        model_path = Path(__file__).resolve().parents[2] / default
    if LEGACY_FAIRSEQ:
        model = _load_legacy(model_path)
    else:
        if attention is None:
            backend = str(config.device).split(":", 1)[0]
            attention = "sdpa" if backend in ("cpu", "cuda") else "eager"
        model = _load_transformers(model_path, attention)
    model = model.to(config.device)
    return (model.half() if config.is_half else model.float()).eval()


def extract_hubert_features(model, source, version, *, realtime=False, padding_mask=None):
    """Consume the original 16 kHz mono tensor without renormalizing RVC audio.

    The file path and realtime engine each pass one unpadded waveform. A legacy
    Fairseq file call used an all-false padding mask. Explicit padding is
    forwarded to the original Transformers model for batched or JIT inputs.
    """
    import torch

    projection = version == "v1"
    output_layer = 9 if projection else 12
    attention = getattr(model, "_rvc_attention", None)

    def forward(wave):
        if attention is not None:
            if padding_mask is None and wave.shape[0] == 1:
                return _single_waveform(model, wave, projection, realtime)
            features = model(
                input_values=wave,
                attention_mask=None if padding_mask is None else (~padding_mask).long(),
                output_hidden_states=projection,
                return_dict=True,
            )
            if projection:
                return model.final_proj(features.hidden_states[9])
            return features.last_hidden_state
        mask = padding_mask
        if mask is None and not realtime:
            mask = torch.zeros_like(wave, dtype=torch.bool)
        logits = model.extract_features(
            source=wave, padding_mask=mask, output_layer=output_layer,
        )[0]
        return model.final_proj(logits) if projection else logits

    with torch.no_grad():
        if not realtime or padding_mask is not None:
            return forward(source)
        from tools.cuda_graph import run_cuda_graph
        backend = "transformers-" + attention if attention is not None else "fairseq"
        return run_cuda_graph(
            model, f"{backend}-hubert-{version}-layer-{output_layer}", forward, source,
        )
