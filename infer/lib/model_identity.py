"""Cheap file identity for preparation-time caches, never for audio callbacks."""
import os
import stat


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
