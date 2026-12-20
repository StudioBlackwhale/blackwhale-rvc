"""Offline ONNX Runtime sessions for AMD, Intel and CPU.

One session belongs to one engine. Disallow a provider switch after construction.
Normal runs have profiling disabled. A diagnostic can opt in for its own thread.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from importlib import metadata
from pathlib import Path
from threading import Event, Lock
import uuid

from configs.compute_backend import ComputeUnavailableError, ort_distribution_version
from . import vendor_ep

_PROFILE = ContextVar("winml_profile", default=None)


@contextmanager
def profile_sessions(directory):
    """Capture ORT node placement only for sessions opened within this scope."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    token = _PROFILE.set(directory)
    try:
        yield
    finally:
        _PROFILE.reset(token)


def graph_versions(*extra):
    """Record the same unambiguous runtime identity in every exported graph cache."""
    packages = ("torch", "onnx", "onnxscript", "onnx-ir", "numpy", *extra)
    versions = {"onnxruntime": ort_distribution_version()}
    versions.update({name: metadata.version(name) for name in packages})
    return versions


def _runtime():
    """Report a damaged or incompatible native provider as a device failure."""
    try:
        import onnxruntime as ort
    except (ImportError, OSError, RuntimeError) as exc:
        raise ComputeUnavailableError("Unable to load ONNX Runtime") from exc
    if not all(callable(getattr(ort, name, None)) for name in
               ("register_execution_provider_library", "get_ep_devices", "InferenceSession", "SessionOptions")):
        raise ComputeUnavailableError("Incomplete ONNX Runtime installation")
    if getattr(ort, "__version__", None) != ort_distribution_version():
        raise ComputeUnavailableError("ONNX Runtime version does not match its package metadata")
    return ort


def device_info(device_id, ort=None):
    if type(device_id) is not int or device_id < 0:
        raise ValueError("Expected a non-negative DXGI adapter number")
    if ort is None:
        ort = _runtime()
    return vendor_ep.resolve(ort, device_id)[0]


class Session:
    def __init__(self, session, device, profiling=False):
        self._session = session
        self._closed = Event()
        self._lock = Lock()
        self.device = device
        self._profiling = profiling
        self.profile = None
        self._inputs = tuple(session.get_inputs())
        self._outputs = tuple(session.get_outputs())
        self._providers = tuple(session.get_providers())

    def get_inputs(self):
        return list(self._inputs)

    def get_outputs(self):
        return list(self._outputs)

    def get_providers(self):
        return list(self._providers)

    def run(self, output_names, input_feed, run_options=None):
        if self._closed.is_set():
            raise RuntimeError("Session closed")
        with self._lock:
            if self._closed.is_set():
                raise RuntimeError("Session closed")
            if run_options is None:
                return self._session.run(output_names, input_feed)
            return self._session.run(output_names, input_feed, run_options)

    def close(self):
        self._closed.set()
        with self._lock:
            session, self._session = self._session, None
            if session is not None and self._profiling:
                self.profile = session.end_profiling()


def open_session(path, device_id):
    """None explicitly requests CPU for diagnostic comparisons."""
    ort = _runtime()
    cpu = "CPUExecutionProvider"
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    opts.inter_op_num_threads = 1
    opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    opts.enable_mem_pattern = False
    directory = _PROFILE.get()
    if directory is not None:
        opts.enable_profiling = True
        opts.profile_file_prefix = str(directory / (Path(path).stem + "-" + uuid.uuid4().hex))
    if device_id is None:
        device, provider = None, cpu
        session = ort.InferenceSession(str(path), sess_options=opts, providers=[cpu], enable_fallback=False)
    else:
        device, ep, options = vendor_ep.resolve(ort, device_id)
        provider = device["provider"]
        try:
            opts.add_provider_for_devices([ep], options)
            if provider == vendor_ep.AMD:
                for key in options:
                    if opts.get_session_config_entry("ep.amdgpuexecutionprovider." + key) != options[key]:
                        raise ComputeUnavailableError(f"AMD provider ignored {key}")
            # Supplying 'providers' here would override the selected OrtEpDevice.
            session = ort.InferenceSession(str(path), sess_options=opts, enable_fallback=False)
        except Exception as exc:
            raise ComputeUnavailableError(f"Cannot open {provider} for {Path(path).name}: {exc}") from exc
    try:
        session.disable_fallback()
        actual = session.get_providers()
        if not actual or actual[0] != provider or set(actual) - {provider, cpu}:
            raise ComputeUnavailableError("ONNX Runtime did not open the requested provider")
        if device is not None:
            live = device_info(device_id, ort)
            keys = ("LUID", "DeviceId", "provider", "version", "hip_ordinal", "arch", "ov_device")
            if any(live.get(key) != device.get(key) for key in keys):
                raise ComputeUnavailableError("GPU adapter changed during initialization")
        return Session(session, device, profiling=directory is not None)
    finally:
        # A failed check can leave its traceback on a Future. Avoid pinning the
        # native model and device allocations until that Future is discarded.
        del session
