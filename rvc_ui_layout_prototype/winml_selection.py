"""Select the ONNX GPU adapter only on an engine's preparation thread."""
from configs import compute_backend


def selected_windows_ml():
    if compute_backend.active_backend() != compute_backend.WINDOWS_ML:
        return None
    compute_backend.ensure_available()
    from rvc_ui_layout_prototype.app_environment import PROFILE
    device = compute_backend.winml_device_id()
    # None has a special meaning for explicit diagnostic sessions. Never use it here.
    if type(device) is not int or device < 0:
        raise compute_backend.ComputeUnavailableError(compute_backend.UNAVAILABLE)
    from infer.modules.onnx.winml_backend import WindowsML
    if PROFILE.development:
        root = PROFILE.cache_root
        if not root:
            raise compute_backend.ComputeUnavailableError(compute_backend.UNAVAILABLE)
    else:
        # Standard users cannot write to the program directory.
        from pathlib import Path
        from tempfile import gettempdir
        from rvc_ui_layout_prototype.app_environment import LEGACY_DATA_NAME
        root = PROFILE.data_directory(Path(gettempdir()) / LEGACY_DATA_NAME) / "cache"
    return WindowsML(root / "winml", device)
