"""Sample rate and file metadata for model preparation."""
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
