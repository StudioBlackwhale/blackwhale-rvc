"""子音・息の保護 for the realtime path (same rule as the file pipeline; torch only)."""
import torch


def protect_features(feats, original, pitchf, protect):
    """Mix pre-Index features back into unvoiced frames.

    feats/original: (1, frames, channels); pitchf: (1, frames) in Hz, 0 where unvoiced.
    protect 0.5 or more = off. Voiced frames keep the Index-blended features; unvoiced
    frames keep `protect` of them and take the rest from `original`.
    """
    if protect >= 0.5:
        return feats
    keep = torch.where(pitchf < 1, torch.full_like(pitchf, float(protect)), torch.ones_like(pitchf))
    keep = keep.unsqueeze(-1).to(feats.dtype)
    return feats * keep + original * (1 - keep)
