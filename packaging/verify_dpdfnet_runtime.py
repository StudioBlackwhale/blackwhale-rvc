"""Check DPDFNet on CPU and, when bundled, CUDA and the ONNX pitch model on CPU."""
import argparse
import importlib.metadata
import os
from pathlib import Path
import sys


def check_imports(site, *modules):
    for module in modules:
        if Path(module.__file__).resolve().parent != site / module.__name__:
            raise RuntimeError(f'{module.__name__} loaded outside the payload: {module.__file__}')


def check_dpdfnet_dependency(version):
    """Require the actual upstream dependency, even if another provider happens to import."""
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name

    dependencies = []
    for entry in importlib.metadata.requires('dpdfnet') or ():
        requirement = Requirement(entry)
        if requirement.marker and not requirement.marker.evaluate():
            continue
        name = canonicalize_name(requirement.name)
        if name.startswith('onnxruntime'):
            dependencies.append(name)
            if name != 'onnxruntime' or version not in requirement.specifier:
                raise RuntimeError(f'DPDFNet requires {entry}, found onnxruntime {version}')
    if dependencies != ['onnxruntime']:
        raise RuntimeError('Expected one ONNX Runtime dependency in DPDFNet metadata')


def verify_dpdfnet(root, np, cuda_device=None):
    from tools.dpdfnet_stream import DPDFNET_MODEL_SHA256, create_dpdfnet_input_enhancer

    expected = cuda_device or 'cpu'
    enhancer = create_dpdfnet_input_enhancer(
        sample_rate=48000,
        max_callback_frames=4800,
        model_path=root / 'assets' / 'dpdfnet' / 'dpdfnet2_48khz_hr.onnx',
        expected_sha256=DPDFNET_MODEL_SHA256,
        cuda_device=cuda_device,
    )
    try:
        if not enhancer.is_ready:
            raise RuntimeError(f'Packaged DPDFNet failed to initialize: {enhancer.last_error}')
        sample = np.sin(np.arange(4800, dtype=np.float32) * .04) * .1
        audio = enhancer.process_exact(sample)
        if not enhancer.is_ready or audio.shape != sample.shape or not np.isfinite(audio).all():
            raise RuntimeError(f'Invalid DPDFNet output: {enhancer.last_error}')
        if enhancer.backend != expected or enhancer.backend_warning:
            raise RuntimeError(f'Expected DPDFNet on {expected}, got {enhancer.backend}: {enhancer.backend_warning}')
    finally:
        enhancer.close()
    print('Verified packaged DPDFNet on', expected)
    return audio


def verify_hubert(root):
    from infer.lib.hubert import HUBERT_DIR, LEGACY_HUBERT_PATH, verify_hubert_assets

    if (root / LEGACY_HUBERT_PATH).exists():
        raise RuntimeError('Unexpected legacy HuBERT checkpoint in the payload')
    verify_hubert_assets(root / HUBERT_DIR)


def verify_rmvpe(root, ort, np):
    """Exercise the bundled model without assuming a matching AMD or Intel GPU."""
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    session = ort.InferenceSession(str(root / 'assets/rmvpe/rmvpe.onnx'),
                                   sess_options=options, providers=['CPUExecutionProvider'],
                                   enable_fallback=False)
    if session.get_providers() != ['CPUExecutionProvider']:
        raise RuntimeError('Expected CPU-only RMVPE asset verification')
    mel = np.zeros((1, 128, 32), dtype=np.float32)
    result = session.run(None, {session.get_inputs()[0].name: mel})[0]
    if result.shape != (1, 32, 360) or not np.isfinite(result).all():
        raise RuntimeError('Invalid RMVPE output')
    print('Verified RMVPE ONNX model on CPU')


def main():
    # -I and the embedded Python ._pth file do not add the script directory.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from payload_manifest import LAYOUTS, PINS, TORCH_VARIANTS, runtime_packages
    sys.path.pop(0)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--layout', choices=LAYOUTS, required=True)
    parser.add_argument('--torch-variant', choices=TORCH_VARIANTS, default='cuda')
    args = parser.parse_args()
    layout = args.layout
    del sys.argv[1:]  # Config parses the client command line.
    runtime = Path(sys.executable).resolve().parent
    root = runtime.parent
    dll = f'python{sys.version_info.major}{sys.version_info.minor}.dll'
    if LAYOUTS[layout].get(runtime.name) != dll or sys.maxsize <= 2**32:
        raise RuntimeError(f'Unexpected build host: {sys.executable} ({dll})')
    runtime_packages(root, layout, torch_variant=args.torch_variant)
    version = PINS['runtime']['onnxruntime']
    os.chdir(root)
    sys.path.insert(0, str(root))
    from configs import compute_backend

    verify_hubert(root)
    os.environ[compute_backend.ENV_BACKEND] = compute_backend.CPU
    os.environ.pop(compute_backend.ENV_BLOCKED, None)
    from configs.config import Config

    Config()
    import numpy as np
    import onnxruntime as ort
    import torch
    import torchaudio
    import dpdfnet

    site = runtime / 'Lib' / 'site-packages'
    check_imports(site, np, ort, torch, torchaudio, dpdfnet)
    check_dpdfnet_dependency(version)
    if 'CPUExecutionProvider' not in ort.get_available_providers():
        raise RuntimeError('Missing ONNX Runtime CPU execution provider')
    if ort.__version__ != version:
        raise RuntimeError(f'ONNX Runtime metadata {version} differs from module {ort.__version__}')
    cpu = verify_dpdfnet(root, np)
    if torch.__version__ != TORCH_VARIANTS[args.torch_variant]:
        raise RuntimeError(f'Unexpected torch runtime: {torch.__version__}')
    if args.torch_variant == 'cpu':
        if torch.version.cuda is not None or torch.backends.cuda.is_built() or torch.cuda.is_available():
            raise RuntimeError('CUDA support present in CPU-only torch runtime')
    else:
        gpu = verify_dpdfnet(root, np, 'cuda:0')
        if not np.allclose(cpu, gpu, rtol=1e-3, atol=1e-4):
            raise RuntimeError(f'DPDFNet CPU and CUDA output differ by {np.max(np.abs(cpu - gpu))}')
    verify_rmvpe(root, ort, np)


if __name__ == '__main__':
    main()
