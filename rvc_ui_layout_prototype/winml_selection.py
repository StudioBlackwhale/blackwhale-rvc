"""Select the ONNX GPU adapter only on an engine's preparation thread."""
from configs import compute_backend


def selected_windows_ml():
    if compute_backend.active_backend() != compute_backend.WINDOWS_ML:
        return None
    compute_backend.ensure_available()
    device = compute_backend.winml_device_id()
    # None has a special meaning for explicit diagnostic sessions. Never use it here.
    if type(device) is not int or device < 0:
        raise compute_backend.ComputeUnavailableError(compute_backend.UNAVAILABLE)
    from infer.modules.onnx.winml_backend import WindowsML
    from infer.modules.onnx.graph_cache_guard import manage
    from rvc_ui_layout_prototype.onnx_cache_control import cache_root
    try:
        root = cache_root()
    except OSError as exc:
        raise compute_backend.ComputeUnavailableError(compute_backend.UNAVAILABLE) from exc
    manage(root)
    return WindowsML(root, device)
