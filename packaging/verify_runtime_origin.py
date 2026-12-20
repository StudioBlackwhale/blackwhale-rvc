"""Probe the unified Windows host with BlackwhaleRVC[-Dev].exe -B <this file> --report PATH [--cuda]."""
import sys
from pathlib import Path

# A script launched with -B outside the payload otherwise shadows the packaging library.
if __name__ == '__main__' and sys.path and Path(sys.path[0]).resolve() == Path(__file__).resolve().parent:
    sys.path.pop(0)

import argparse
import ctypes
import importlib
import importlib.metadata
import json
import os
import re


def loaded_images():
    """Only inspect the current process. A DLL present on disk need not be mapped."""
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    handle, size = ctypes.c_void_p, ctypes.c_uint32
    kernel.GetCurrentProcess.restype = handle
    process = kernel.GetCurrentProcess()
    enum = kernel.K32EnumProcessModules
    enum.argtypes = (handle, ctypes.POINTER(handle), size, ctypes.POINTER(size))
    filename = kernel.GetModuleFileNameW
    filename.argtypes = (handle, ctypes.c_wchar_p, size)
    needed = size()
    modules = (handle * 512)()
    while True:
        if not enum(process, modules, ctypes.sizeof(modules), ctypes.byref(needed)):
            raise ctypes.WinError(ctypes.get_last_error())
        count = needed.value // ctypes.sizeof(handle)
        if count <= len(modules):
            break
        modules = (handle * (count + 32))()
    path = ctypes.create_unicode_buffer(32768)
    for module in modules[:count]:
        n = filename(module, path, len(path))
        if not n or n == len(path):
            raise ctypes.WinError(ctypes.get_last_error())
        yield Path(path.value).resolve()


def image_origin(path, host, runtime, windows, program_data):
    if path == host:
        return 'host'
    if path.is_relative_to(runtime):
        return 'runtime'
    # Never accept a second Python, wrapped extension or ML library from System32.
    name = path.name.lower()
    if (name.endswith('.pyd') or re.fullmatch(r'python\d+(_d)?\.dll', name)
            or name.startswith(('torch_', 'c10', 'onnxruntime', 'directml.', 'faiss.', 'qt6',
                                'cublas', 'cudart', 'cudnn', 'cufft', 'cusparse', 'curand'))):
        return 'external'
    if (name == 'mpoav.dll' and path.parent.parent == program_data / 'Microsoft' / 'Windows Defender' / 'Platform'
            and re.fullmatch(r'[0-9.]+-\d+', path.parent.name)):
        return 'defender_platform'
    if path.is_relative_to(windows / 'System32' / 'DriverStore'):
        return 'driver_store'
    if path.is_relative_to(windows):
        return 'windows'
    return 'external'


def check_host(host, runtime, prefix, search_paths):
    issues = []
    if host.name.lower() not in {'blackwhalervc.exe', 'blackwhalervc-dev.exe'} or prefix != runtime:
        issues.append(f'Unexpected host or Python prefix: {host} / {prefix}')
    for path in search_paths:
        if path != host.parent and not path.is_relative_to(runtime):
            issues.append(f'External Python search path: {path}')
    return issues


def check_onnx_runtime(ort, providers):
    # Vendor plugins register only when their hardware is requested.
    issues = []
    if 'DmlExecutionProvider' in providers:
        issues.append('Unexpected ONNX Runtime DirectML provider')
    if 'CPUExecutionProvider' not in providers:
        issues.append('Missing CPU provider')
    if not (callable(getattr(ort, 'register_execution_provider_library', None))
            and callable(getattr(ort, 'get_ep_devices', None))
            and callable(getattr(ort.SessionOptions, 'add_provider_for_devices', None))):
        issues.append('Missing ONNX Runtime plugin or device selection API')
    return issues


def probe(cuda):
    host = Path(sys.executable).resolve()
    runtime = (host.parent / 'runtime').resolve()
    windows = Path(os.environ['SystemRoot']).resolve()
    paths = [Path(p).resolve() for p in sys.path]
    issues = check_host(host, runtime, Path(sys.prefix).resolve(), paths)
    if not (sys.flags.ignore_environment and sys.flags.no_user_site):
        issues.append('User Python search settings are enabled')
    if os.getenv('BLACKWHALE_RUNTIME_LAYOUT') != 'unified' or os.getenv('BLACKWHALE_RUNTIME'):
        issues.append('Unexpected runtime selection')
    result = dict(host=str(host), runtime=str(runtime), python=sys.version, cuda=cuda,
                  search_paths=list(map(str, paths)), issues=issues)
    if issues:
        return result

    os.environ.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1')
    packages = {}
    for name, distribution in (
        ('PySide6.QtWidgets', 'PySide6-Essentials'), ('numpy', 'numpy'), ('torch', 'torch'),
        ('torchaudio', 'torchaudio'), ('onnxruntime', 'onnxruntime'), ('dpdfnet', 'dpdfnet'),
        ('faiss', 'faiss-cpu'), ('av', 'av'), ('pyworld', 'pyworld-prebuilt'),
        ('parselmouth', 'praat-parselmouth'), ('soundfile', 'soundfile'), ('soxr', 'soxr'),
        ('transformers', 'transformers'), ('safetensors.torch', 'safetensors'),
    ):
        module = importlib.import_module(name)
        packages[name] = dict(path=str(Path(module.__file__).resolve()), distribution=distribution,
                              version=importlib.metadata.version(distribution))
    result['packages'] = packages
    import torch
    import onnxruntime as ort
    if packages['onnxruntime']['version'] != ort.__version__:
        issues.append('ONNX Runtime distribution does not match the imported module')
    result['providers'] = ort.get_available_providers()
    issues.extend(check_onnx_runtime(ort, result['providers']))
    for device in (['cpu', 'cuda:0'] if cuda else ['cpu']):
        if (torch.ones((2, 2), device=device) @ torch.ones((2, 2), device=device)).sum().item() != 8:
            issues.append(f'Tensor calculation failed on {device}')
    if cuda:
        result.update(gpu=torch.cuda.get_device_name(0), cuda_version=torch.version.cuda)

    result['embedded_qt_modules'] = []
    for name, module in list(sys.modules.items()):
        path = vars(module).get('__file__') if isinstance(module, type(sys)) else None
        if not path or module is sys.modules['__main__']:
            continue  # multiprocessing also aliases this diagnostic as __mp_main__
        path = Path(path)
        loader = type(vars(module).get('__loader__'))
        # Shiboken supplies synthetic filenames for code embedded in its DLL.
        if not path.is_absolute() and not path.exists() and (
                (name == 'signature_bootstrap' and str(path) == 'signature_bootstrap.py')
                or (loader.__module__ == 'signature_bootstrap' and loader.__name__ == 'EmbeddableZipImporter'
                    and path.parts[0] == 'shibokensupport')):
            result['embedded_qt_modules'].append(name)
        elif not path.resolve().is_relative_to(runtime):
            issues.append(f'External Python module {name}: {path}')
    result['images'] = images = {}
    program_data = Path(os.environ['ProgramData']).resolve()
    for path in sorted(set(loaded_images())):
        origin = image_origin(path, host, runtime, windows, program_data)
        images.setdefault(origin, []).append(str(path))
        if origin == 'external':
            issues.append(f'External image: {path}')
    python = runtime / f'python{sys.version_info.major}{sys.version_info.minor}.dll'
    if str(python).lower() not in {p.lower() for p in images.get('runtime', [])}:
        issues.append(f'Bundled Python DLL not mapped: {python}')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cuda', action='store_true')
    parser.add_argument('--report', required=True, type=Path)
    args = parser.parse_args()
    result = probe(args.cuda)
    args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    if result['issues']:
        raise SystemExit('\n'.join(result['issues']))


if __name__ == '__main__':
    main()
