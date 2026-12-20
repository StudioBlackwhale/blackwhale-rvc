"""Developer-only, fixed-noise comparison of the v2 F0 file synthesis graph.

Prepare a private model for export. Never patch an active inference instance.
The phase and noisy harmonic are materialized by the original NSF source on CPU.
"""
import numpy as np
import torch
from torch import nn
from infer.lib.infer_pack.models import SynthesizerTrnMs768NSFsid


class SuppliedSource(nn.Module):
    def forward(self, harmonic, upp):
        return harmonic, None, None


class FixedSourceSynthesis(nn.Module):
    def __init__(self, net):
        super().__init__()
        self.net = net
        self.net.dec.m_source = SuppliedSource()

    def forward(self, phone, lengths, pitch, sid, noise, harmonic):
        g = self.net.emb_g(sid).unsqueeze(-1)
        mean, logs, mask = self.net.enc_p(phone, pitch, lengths)
        sample = (mean + torch.exp(logs) * noise * self.net.infer_noise_scale) * mask
        z = self.net.flow(sample, mask, g=g, reverse=True)
        return self.net.dec(z * mask, harmonic, g=g)


def make_synthesis_probe(path, features, frames):
    import copy
    from unittest.mock import patch

    from infer.modules.onnx.winml_voice import read_checkpoint

    config, state = read_checkpoint(path)
    net = SynthesizerTrnMs768NSFsid(*config, is_half=False)
    del net.enc_q
    skipped = [k for k in state if k.startswith("enc_q.")]
    matched = net.load_state_dict({k: v for k, v in state.items() if k not in skipped}, strict=True)
    net.eval()
    net.remove_weight_norm()
    model = FixedSourceSynthesis(copy.deepcopy(net)).eval()
    upp = net.dec.upp
    info = {"noise_scale": net.infer_noise_scale, "samples_per_frame": upp,
            "ignored_training_keys": skipped, "missing": matched.missing_keys,
            "unexpected": matched.unexpected_keys, "features": "fixed" if features else "synthetic"}
    names = ["phone", "lengths", "pitch", "sid", "noise", "harmonic"]
    shapes = ({1: frames}, None, {1: frames}, None, {2: frames}, {1: frames * upp})
    fixed = None
    if features:
        with np.load(features, allow_pickle=False) as data:
            fixed = {name: torch.from_numpy(data[name]) for name in ("phone", "pitch", "pitchf", "sid")}
        if fixed["phone"].shape[1] < 96:
            raise ValueError("At least 96 frames required for fixed input")

    def prepare(t):
        if fixed:
            # File mode reflects several seconds of padding at either end.
            start = (fixed["phone"].shape[1] - t) // 2
            phone = fixed["phone"][:, start:start+t, :].float().contiguous()
            pitch = fixed["pitch"][:, start:start+t].long().contiguous()
            f0 = fixed["pitchf"][:, start:start+t].float().contiguous()
            sid = fixed["sid"].long().view(1)
        else:
            phone = torch.randn(1, t, 768) * 0.1
            pitch = torch.full((1, t), 64, dtype=torch.long)
            f0 = torch.linspace(120, 216, t).unsqueeze(0)
            sid = torch.zeros(1, dtype=torch.long)
        lengths = torch.tensor([t], dtype=torch.long)
        captured = []
        original = torch.randn_like

        def record_noise(tensor, *args, **kwargs):
            result = original(tensor, *args, **kwargs)
            if result.shape == (1, net.inter_channels, t):
                captured.append(result)
            return result

        harmonics = []
        handle = net.dec.m_source.register_forward_hook(
            lambda module, inputs, outputs: harmonics.append(outputs[0]))
        try:
            with patch.object(torch, "randn_like", record_noise):
                ref = net.infer(phone, lengths, pitch, f0, sid)[0]
        finally:
            handle.remove()
        if len(captured) != 1 or len(harmonics) != 1:
            raise RuntimeError("Unexpected reference noise or phase generator")
        return (phone, lengths, pitch, sid, captured[0], harmonics[0]), ref
    return model, prepare, shapes, names, info
