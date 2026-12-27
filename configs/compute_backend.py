"""Choose CUDA, a vendor ONNX GPU provider or CPU before importing torch.

The single Python runtime uses vendor GPU plug-ins through ONNX Runtime.
Saved device identities are resolved against DXGI on each launch.

Standard library only.  Imported by the UI entry point before any heavy import, by
``configs.config`` (to apply the choice) and by the settings dialog.  Nothing here may
silently change an explicitly selected backend after a failure.
"""
from collections import namedtuple
import json
import logging
import re
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

logger = logging.getLogger(__name__)

# Keep the existing "winml" identifier in saved preferences and worker environments.
AUTO, CUDA, WINDOWS_ML, CPU = "auto", "cuda", "winml", "cpu"
MODES = (AUTO, CUDA, WINDOWS_ML, CPU)
BACKENDS = (CUDA, WINDOWS_ML, CPU)

# Read by configs.config: the backend this process must use.
ENV_BACKEND = "BLACKWHALE_COMPUTE"
# Read by configs.config: JSON {"name": ..., "ordinal": ...} of the chosen adapter; unset = automatic.
ENV_GPU = "BLACKWHALE_GPU"
# Read by configs.config: "1" = never use half precision (FP16).
ENV_FORCE_FP32 = "BLACKWHALE_FORCE_FP32"
ENV_DPDFNET_CUDA = "BLACKWHALE_DPDFNET_CUDA"
ENV_ACTUAL = "BLACKWHALE_COMPUTE_ACTUAL"
ENV_BLOCKED = "BLACKWHALE_COMPUTE_BLOCKED"
ENV_WINML_DEVICE = "BLACKWHALE_WINML_DEVICE"
ENV_WINML_PROBE = "BLACKWHALE_WINML_PROBE"
_winml_choice_lock = threading.Lock()

PREFERENCE_FILE = "compute.json"
# Windows can reject simultaneous replacements and replacement during a read.
_preference_lock = threading.Lock()
# Sanitize inherited settings from previous launchers without loading a second runtime.
_LEGACY_ENV = ("BLACKWHALE_RUNTIME", "BLACKWHALE_RUNTIME_HOP", "BLACKWHALE_DML_ORT_DEVICE")

VENDOR_NVIDIA, VENDOR_AMD, VENDOR_INTEL = 0x10DE, 0x1002, 0x8086

UNSUPPORTED_WINML = 'AMD・Intel GPUではRMVPEを選択してください。保存された設定は保持されます。'
UNAVAILABLE = '処理デバイスを使用できません。設定でデバイスを変更するか、CPUでの再起動を選択してください。'
_failure_lock = threading.Lock()
_pending_failure = None


class ComputeUnavailableError(RuntimeError):
    """A device failure, not permission to silently change the backend."""


def block_compute(reason):
    global _pending_failure
    with _failure_lock:
        os.environ[ENV_BLOCKED] = str(reason)
        os.environ[ENV_ACTUAL] = "unavailable"
        _pending_failure = str(reason)


def take_failure():
    global _pending_failure
    with _failure_lock:
        failure, _pending_failure = _pending_failure, None
    return failure


def ensure_available():
    if os.environ.get(ENV_BLOCKED):
        raise ComputeUnavailableError(UNAVAILABLE)


def fail_compute(reason):
    block_compute(reason)
    logger.error("Compute device unavailable: %s", reason)
    raise ComputeUnavailableError(UNAVAILABLE)


def record_device_failure(error):
    """Capture hardware failures only; corrupt files/audio errors are not CPU fallback requests."""
    if active_backend() not in (CUDA, WINDOWS_ML) or os.environ.get(ENV_BLOCKED):
        return
    text = str(error).lower()
    if isinstance(error, ComputeUnavailableError) or any(token in text for token in (
            "cuda error", "cuda out of memory", "cuda is not available", "dxgi_error_device",
            "amdgpuexecutionprovider", "openvinoexecutionprovider", "hiperror",
            "e_outofmemory", "0x887a0005", "0x887a0006", "0x887a0007")):
        block_compute(str(error))


def require_algorithm(name):
    ensure_available()
    if active_backend() == WINDOWS_ML and name != "rmvpe":
        raise ValueError(UNSUPPORTED_WINML)


def actual_backend(environ=None):
    return (os.environ if environ is None else environ).get(ENV_ACTUAL)

# LUID is valid for this boot only. Never serialize it in the saved preference.
Adapter = namedtuple("Adapter", "name vendor_id dedicated_memory software luid", defaults=(None,))
Preference = namedtuple("Preference", "mode gpu force_fp32 dpdfnet_cuda", defaults=(False,))
Request = namedtuple("Request", "backend gpu force_fp32")
StartupPlan = namedtuple("StartupPlan", "preference backend fallback winml_device probe_winml",
                         defaults=(False, None, False))

DEFAULT_PREFERENCE = Preference(AUTO, None, False)


# ---------------------------------------------------------------------------------------------
# Saved choice.  Per machine (it names hardware), so it is not part of the portable backup.

def _clean_gpu(value):
    if not isinstance(value, dict) or not isinstance(value.get("name"), str) or not value["name"].strip():
        return None
    ordinal = value.get("ordinal", 0)
    if isinstance(ordinal, bool) or not isinstance(ordinal, int) or ordinal < 0:
        ordinal = 0
    return {"name": value["name"].strip(), "ordinal": ordinal}


def preference(value):
    """A valid Preference from any document; anything unreadable becomes the default."""
    if not isinstance(value, dict):
        return DEFAULT_PREFERENCE
    mode = value.get("mode")
    if mode == "directml":  # 3.1.x preference, kept on disk until a user saves settings
        mode = WINDOWS_ML
    gpu = _clean_gpu(value.get("gpu"))
    if mode in (WINDOWS_ML, AUTO) and gpu is not None:
        # Never resolve a corrupt explicit ordinal to a different adapter.
        ordinal = value["gpu"].get("ordinal")
        if type(ordinal) is not int or ordinal < 0:
            gpu = None
    return Preference(mode if mode in MODES else AUTO, gpu, value.get("force_fp32") is True,
                      value.get("dpdfnet_cuda") is True)


def _read_preference(data_dir):
    try:
        with _preference_lock:
            text = (Path(data_dir) / PREFERENCE_FILE).read_text(encoding="utf-8-sig")
        data = json.loads(text)
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def load_preference(data_dir):
    return preference(_read_preference(data_dir))


def _invalid_auto_gpu(raw, chosen):
    return chosen.mode == AUTO and raw.get("gpu") is not None and chosen.gpu is None


def invalid_auto_gpu(data_dir):
    """Let the settings UI explicitly repair a corrupt adapter selection."""
    raw = _read_preference(data_dir)
    return _invalid_auto_gpu(raw, preference(raw))


def save_preference(data_dir, value):
    path = Path(data_dir) / PREFERENCE_FILE
    document = {"version": 1, "mode": value.mode, "gpu": value.gpu,
                "force_fp32": bool(value.force_fp32), "dpdfnet_cuda": bool(value.dpdfnet_cuda)}
    path.parent.mkdir(parents=True, exist_ok=True)
    # Finish and close a private file before publishing it on Windows.
    temporary = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=path.name + ".", suffix=".tmp", delete=False)
    try:
        with temporary:
            json.dump(document, temporary, ensure_ascii=False, indent=2)
        with _preference_lock:
            os.replace(temporary.name, path)
    except BaseException:
        try:
            Path(temporary.name).unlink(missing_ok=True)
        except OSError:
            logger.warning("Could not remove temporary device preference", exc_info=True)
        raise


# ---------------------------------------------------------------------------------------------
# Hardware present right now.

# Preserve DXGI indices for ONNX even when a slot cannot be used for inference.
_UNAVAILABLE_SLOT = Adapter("", 0, 0, True)


def _indirect_display_only(luid):
    """DXGI can give a virtual display the name and vendor of its render GPU."""
    import ctypes as ct

    class OpenAdapter(ct.Structure):  # D3DKMT_OPENADAPTERFROMLUID
        _fields_ = [("low", ct.c_uint32), ("high", ct.c_uint32), ("handle", ct.c_uint32)]

    class AdapterQuery(ct.Structure):  # D3DKMT_QUERYADAPTERINFO
        _fields_ = [("handle", ct.c_uint32), ("type", ct.c_uint32),
                    ("data", ct.c_void_p), ("size", ct.c_uint32)]

    try:
        gdi = ct.windll.gdi32
        # Like CreateDXGIFactory1 below, keep function signatures local.
        # Sharing ctypes' cached function would race with another enumeration
        # whose structure classes have a different identity.
        open_adapter = gdi["D3DKMTOpenAdapterFromLuid"]
        query = gdi["D3DKMTQueryAdapterInfo"]
        close = gdi["D3DKMTCloseAdapter"]
        open_adapter.argtypes = [ct.POINTER(OpenAdapter)]
        query.argtypes = [ct.POINTER(AdapterQuery)]
        close.argtypes = [ct.POINTER(ct.c_uint32)]
        open_adapter.restype = query.restype = close.restype = ct.c_int32  # NTSTATUS
        request = OpenAdapter(luid & 0xFFFFFFFF, luid >> 32)
        if open_adapter(ct.byref(request)) != 0:
            return False
        try:
            flags = ct.c_uint32()
            # KMTQAITYPE_ADAPTERTYPE returns a D3DKMT_ADAPTERTYPE bit field.
            info = AdapterQuery(request.handle, 15, ct.addressof(flags), ct.sizeof(flags))
            if query(ct.byref(info)) != 0:
                return False
            render_supported, indirect_display = 0x01, 0x40
            return bool(flags.value & indirect_display) and not (flags.value & render_supported)
        finally:
            close(ct.byref(ct.c_uint32(request.handle)))
    except (AttributeError, OSError):
        # Missing KMT entry point or driver failure. Leave DXGI and the CUDA check intact.
        return False


def enumerate_adapters():
    """Display adapters in DXGI order; empty outside Windows or when the query fails."""
    if sys.platform != "win32":
        return []
    try:
        devices = _dxgi_adapters()
        for index, item in enumerate(devices):
            if not item.software and item.luid is not None and _indirect_display_only(item.luid):
                devices[index] = _UNAVAILABLE_SLOT
        return devices
    except Exception:  # pylint: disable=broad-exception-caught
        logger.exception("Display adapter query failed; using the default backend")
        return []


def _dxgi_adapters():
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class Description(ctypes.Structure):  # DXGI_ADAPTER_DESC1
        _fields_ = [("Description", wintypes.WCHAR * 128),
                    ("VendorId", wintypes.UINT), ("DeviceId", wintypes.UINT),
                    ("SubSysId", wintypes.UINT), ("Revision", wintypes.UINT),
                    ("DedicatedVideoMemory", ctypes.c_size_t),
                    ("DedicatedSystemMemory", ctypes.c_size_t),
                    ("SharedSystemMemory", ctypes.c_size_t),
                    ("AdapterLuid", LUID), ("Flags", wintypes.UINT)]

    def method(interface, index, *argument_types):
        table = ctypes.cast(interface, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argument_types)(table[index])

    factory_id = GUID(0x770AAE78, 0xF26F, 0x4DBA,  # IID_IDXGIFactory1
                      (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87))
    # Reuse the DLL but keep the local GUID signature private to this call.
    create = ctypes.windll.dxgi["CreateDXGIFactory1"]
    create.argtypes = [ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
    create.restype = ctypes.c_long
    factory = ctypes.c_void_p()
    if create(ctypes.byref(factory_id), ctypes.byref(factory)) < 0 or not factory:
        return []
    found = []
    try:
        # vtable slots: IUnknown 0-2 (2 = Release), IDXGIObject 3-6, IDXGIFactory 7-11,
        # IDXGIFactory1::EnumAdapters1 = 12; IDXGIAdapter 7-9, IDXGIAdapter1::GetDesc1 = 10.
        enumerate_one = method(factory, 12, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))
        for index in range(16):
            adapter = ctypes.c_void_p()
            if enumerate_one(factory, index, ctypes.byref(adapter)) < 0 or not adapter:
                break  # DXGI_ERROR_NOT_FOUND ends the list
            try:
                description = Description()
                if method(adapter, 10, ctypes.POINTER(Description))(adapter, ctypes.byref(description)) >= 0:
                    # ORT reports the unsigned 64-bit LUID as decimal metadata.
                    luid = description.AdapterLuid
                    adapter_id = ((luid.HighPart & 0xFFFFFFFF) << 32) | luid.LowPart
                    found.append(Adapter(description.Description.strip(), int(description.VendorId),
                                         int(description.DedicatedVideoMemory),
                                         bool(description.Flags & 2), adapter_id))  # DXGI_ADAPTER_FLAG_SOFTWARE
                else:
                    # Keep the slot so a failed description never renumbers later DXGI devices.
                    found.append(_UNAVAILABLE_SLOT)
            finally:
                method(adapter, 2)(adapter)
    finally:
        method(factory, 2)(factory)
    return found


def hardware_adapters(adapters):
    return [item for item in adapters if not item.software]


def selectable_adapters(adapters, backend):
    """Adapters a user may pick for *backend*, as (label, gpu) pairs for the settings list."""
    usable = hardware_adapters(adapters)
    if backend == CUDA:
        usable = [item for item in usable if item.vendor_id == VENDOR_NVIDIA]
    elif backend == WINDOWS_ML:
        usable = [item for item in usable if item.vendor_id in (VENDOR_AMD, VENDOR_INTEL)]
    elif backend == AUTO:
        usable = [item for item in usable if item.vendor_id in (VENDOR_NVIDIA, VENDOR_AMD, VENDOR_INTEL)]
    else:
        usable = []
    seen, result = {}, []
    for item in usable:
        ordinal = seen.get(_normal(item.name), 0)
        seen[_normal(item.name)] = ordinal + 1
        label = item.name if ordinal == 0 else "%s (%d)" % (item.name, ordinal + 1)
        result.append((label, {"name": item.name, "ordinal": ordinal}))
    return result


# ---------------------------------------------------------------------------------------------
# Backend and adapter resolution.

def ort_distribution_version(site=None):
    """Require one owner of the onnxruntime import, including after an in-place upgrade."""
    from importlib.metadata import distributions

    # These wheels overwrite the same Python package and native binding.
    names = ("onnxruntime", "onnxruntime-windowsml", "onnxruntime-directml",
             "onnxruntime-gpu", "onnxruntime-openvino")
    search = {} if site is None else {"path": [str(site)]}
    try:
        installed = [dist for name in names for dist in distributions(name=name, **search)]
        if len(installed) == 1:
            info = installed[0].metadata
            version = info.get("Version")
            if info.get("Name") == "onnxruntime" and version:
                return version
    except (OSError, ValueError, KeyError) as exc:
        raise ComputeUnavailableError("Cannot read ONNX Runtime package metadata") from exc
    raise ComputeUnavailableError("Expected a single installation of the onnxruntime package")


def cuda_runtime_available(root):
    """Read the bundled torch layout without loading torch or querying a driver.

    Source launches can use an external interpreter. Only suppress CUDA when
    the local Windows torch runtime is present and lacks its CUDA libraries.
    """
    lib = Path(root) / "runtime" / "Lib" / "site-packages" / "torch" / "lib"
    return (not (lib / "torch_cpu.dll").is_file() or
            all((lib / name).is_file() for name in ("torch_cuda.dll", "c10_cuda.dll")))


def runtime_adapters(adapters, has_cuda):
    """Keep the physical DXGI indices used by the AMD and Intel providers."""
    if has_cuda:
        return list(adapters)
    return [_UNAVAILABLE_SLOT if item.vendor_id == VENDOR_NVIDIA else item for item in adapters]


def winml_available(root):
    """Check the offline GPU runtime without loading torch or starting a driver."""
    root = Path(root)
    site = root / "runtime" / "Lib" / "site-packages"
    capi = site / "onnxruntime" / "capi"
    required = (capi / "onnxruntime.dll", capi / "onnxruntime_pybind11_state.pyd",
                capi / "onnxruntime_providers_shared.dll", root / "assets" / "rmvpe" / "rmvpe.onnx")
    if not all(p.is_file() for p in required):
        return False
    try:
        ort_distribution_version(site)
    except ComputeUnavailableError:
        return False
    return True


def _winml_candidates(adapters):
    """Rank by dedicated memory after assigning name ordinals in original DXGI order."""
    hardware = [(i, a) for i, a in enumerate(adapters)
                if not a.software and a.vendor_id in (VENDOR_AMD, VENDOR_INTEL)]
    choices = selectable_adapters(adapters, WINDOWS_ML)
    candidates = [(index, gpu) for (index, item), (_, gpu) in zip(hardware, choices)
                  if item.name.strip()]
    return sorted(candidates, key=lambda pair: adapters[pair[0]].dedicated_memory, reverse=True)


def _default_gpu(adapters):
    candidates = _winml_candidates(adapters)
    return candidates[0][1] if candidates else None


def _adapter_index(gpu, adapters):
    devices = [(i, device.name) for i, device in enumerate(adapters) if not device.software]
    match = match_device([name for _, name in devices], gpu)
    return None if match is None else devices[match][0]


def winml_vendor(gpu, adapters):
    index = _adapter_index(gpu, adapters) if gpu else None
    if index is not None and adapters[index].vendor_id in (VENDOR_AMD, VENDOR_INTEL):
        return adapters[index].vendor_id
    return None


def _winml_index(gpu, adapters):
    index = _adapter_index(gpu, adapters) if gpu else None
    if index is not None and adapters[index].vendor_id in (VENDOR_AMD, VENDOR_INTEL):
        return index
    return None


def load_effective_preference(data_dir, adapters):
    raw = _read_preference(data_dir)
    return effective_preference(preference(raw), adapters,
                                legacy=raw.get("mode") == "directml" and raw.get("gpu") is None)


def effective_preference(chosen, adapters, *, legacy=False):
    """Old experimental builds also allowed selecting an NVIDIA GPU under WinML."""
    if legacy and any(a.vendor_id == VENDOR_NVIDIA for a in hardware_adapters(adapters)):
        return chosen._replace(mode=CUDA)
    if chosen.mode == WINDOWS_ML and chosen.gpu and auto_gpu_backend(chosen.gpu, adapters) == CUDA:
        return chosen._replace(mode=CUDA)
    return chosen


def _confirm_auto_winml(adapters, preferred):
    """Only the preparation worker may load drivers, before opening any model."""
    from infer.modules.onnx.winml_session import device_info

    candidates = _winml_candidates(adapters)
    if not candidates or candidates[0][0] != preferred:
        fail_compute(UNAVAILABLE)
    errors = []
    for index, gpu in candidates:
        try:
            # The native providers know the supported architectures and driver requirements.
            device = device_info(index)
        except ComputeUnavailableError as exc:
            errors.append(f"{gpu['name']}: {exc}")
            continue
        luid = adapters[index].luid
        if ((luid is not None and device.get("LUID") != str(luid))
                or enumerate_adapters() != adapters):
            fail_compute(UNAVAILABLE)
        # Freeze the choice for subsequent engines and workers. Never edit compute.json.
        os.environ[ENV_GPU] = json.dumps(gpu, ensure_ascii=True)
        os.environ[ENV_WINML_DEVICE] = str(index)
        os.environ.pop(ENV_WINML_PROBE, None)
        return index
    fail_compute("No usable ONNX GPU. " + " | ".join(errors))


def winml_device_id():
    """Revalidate the startup decision before preparing an ONNX GPU session."""
    with _winml_choice_lock:
        ensure_available()
        if active_backend() != WINDOWS_ML:
            raise ComputeUnavailableError(UNAVAILABLE)
        adapters = enumerate_adapters()
        index = _winml_index(request_from_environment().gpu, adapters)
        if index is None or os.environ.get(ENV_WINML_DEVICE) != str(index):
            fail_compute(UNAVAILABLE)
        if os.environ.get(ENV_WINML_PROBE) == "1":
            return _confirm_auto_winml(adapters, index)
        return index


def resolve_backend(mode, adapters, winml_available=True):
    """Prefer CUDA on NVIDIA, then the vendor provider on AMD or Intel."""
    if mode in BACKENDS:
        return mode
    devices = hardware_adapters(adapters)
    if any(a.vendor_id == VENDOR_NVIDIA for a in devices):
        return CUDA
    if winml_available and any(a.vendor_id in (VENDOR_AMD, VENDOR_INTEL) for a in devices):
        return WINDOWS_ML
    return CPU


def auto_gpu_backend(gpu, adapters):
    """Resolve a saved adapter even when the default device is a different vendor."""
    index = _adapter_index(gpu, adapters)
    if index is not None:
        vendor = adapters[index].vendor_id
        if vendor == VENDOR_NVIDIA:
            return CUDA
        if vendor in (VENDOR_AMD, VENDOR_INTEL):
            return WINDOWS_ML
    return None


def plan_startup(root, data_dir, adapters=None):
    """Resolve the device without altering saved preferences or starting another host."""
    raw = _read_preference(data_dir)
    chosen = preference(raw)
    if chosen.mode == CPU:
        return StartupPlan(chosen, CPU)
    has_cuda = cuda_runtime_available(root)
    if chosen.mode == CUDA:
        return StartupPlan(chosen, CUDA, not has_cuda)
    devices = runtime_adapters(enumerate_adapters() if adapters is None else adapters, has_cuda)
    legacy = raw.get("mode") == "directml" and raw.get("gpu") is None
    chosen = effective_preference(chosen, devices, legacy=legacy)
    available = winml_available(root)
    backend = resolve_backend(chosen.mode, devices, available)
    if _invalid_auto_gpu(raw, chosen):
        return StartupPlan(chosen, backend, True)
    if chosen.mode == AUTO and chosen.gpu:
        # A saved device takes precedence over the default on mixed GPU hosts.
        selected = auto_gpu_backend(chosen.gpu, devices)
        if selected is None:
            return StartupPlan(chosen, backend, True)
        backend = selected
    if backend != WINDOWS_ML:
        return StartupPlan(chosen, backend)
    if not available:
        return StartupPlan(chosen, backend, True)
    probe = False
    if chosen.gpu is None and raw.get("gpu") is None and (legacy or chosen.mode == AUTO):
        candidates = _winml_candidates(devices)
        if candidates:
            chosen = chosen._replace(gpu=candidates[0][1])
            probe = len(candidates) > 1
    index = _winml_index(chosen.gpu, devices)
    return StartupPlan(chosen, backend, index is None, index, probe)


def apply_environment(plan, environ=None):
    """Publish the decision to configs.config and to child processes of this launch."""
    environ = os.environ if environ is None else environ
    values = {
        ENV_BACKEND: plan.backend,
        ENV_GPU: json.dumps(plan.preference.gpu, ensure_ascii=True) if plan.preference.gpu else None,
        ENV_FORCE_FP32: "1" if plan.preference.force_fp32 else None,
        ENV_DPDFNET_CUDA: "1" if plan.preference.dpdfnet_cuda and plan.backend == CUDA and not plan.fallback else None,
        **dict.fromkeys(_LEGACY_ENV),
        ENV_ACTUAL: None,
        ENV_BLOCKED: UNAVAILABLE if plan.fallback else None,
        ENV_WINML_DEVICE: str(plan.winml_device) if plan.winml_device is not None else None,
        ENV_WINML_PROBE: "1" if plan.probe_winml and not plan.fallback else None,
    }
    for name, value in values.items():
        if value is None:
            environ.pop(name, None)
        else:
            environ[name] = value


def active_backend(environ=None):
    """The backend published for this process, or None when nothing was decided (tools, tests)."""
    value = (os.environ if environ is None else environ).get(ENV_BACKEND)
    return value if value in BACKENDS else None


def dpdfnet_cuda_requested():
    """This choice is per machine, frozen at startup, and independent of voice presets."""
    return (active_backend() == CUDA and os.environ.get(ENV_DPDFNET_CUDA) == "1"
            and not os.environ.get(ENV_BLOCKED))


def dpdfnet_cuda_device(config):
    """Use the exact adapter selected for the RVC engine, never the implicit default GPU."""
    device = str(getattr(config, "device", ""))
    if dpdfnet_cuda_requested() and re.fullmatch(r"cuda:[0-9]+", device):
        return device
    return None


def request_from_environment(environ=None):
    """The decision as configs.config reads it."""
    environ = os.environ if environ is None else environ
    gpu = None
    try:
        gpu = _clean_gpu(json.loads(environ.get(ENV_GPU) or "null"))
    except ValueError:
        pass
    return Request(active_backend(environ), gpu, environ.get(ENV_FORCE_FP32) == "1")


# ---------------------------------------------------------------------------------------------
# A device switch restarts this same launcher. TTS workers also receive a clean environment.

def launch_command(root, executable=None):
    executable = Path(executable if executable is not None else sys.executable)
    if executable.stem.lower() in ("python", "pythonw"):
        return [str(Path(root) / "runtime" / executable.name), "-B",
                str(Path(root) / "rvc_ui_layout_prototype" / "app.py")]
    return [str(executable)]


def launch_environment(environ=None):
    result = dict(os.environ if environ is None else environ)
    for name in (ENV_BACKEND, ENV_GPU, ENV_FORCE_FP32, ENV_DPDFNET_CUDA, ENV_ACTUAL, ENV_BLOCKED,
                 ENV_WINML_DEVICE, ENV_WINML_PROBE, "BLACKWHALE_RUNTIME_LAYOUT", *_LEGACY_ENV):
        result.pop(name, None)
    if result.pop("RVC_CUDA_GRAPH_AUTO", None) == result.get("RVC_CUDA_GRAPH"):
        result.pop("RVC_CUDA_GRAPH", None)
    return result


def relaunch(root, executable=None, environ=None, popen=subprocess.Popen):
    return popen(launch_command(root, executable), cwd=str(root),
                 env=launch_environment(environ), close_fds=True)


# ---------------------------------------------------------------------------------------------
# Device index inside a backend (used by configs.config once torch is loaded).

def _normal(name):
    return " ".join(str(name or "").split("\0", 1)[0].split()).casefold()


def cuda_arch_supported(capability: tuple, arch_list: list) -> bool:
    """A compatible cubin or PTX can work even if the exact SM is missing.

    If the wheel does not expose its architecture list, defer to the kernel probe.
    """
    major, minor = capability
    found = False
    for arch in arch_list:
        match = re.fullmatch(r"(sm|compute)_([0-9]+)([0-9])", arch)
        if match is None:
            continue
        found = True
        target = (int(match[2]), int(match[3]))
        if target <= (major, minor) and (match[1] == "compute" or target[0] == major):
            return True
    return not found

def first_compatible_cuda(cuda):
    """The first visible adapter compatible with this build, or None if all are excluded."""
    count = cuda.device_count()
    try:
        arches = cuda.get_arch_list()
    except Exception:
        arches = []
    for index in range(count):
        if cuda_arch_supported(cuda.get_device_capability(index), arches):
            return index
    return None


def match_device(names, gpu):
    """Index of the chosen adapter among this backend's device names, or None."""
    if not gpu:
        return None
    matches = [index for index, name in enumerate(names) if _normal(name) == _normal(gpu.get("name"))]
    ordinal = int(gpu.get("ordinal", 0))
    if not matches or ordinal < 0 or ordinal >= len(matches):
        return None
    return matches[ordinal]
