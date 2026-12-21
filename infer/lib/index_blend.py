"""FAISS retrieval shared by file and realtime conversion."""
import numpy as np


class VoiceIndexError(RuntimeError):
    """The requested index cannot be used. Never claim an unindexed conversion succeeded."""

    def __init__(self):
        super().__init__("Indexを適用できませんでした。モデルに対応するIndexを選び直すか、Index使用率を0にしてください。")


def load_voice_index(path, reader, *, realtime=False, version=None):
    """Read and reconstruct before publishing either part to the audio thread."""
    if not path:
        raise VoiceIndexError()
    try:
        index = reader(path)
        if index.ntotal <= 0:
            raise ValueError("Empty voice index")
        # RVC weights squared L2 distances by their inverse square. Inner
        # product scores rank in the opposite direction and may be negative.
        if hasattr(index, "metric_type"):
            from faiss import METRIC_L2
            if index.metric_type != METRIC_L2:
                raise ValueError("RVC retrieval requires a squared L2 index")
        # Match the HuBERT projection before allocating the vector table or
        # publishing a live Index edit to the audio callback.
        if version is not None:
            width = 256 if version == "v1" else 768
            if index.d != width:
                raise ValueError("Voice index does not match the model version")
        if realtime and hasattr(index, "nprobe"):
            index.nprobe = max(int(index.nprobe), 2)
        vectors = index.reconstruct_n(0, index.ntotal)
        if (vectors is None or len(vectors) != index.ntotal
                or (version is not None and vectors.shape != (index.ntotal, width))):
            raise ValueError("Incomplete index reconstruction")
        return index, vectors
    except OSError:
        # Keep OS diagnostics such as the missing filename for the UI.
        raise
    except Exception as exc:
        raise VoiceIndexError() from exc


def blend_index_features(npy, index, big_npy, k=8):
    """Use original features for individual misses, reject a failed search."""
    try:
        if (big_npy.ndim != 2 or big_npy.shape[1] != npy.shape[1]
                or not big_npy.shape[0] or not np.isfinite(npy).all()):
            raise ValueError("Incompatible voice index features")
        score, ix = index.search(npy, k=k)
        if score.shape != (len(npy), k) or ix.shape != score.shape:
            raise ValueError("Invalid voice index result")
        valid = ix >= 0
        if (np.any(ix < -1) or np.any(ix >= len(big_npy))
                or not np.isfinite(score[valid]).all()):
            raise ValueError("Invalid voice index neighbours")
        # FAISS fills missing slots with -1 when there are fewer than k neighbours.
        weight = np.where(valid, np.square(1 / np.maximum(score, 1e-6)), 0)
        weight_sum = weight.sum(axis=1, keepdims=True)
        usable = weight_sum.squeeze(1) > 0
        if not usable.any() or not np.isfinite(weight_sum).all():
            raise ValueError("No usable voice index neighbours")
        safe_ix = np.maximum(ix, 0)
        weight[usable] /= weight_sum[usable]
        mixed = np.sum(big_npy[safe_ix[usable]] * np.expand_dims(weight[usable], axis=2), axis=1)
        if not np.isfinite(mixed).all():
            raise ValueError("Non-finite voice index features")
        blended = npy.copy()
        blended[usable] = mixed
        return blended
    except Exception as exc:
        raise VoiceIndexError() from exc
