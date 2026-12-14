"""Check the actual DPDFNet model using the default payload's embedded Python."""
import os
from pathlib import Path
import sys


def main():
    runtime = Path(sys.executable).resolve().parent
    root = runtime.parent
    os.chdir(root)
    sys.path.insert(0, str(root))
    from configs import compute_backend

    os.environ[compute_backend.ENV_BACKEND] = compute_backend.CPU
    os.environ.pop(compute_backend.ENV_BLOCKED, None)
    from configs.config import Config
    from tools.dpdfnet_stream import DPDFNET_MODEL_SHA256, create_dpdfnet_input_enhancer

    site = runtime / 'Lib' / 'site-packages'
    expected_package = site / 'onnxruntime'
    if not expected_package.is_dir() or (site / 'onnxruntime-cuda').exists():
        raise RuntimeError(f'Expected a single CPU ONNX Runtime package in {site}')
    Config()
    import onnxruntime

    if not expected_package.is_dir() or Path(onnxruntime.__file__).resolve().parent != expected_package:
        raise RuntimeError(f'ONNX Runtime loaded outside the payload: {onnxruntime.__file__}')
    if onnxruntime.__version__ != '1.16.3' or 'CPUExecutionProvider' not in onnxruntime.get_available_providers():
        raise RuntimeError(f'Unexpected ONNX Runtime version/providers: {onnxruntime.__version__}, '
                           f'{onnxruntime.get_available_providers()}')
    enhancer = create_dpdfnet_input_enhancer(
        sample_rate=48000,
        max_callback_frames=4800,
        model_path=root / 'assets' / 'dpdfnet' / 'dpdfnet2_48khz_hr.onnx',
        expected_sha256=DPDFNET_MODEL_SHA256,
    )
    try:
        if not enhancer.is_ready:
            raise RuntimeError(f'Packaged DPDFNet failed to initialize: {enhancer.last_error}')
    finally:
        enhancer.close()
    print('Verified packaged DPDFNet model and CPU ONNX Runtime', onnxruntime.__version__)


if __name__ == '__main__':
    main()
