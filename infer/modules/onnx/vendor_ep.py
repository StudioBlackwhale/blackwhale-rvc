"""Explicitly bind ONNX Runtime to the chosen AMD/Intel adapter, never a default device."""
import json
import os
from pathlib import Path
import re
import sys
from threading import RLock

from configs import compute_backend as cb

AMD = "AMDGPUExecutionProvider"
INTEL = "OpenVINOExecutionProvider"
PROVIDERS = {cb.VENDOR_AMD: AMD, cb.VENDOR_INTEL: INTEL}
_AMD_BUILD = "migraphx-2.18.0-5aa0aaeddcdeb3fe"
_AMD_FILES = (
    "amd_comgr0718.dll",
    "amdgpu-ep.dll",
    "hiprtc-builtins0718.dll",
    "hiprtc0718.dll",
    "migraphx-backend.dll",
    "migraphx.dll",
    "migraphx_c.dll",
    "migraphx_device.dll",
    "migraphx_gpu.dll",
    "migraphx_onnx.dll",
    "migraphx_rocmlir.dll",
    "migraphx_triton.dll",
)
# Imported HIP entry points used by these exact plug-in binaries.
_AMD_IMPORTS = (
    "__hipPopCallConfiguration",
    "__hipPushCallConfiguration",
    "__hipRegisterFatBinary",
    "__hipRegisterFunction",
    "__hipUnregisterFatBinary",
    "hipDestroyExternalMemory",
    "hipDeviceSynchronize",
    "hipEventCreate",
    "hipEventCreateWithFlags",
    "hipEventDestroy",
    "hipEventElapsedTime",
    "hipEventRecord",
    "hipEventSynchronize",
    "hipExtModuleLaunchKernel",
    "hipExternalMemoryGetMappedBuffer",
    "hipFree",
    "hipFreeAsync",
    "hipGetDevice",
    "hipGetDeviceCount",
    "hipGetDevicePropertiesR0600",
    "hipGetErrorString",
    "hipGetLastError",
    "hipGraphDestroy",
    "hipGraphExecDestroy",
    "hipGraphInstantiate",
    "hipGraphLaunch",
    "hipHostFree",
    "hipHostGetDevicePointer",
    "hipHostMalloc",
    "hipHostRegister",
    "hipHostUnregister",
    "hipImportExternalMemory",
    "hipLaunchKernel",
    "hipMalloc",
    "hipMallocAsync",
    "hipMemGetInfo",
    "hipMemcpy",
    "hipMemcpy2DAsync",
    "hipMemcpyAsync",
    "hipMemcpyWithStream",
    "hipMemsetAsync",
    "hipModuleGetFunction",
    "hipModuleLoadData",
    "hipModuleUnload",
    "hipPointerGetAttributes",
    "hipSetDevice",
    "hipStreamBeginCapture",
    "hipStreamCreateWithFlags",
    "hipStreamDestroy",
    "hipStreamEndCapture",
    "hipStreamQuery",
    "hipStreamSynchronize",
    "hipStreamWaitEvent",
)
_lock = RLock()
_registered = {}


def _library(provider):
    if provider == INTEL:
        base = Path(sys.prefix) / "vendor-ep" / "intel"
        return base / "onnxruntime_providers_openvino_plugin.dll", "1.9.0"
    if provider == AMD:
        # Registration alone can succeed when a delayed GPU dependency is missing.
        base = Path(sys.prefix) / "vendor-ep" / "amd"
        missing = [name for name in _AMD_FILES if not (base / name).is_file()]
        if missing:
            raise cb.ComputeUnavailableError("Incomplete AMD runtime: " + ", ".join(missing))
        return base / "amdgpu-ep.dll", _AMD_BUILD
    raise cb.ComputeUnavailableError("Unknown GPU provider")


def _driver_path():
    """Use only the system HIP runtime supplied by the AMD graphics driver."""
    from ctypes import WinDLL, c_uint, c_wchar_p, create_unicode_buffer

    get_dir = WinDLL("kernel32", use_last_error=True).GetSystemDirectoryW
    get_dir.argtypes = (c_wchar_p, c_uint)
    get_dir.restype = c_uint
    buf = create_unicode_buffer(32768)
    if not 0 < get_dir(buf, len(buf)) < len(buf):
        raise cb.ComputeUnavailableError("Cannot locate the Windows system directory")
    return Path(buf.value) / "amdhip64_7.dll"


def _load_amd_driver(directory):
    import ctypes as ct

    try:
        path = _driver_path()
        if not path.is_file():
            raise cb.ComputeUnavailableError("The AMD driver does not provide HIP 7")
        # Delay-loaded EP imports must bind to the same driver we checked.
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        existing = kernel.GetModuleHandleW
        existing.argtypes = (ct.c_wchar_p,)
        existing.restype = ct.c_void_p
        filename = kernel.GetModuleFileNameW
        filename.argtypes = (ct.c_void_p, ct.c_wchar_p, ct.c_uint)
        filename.restype = ct.c_uint
        buf = ct.create_unicode_buffer(32768)

        def load_exact(file):
            handle = existing(file.name)
            if handle and (not 0 < filename(handle, buf, len(buf)) < len(buf)
                           or not file.samefile(buf.value)):
                raise cb.ComputeUnavailableError(f"Conflicting AMD module: {file.name}")
            module = ct.WinDLL(str(file), winmode=0x800)  # Search System32 for dependencies.
            if existing(file.name) != module._handle:
                raise cb.ComputeUnavailableError(f"Ambiguous AMD module: {file.name}")
            return module

        # HIP 7.18 itself imports this version of COMGR. Bind the bundled compiler
        # before loading the system driver, without adding an arbitrary search path.
        compiler = load_exact(directory / "amd_comgr0718.dll")
        driver = load_exact(path)
        for symbol in _AMD_IMPORTS:
            getattr(driver, symbol)
        return driver, compiler
    except (OSError, AttributeError) as exc:
        raise cb.ComputeUnavailableError("Cannot load the AMD compiler or required HIP 7 functions") from exc


def _register(ort, provider):
    """Keep the registered EP and its delayed dependency search path alive together."""
    if provider not in _registered:
        path, version = _library(provider)
        if not path.is_absolute() or not path.is_file():
            raise cb.ComputeUnavailableError(f"Missing {provider} library")
        driver = _load_amd_driver(path.parent) if provider == AMD else None
        directory = os.add_dll_directory(str(path.parent))
        try:
            ort.register_execution_provider_library(provider, str(path))
        except BaseException:
            directory.close()
            raise
        _registered[provider] = (directory, version, driver)
    return _registered[provider][1]


def _select(ort, adapter, index, provider, version):
    gpu = ort.OrtHardwareDeviceType.GPU
    devices = [d for d in ort.get_ep_devices() if d.ep_name == provider
               and d.device.type == gpu and d.device.vendor_id == adapter.vendor_id]
    matches = [d for d in devices if str(d.device.metadata.get("DxgiAdapterNumber")) == str(index)]
    if len(matches) != 1:
        raise cb.ComputeUnavailableError(f"Cannot identify DXGI adapter {index} for {provider}")
    ep = matches[0]
    meta = dict(ep.device.metadata)
    # ORT may retain an older enumeration. Slot and name can both match after a
    # dock change when multiple adapters carry the same display name.
    luid = getattr(adapter, "luid", None)
    if (not meta.get("LUID")
            or (luid is not None and str(luid) != str(meta["LUID"]))
            or meta.get("Description", "").strip().casefold() != adapter.name.strip().casefold()):
        raise cb.ComputeUnavailableError("DXGI and ONNX Runtime disagree about the selected adapter")
    if provider == AMD:
        # The native EP matches the DXGI LUID against HIP before publishing an ordinal.
        ordinal = ep.ep_metadata.get("hip_ordinal", "")
        arch = ep.ep_metadata.get("arch", "")
        if (not re.fullmatch(r"0|[1-9][0-9]*", ordinal)
                or not re.fullmatch(r"gfx[0-9]+", arch)
                or any(d.ep_metadata.get("hip_ordinal") == ordinal and
                       d.device.metadata.get("LUID") != meta["LUID"] for d in devices)):
            raise cb.ComputeUnavailableError("Cannot uniquely identify the AMD GPU")
        meta.update(hip_ordinal=ordinal, arch=arch)
        # Use the same in-process compiler as the offline graph tests. Avoid
        # helper subprocesses, temporary files and narrow Windows path handling.
        options = {"profile": "migraphx", "device_id": ordinal, "hiprtc_disable_processes": "1"}
    else:
        name = ep.ep_metadata.get("ov_device", "")
        if not re.fullmatch(r"GPU(?:\.[0-9]+)?", name) or any(
                d.ep_metadata.get("ov_device") == name and d.device.metadata.get("LUID") != meta["LUID"]
                for d in devices):
            raise cb.ComputeUnavailableError("OpenVINO did not identify a unique Intel GPU")
        meta["ov_device"] = name
        # The OrtEpDevice binds GPU.N. Never select OpenVINO AUTO, CPU, or an NPU.
        options = {"load_config": json.dumps({name: {"INFERENCE_PRECISION_HINT": "f32"}})}
    # AMD's public EP version alone cannot identify the bundled backend or SDK.
    if provider != AMD:
        version = str(ep.ep_metadata.get("version") or version)
    meta.update(provider=provider, DeviceId=str(ep.device.device_id), version=version)
    return meta, ep, options


def resolve(ort, index):
    """Return serializable identity, OrtEpDevice and provider options for exactly one GPU."""
    if type(index) is not int or index < 0:
        raise ValueError("Expected a non-negative DXGI adapter number")
    adapters = cb.enumerate_adapters()
    if index >= len(adapters) or adapters[index].software:
        raise cb.ComputeUnavailableError("Selected DXGI hardware adapter is unavailable")
    adapter = adapters[index]
    provider = PROVIDERS.get(adapter.vendor_id)
    if not provider:
        raise cb.ComputeUnavailableError("This ONNX provider requires an AMD or Intel GPU")
    try:
        with _lock:
            return _select(ort, adapter, index, provider, _register(ort, provider))
    except cb.ComputeUnavailableError:
        raise
    except Exception as exc:
        raise cb.ComputeUnavailableError(f"Cannot initialize {provider}: {exc}") from exc
