"""Common v2 F0 model validation and original CPU NSF excitation for both engines."""
import math
import torch


def read_checkpoint(path):
    from infer.lib.infer_pack.models import sr2sr
    from infer.lib.model_identity import normalize_sample_rate

    checkpoint = torch.load(path, map_location="cpu", weights_only=True)
    if checkpoint.get("version") != "v2" or checkpoint.get("f0", 1) != 1:
        raise ValueError("ONNX GPU requires a v2 F0 model")
    options = list(checkpoint["config"])
    weights = checkpoint["weight"]
    options[-3] = int(weights["emb_g.weight"].shape[0])
    options[-1] = normalize_sample_rate(options[-1])
    if (options[-3] < 1 or options[-1] not in sr2sr.values()
            or math.prod(options[12]) * 100 != options[-1]):
        raise ValueError("Invalid speaker count, sampling rate or upsampling factors")
    return options, weights


def load_source(path):
    from infer.lib.infer_pack.models import SourceModuleHnNSF

    config, weights = read_checkpoint(path)
    # Do not construct a second synthesizer or consume the live RNG on cache hits.
    with torch.device("meta"):
        source = SourceModuleHnNSF(config[-1], harmonic_num=0, is_half=False)
    prefix = "dec.m_source."
    state = {k[len(prefix):]: v.float().clone() for k, v in weights.items() if k.startswith(prefix)}
    source.load_state_dict(state, strict=True, assign=True)
    return source.eval(), config[-1], config[2]
