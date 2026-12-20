"""Use exactly the same per-installation graph directory as the inference engines."""
from pathlib import Path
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
    root = base / "winml"
    if not base.is_absolute() or root.resolve() != root:
        raise OSError("Invalid graph cache directory")
    return root


def cache_size():
    from infer.modules.onnx.graph_cache_policy import cache_size as measure

    root = cache_root()
    return measure(root) if root.is_dir() else 0


def clear_cache():
    return cleanup(cache_root(), manual=True)
