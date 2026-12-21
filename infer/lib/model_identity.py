"""Voice checkpoint validation and file metadata shared by the inference engines."""
import logging
import os
import stat
from numbers import Real


def model_file_signature(path):
    """Return a metadata stamp, or None if no readable file can be identified.

    This detects ordinary overwrites/replacements without hashing large weights.
    It is a cache invalidator, not a cryptographic integrity check.
    """
    if not path:
        return None
    try:
        canonical = os.path.normcase(os.path.abspath(os.fspath(path)))
        info = os.stat(canonical)
    except (OSError, TypeError, ValueError):
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return (canonical, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
            info.st_dev, info.st_ino)


def normalize_sample_rate(value):
    """Resolve RVC checkpoint aliases before constructing a model or sizing buffers."""
    if isinstance(value, str):
        token = value.strip().lower()
        if token in ("32k", "40k", "48k"):
            return int(token[:-1]) * 1000
        if token.isascii() and token.isdecimal() and len(token) <= 6:
            value = int(token)
    if (isinstance(value, Real) and not isinstance(value, bool)
            and 0 < value <= 999999 and value == int(value)):
        return int(value)
    raise ValueError("モデルのサンプリングレートが正しくありません。")


INVALID_VOICE = "モデルの重みが不足しているか、形式が正しくありません。別のRVCモデルを選択してください。"


def load_voice_synthesizer(checkpoint, *, is_half):
    """Load the inference parameters while tolerating training-only checkpoint keys."""
    from infer.lib.infer_pack.models import (
        SynthesizerTrnMs256NSFsid, SynthesizerTrnMs256NSFsid_nono,
        SynthesizerTrnMs768NSFsid, SynthesizerTrnMs768NSFsid_nono,
    )

    constructors = {
        ("v1", 1): SynthesizerTrnMs256NSFsid, ("v1", 0): SynthesizerTrnMs256NSFsid_nono,
        ("v2", 1): SynthesizerTrnMs768NSFsid, ("v2", 0): SynthesizerTrnMs768NSFsid_nono,
    }
    try:
        kind = (checkpoint.get("version", "v1"), checkpoint.get("f0", 1))
        synthesizer = constructors[kind]
        config = list(checkpoint["config"])
        weights = checkpoint["weight"]
        config[-3] = weights["emb_g.weight"].shape[0]
        if config[-3] < 1:
            raise ValueError(INVALID_VOICE)
    except (AttributeError, KeyError, TypeError, IndexError) as exc:
        raise ValueError(INVALID_VOICE) from exc
    config[-1] = normalize_sample_rate(config[-1])
    net = synthesizer(*config, is_half=is_half)
    del net.enc_q
    # strict=False also allows missing weights, which leaves random initializations
    # in the live decoder. Ignore extra keys but require all inference parameters.
    report = net.load_state_dict(weights, strict=False)
    if report is not None and report.missing_keys:
        missing = set(report.missing_keys).intersection(dict(net.named_parameters()))
        if missing:
            logging.getLogger(__name__).error("Missing RVC parameters: %s", sorted(missing)[:8])
            raise ValueError(INVALID_VOICE)
    checkpoint["config"] = config
    return net
