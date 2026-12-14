"""Processing backend choice (CUDA / DirectML / CPU), decided before torch is imported.  [BETA]

The two GPU backends cannot share one runtime: the CUDA build needs a current torch, while
torch-directml is tied to an older one.  An installation therefore carries two runtimes,
``runtime`` (CUDA, also CPU) and ``runtime-dml`` (DirectML), and switching means restarting
the app into the other one.

Standard library only.  Imported by the UI entry point before any heavy import, by
``configs.config`` (to apply the choice) and by the settings dialog.  Nothing here may
silently change an explicitly selected backend after a failure.
"""
from collections import namedtuple
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading

logger = logging.getLogger(__name__)

AUTO, CUDA, DIRECTML, CPU = "auto", "cuda", "directml", "cpu"
MODES = (AUTO, CUDA, DIRECTML, CPU)
BACKENDS = (CUDA, DIRECTML, CPU)

# Read by the launchers (packaging/Launcher.cs, tools/DevLauncher.cs): "dml" loads runtime-dml.
# Child processes (multiprocessing spawn re-runs the launcher) inherit it and load the same runtime.
ENV_RUNTIME = "BLACKWHALE_RUNTIME"
# Read by configs.config: the backend this process must use.
ENV_BACKEND = "BLACKWHALE_COMPUTE"
# Read by configs.config: JSON {"name": ..., "ordinal": ...} of the chosen adapter; unset = automatic.
ENV_GPU = "BLACKWHALE_GPU"
# Read by configs.config: "1" = never use half precision (FP16).
ENV_FORCE_FP32 = "BLACKWHALE_FORCE_FP32"
# Set for the one relaunch into the other runtime, so a failed switch cannot loop.
ENV_HOP = "BLACKWHALE_RUNTIME_HOP"
ENV_ACTUAL = "BLACKWHALE_COMPUTE_ACTUAL"
ENV_BLOCKED = "BLACKWHALE_COMPUTE_BLOCKED"
ENV_DML_ORT_DEVICE = "BLACKWHALE_DML_ORT_DEVICE"

DEFAULT_RUNTIME = "runtime"
DML_RUNTIME = "runtime-dml"
PREFERENCE_FILE = "compute.json"
# Exists from the moment the DirectML runtime is started until its window is up.  Still there
# at the next start means that start never finished, so that launch stays in the default runtime.
START_MARKER = "compute-start.json"

VENDOR_NVIDIA, VENDOR_AMD, VENDOR_INTEL = 0x10DE, 0x1002, 0x8086

# Features hidden while DirectML is active (from reading the engine code; to be confirmed on real
# AMD/Intel hardware):
#   crepe             - unsupported; requires an explicit alternative, preserving the saved value
#   vocoder           - phase vocoder needs complex FFT, skipped by the engine on DirectML
#   force_fp32        - DirectML always runs FP32
DIRECTML_HIDDEN_FEATURES = frozenset({"crepe", "vocoder", "force_fp32"})
UNSUPPORTED_CREPE = 'DirectMLではCREPEを使用できません。保存された設定は保持されます。別のアルゴリズムを選択してください。'
UNAVAILABLE = '処理デバイスを使用できません。設定でデバイスを変更するか、CPUでの再起動を選択してください。'
VOCODER_NOTICE = 'DirectMLではボコーダーを適用しません。保存された設定は保持されます。'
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
    if active_backend() not in (CUDA, DIRECTML) or os.environ.get(ENV_BLOCKED):
        return
    text = str(error).lower()
    if isinstance(error, ComputeUnavailableError) or any(token in text for token in (
            "cuda error", "cuda out of memory", "cuda is not available", "dxgi_error_device",
            "dml execution", "dml_execution", "directml device", "privateuseone", "privateuse1",
            "e_outofmemory", "0x887a0005", "0x887a0006", "0x887a0007")):
        block_compute(str(error))


def require_algorithm(name):
    ensure_available()
    if name == "crepe" and feature_hidden("crepe"):
        raise ValueError(UNSUPPORTED_CREPE)


def actual_backend(environ=None):
    return (os.environ if environ is None else environ).get(ENV_ACTUAL)

Adapter = namedtuple("Adapter", "name vendor_id dedicated_memory software")
Preference = namedtuple("Preference", "mode gpu force_fp32")
Request = namedtuple("Request", "backend gpu force_fp32")
StartupPlan = namedtuple("StartupPlan", "preference backend runtime relaunch fallback", defaults=(False,))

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
    return Preference(mode if mode in MODES else AUTO,
                      _clean_gpu(value.get("gpu")),
                      value.get("force_fp32") is True)


def load_preference(data_dir):
    try:
        return preference(json.loads((Path(data_dir) / PREFERENCE_FILE).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return DEFAULT_PREFERENCE


def save_preference(data_dir, value):
    path = Path(data_dir) / PREFERENCE_FILE
    document = {"version": 1, "mode": value.mode, "gpu": value.gpu, "force_fp32": bool(value.force_fp32)}
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(str(temporary), str(path))


# ---------------------------------------------------------------------------------------------
# Hardware present right now.

def enumerate_adapters():
    """Display adapters in DXGI order; empty outside Windows or when the query fails."""
    if sys.platform != "win32":
        return []
    try:
        return _dxgi_adapters()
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
    create = ctypes.WinDLL("dxgi").CreateDXGIFactory1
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
                    found.append(Adapter(description.Description.strip(), int(description.VendorId),
                                         int(description.DedicatedVideoMemory),
                                         bool(description.Flags & 2)))  # DXGI_ADAPTER_FLAG_SOFTWARE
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
    elif backend != DIRECTML:
        usable = []
    seen, result = {}, []
    for item in usable:
        ordinal = seen.get(_normal(item.name), 0)
        seen[_normal(item.name)] = ordinal + 1
        label = item.name if ordinal == 0 else "%s (%d)" % (item.name, ordinal + 1)
        result.append((label, {"name": item.name, "ordinal": ordinal}))
    return result


# ---------------------------------------------------------------------------------------------
# Which backend, which runtime.

def dml_runtime_available(root):
    return (Path(root) / DML_RUNTIME / "python39.dll").is_file()


def current_runtime(prefix=None):
    name = Path(prefix if prefix is not None else sys.prefix).name.lower()
    return DML_RUNTIME if name == DML_RUNTIME else DEFAULT_RUNTIME


def runtime_for(backend):
    return DML_RUNTIME if backend == DIRECTML else DEFAULT_RUNTIME


def resolve_backend(mode, adapters, dml_available):
    """The backend a mode means on this machine.

    Automatic chooses usable installed backends. Explicit choices are preserved even
    when unavailable; startup then requests consent before changing to CPU.
    """
    if mode == CPU:
        return CPU
    if mode == DIRECTML:
        return DIRECTML
    if mode == AUTO:
        real = hardware_adapters(adapters)
        if any(item.vendor_id == VENDOR_NVIDIA for item in real):
            return CUDA
        if real and dml_available:
            return DIRECTML
        return CPU
    return CUDA


def _saved_backend(root, data_dir, adapters=None):
    chosen = load_preference(data_dir)
    available = dml_runtime_available(root)
    if adapters is None:
        # Automatic must distinguish real CPU selection from a failed CUDA start.
        adapters = enumerate_adapters() if chosen.mode == AUTO else []
    return chosen, resolve_backend(chosen.mode, adapters, available)


def wanted_runtime(root, data_dir, adapters=None):
    """The runtime folder the saved choice needs on this machine."""
    return runtime_for(_saved_backend(root, data_dir, adapters)[1])


def plan_startup(root, data_dir, environ=None, prefix=None, adapters=None):
    """What this launch should run on, and whether it has to restart into the other runtime."""
    environ = os.environ if environ is None else environ
    chosen, backend = _saved_backend(root, data_dir, adapters)
    wanted, here = runtime_for(backend), current_runtime(prefix)
    if backend == DIRECTML and not dml_runtime_available(root):
        return StartupPlan(chosen, backend, here, False, True)
    if wanted == here:
        return StartupPlan(chosen, backend, here, False)
    if wanted == DML_RUNTIME and start_unfinished(data_dir):
        # The last start of the DirectML runtime never got as far as a window (broken runtime,
        # crash while loading).  Run this launch on the default runtime and say so; the marker
        # is cleared, so the launch after this one tries DirectML again.
        clear_start(data_dir)
        return StartupPlan(chosen, backend, here, False, True)
    if not environ.get(ENV_HOP):
        return StartupPlan(chosen, backend, wanted, True)
    # Already relaunched once and still in the other runtime (the launcher fell back, or this
    # is a bare interpreter): never loop, use what this runtime can do.
    return StartupPlan(chosen, backend, here, False, True)


def apply_environment(plan, environ=None):
    """Publish the decision to configs.config and to child processes of this launch."""
    environ = os.environ if environ is None else environ
    values = {
        ENV_BACKEND: plan.backend,
        ENV_GPU: json.dumps(plan.preference.gpu, ensure_ascii=True) if plan.preference.gpu else None,
        ENV_FORCE_FP32: "1" if plan.preference.force_fp32 else None,
        ENV_RUNTIME: "dml" if plan.runtime == DML_RUNTIME else None,
        ENV_HOP: None,
        ENV_ACTUAL: None,
        ENV_BLOCKED: UNAVAILABLE if plan.fallback else None,
        ENV_DML_ORT_DEVICE: None,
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


def feature_hidden(name, environ=None):
    return active_backend(environ) == DIRECTML and name in DIRECTML_HIDDEN_FEATURES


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
# Restarting into a runtime.

def launch_command(root, runtime, executable=None):
    executable = Path(executable if executable is not None else sys.executable)
    if executable.stem.lower() in ("python", "pythonw"):
        # Started from source: the runtime is chosen by the interpreter path itself.
        return [str(Path(root) / runtime / executable.name),
                str(Path(root) / "rvc_ui_layout_prototype" / "app.py")]
    return [str(executable)]  # a launcher; it reads ENV_RUNTIME


def launch_environment(runtime, environ=None, hop=False):
    result = dict(os.environ if environ is None else environ)
    for name in (ENV_BACKEND, ENV_GPU, ENV_FORCE_FP32, ENV_HOP, ENV_RUNTIME,
                 ENV_ACTUAL, ENV_BLOCKED, ENV_DML_ORT_DEVICE):
        result.pop(name, None)  # the new process decides again from the saved choice
    # Keep an explicit user override, but never inherit a previous device's automatic result.
    if result.pop("RVC_CUDA_GRAPH_AUTO", None) == result.get("RVC_CUDA_GRAPH"):
        result.pop("RVC_CUDA_GRAPH", None)
    if runtime == DML_RUNTIME:
        result[ENV_RUNTIME] = "dml"
    if hop:
        result[ENV_HOP] = "1"
    return result


def relaunch(root, runtime, hop=False, executable=None, environ=None, popen=subprocess.Popen, data_dir=None):
    if runtime == DML_RUNTIME and data_dir is not None:
        mark_start(data_dir)
    return popen(launch_command(root, runtime, executable), cwd=str(root),
                 env=launch_environment(runtime, environ, hop), close_fds=True)


def mark_start(data_dir):
    """Remember that the DirectML runtime is being started (see START_MARKER). Never raises."""
    try:
        (Path(data_dir) / START_MARKER).write_text(json.dumps({"runtime": DML_RUNTIME}), encoding="utf-8")
    except OSError:
        logger.exception("Could not write the DirectML start marker")


def clear_start(data_dir):
    try:
        (Path(data_dir) / START_MARKER).unlink()
    except FileNotFoundError:
        pass
    except OSError:
        logger.exception("Could not remove the DirectML start marker")


def start_unfinished(data_dir):
    return (Path(data_dir) / START_MARKER).is_file()


# ---------------------------------------------------------------------------------------------
# Device index inside a backend (used by configs.config once torch is loaded).

def _normal(name):
    # torch-directml 0.2.5 may include the C-string terminator; DXGI does not.
    return " ".join(str(name or "").split("\0", 1)[0].split()).casefold()


def match_device(names, gpu):
    """Index of the chosen adapter among this backend's device names, or None."""
    if not gpu:
        return None
    matches = [index for index, name in enumerate(names) if _normal(name) == _normal(gpu.get("name"))]
    ordinal = int(gpu.get("ordinal", 0))
    if not matches or ordinal < 0 or ordinal >= len(matches):
        return None
    return matches[ordinal]


def prefer_discrete(names, adapters):
    """Index of the device with the most dedicated video memory, or None when nothing matches.

    Integrated graphics report little dedicated memory, so this picks a discrete card first.
    Ties keep the earlier device.
    """
    best = None
    for index, name in enumerate(names):
        memory = [item.dedicated_memory for item in hardware_adapters(adapters) if _normal(item.name) == _normal(name)]
        if memory and (best is None or max(memory) > best[0]):
            best = (max(memory), index)
    return None if best is None else best[1]


def directml_onnx_index(names, index, adapters):
    """Map the selected torch-directml device to ORT's DXGI enumeration (includes software)."""
    if index < 0 or index >= len(names):
        raise ValueError("DirectML device index is unavailable")
    name = names[index]
    ordinal = sum(_normal(other) == _normal(name) for other in names[:index])
    matches = [i for i, item in enumerate(adapters)
               if not item.software and _normal(item.name) == _normal(name)]
    if ordinal >= len(matches):
        raise ValueError("Cannot map the selected DirectML GPU to an ONNX device: " + name)
    return matches[ordinal]


def onnx_device_for(device):
    value = os.environ.get(ENV_DML_ORT_DEVICE)
    if value is not None:
        return int(value)
    import torch_directml
    names = [torch_directml.device_name(i) for i in range(torch_directml.device_count())]
    index = getattr(device, "index", None)
    if index is None:
        parts = str(device).split(":")
        index = int(parts[1]) if len(parts) == 2 else torch_directml.default_device()
    return directml_onnx_index(names, index, enumerate_adapters())
