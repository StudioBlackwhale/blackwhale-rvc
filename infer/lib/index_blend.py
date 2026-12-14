"""Index feature blending shared by the file pipeline (numpy only, no model imports)."""
import numpy as np


def blend_index_features(npy, index, big_npy, k=8):
    """Distance-weighted mean of the index neighbours of each frame (same guard as realtime).

    A zero distance (exact match) must not divide by zero, a missing neighbour
    (faiss returns -1 when the index has fewer than k vectors) must not pick the
    last vector, and a frame without any usable neighbour keeps its own feature.
    """
    score, ix = index.search(npy, k=k)
    valid = ix >= 0
    weight = np.where(valid, np.square(1 / np.maximum(score, 1e-6)), 0)
    weight_sum = weight.sum(axis=1, keepdims=True)
    usable = (weight_sum.squeeze(1) > 0) & np.isfinite(weight_sum.squeeze(1))
    blended = npy.copy()
    if usable.any():
        safe_ix = np.maximum(ix, 0)
        weight[usable] /= weight_sum[usable]
        mixed = np.sum(big_npy[safe_ix[usable]] * np.expand_dims(weight[usable], axis=2), axis=1)
        finite = np.isfinite(mixed).all(axis=1)
        rows = np.flatnonzero(usable)[finite]
        blended[rows] = mixed[finite]
    return blended
