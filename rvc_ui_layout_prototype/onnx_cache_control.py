"""Use exactly the same per-installation graph directory as the inference engines."""
import os
from pathlib import Path
import stat
from tempfile import gettempdir

from infer.modules.onnx.graph_cache_guard import CacheBusy, cleanup


def cache_root():
    from rvc_ui_layout_prototype.app_environment import PROFILE, LEGACY_DATA_NAME

    if PROFILE.development:
        if not PROFILE.cache_root:
            raise OSError("No private development cache configured")
        base = Path(PROFILE.cache_root)
    else:
        base = PROFILE.data_directory(Path(gettempdir()) / LEGACY_DATA_NAME) / "cache"
    return _checked_root(base / "winml")


def _checked_root(root):
    """Expand 8.3 names, never a link, junction or other redirection."""
    if not root.is_absolute() or ".." in root.parts:
        raise OSError("Invalid graph cache directory")
    # The cache need not exist on first use. Check the existing prefix without
    # following links, including the ancestors of an otherwise plain cache.
    existing = Path(root.anchor)
    for part in root.parts[1:]:
        child = existing / part
        try:
            info = child.lstat()
        except FileNotFoundError:
            break
        if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise OSError("Invalid graph cache directory")
        existing = child
    resolved = root.resolve()
    if resolved != root and os.name == "nt":
        import _winapi
        # GetLongPathName expands names only. Comparing it with the final
        # resolved path preserves the original rejection of redirected roots.
        root = Path(_winapi.GetLongPathName(str(existing))) / root.relative_to(existing)
    if resolved != root:
        raise OSError("Invalid graph cache directory")
    return root


def cache_size(*, cancel=None):
    from infer.modules.onnx.graph_cache_policy import cache_size as measure

    root = cache_root()
    return measure(root, cancel=cancel) if root.is_dir() else 0


def clear_cache(*, cancel=None):
    return cleanup(cache_root(), manual=True, cancel=cancel)
