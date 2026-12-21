import logging
import os
import threading
import time
import weakref
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

import torch


logger = logging.getLogger(__name__)

ENV_NAME = "RVC_CUDA_GRAPH"
AUTO_ENV_NAME = "RVC_CUDA_GRAPH_AUTO"
MAX_CACHE_ENV = "RVC_CUDA_GRAPH_MAX_CACHE"
_probe_lock = threading.Lock()
_probe_result = None
# Only one graph capture may be active in the process. Replays do not take
# this lock, and the owner lock is never held across CUDA work.
_capture_lock = threading.RLock()
_owner_lock = threading.Lock()
_retire_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cuda-graph-retire")


def _device_type(device):
    if isinstance(device, torch.device):
        return device.type
    return str(device).split(":", 1)[0].lower()


def _cuda_device(device):
    parsed = device if isinstance(device, torch.device) else torch.device(device)
    if parsed.index is None:
        parsed = torch.device("cuda", torch.cuda.current_device())
    return parsed


def _clone_output(value):
    if torch.is_tensor(value):
        return value.clone()
    if isinstance(value, tuple):
        return tuple(_clone_output(item) for item in value)
    if isinstance(value, list):
        return [_clone_output(item) for item in value]
    if isinstance(value, dict):
        return {key: _clone_output(item) for key, item in value.items()}
    return value


def detect_cuda_graph_support(device):
    if _device_type(device) != "cuda" or not torch.cuda.is_available():
        return False
    if not hasattr(torch.cuda, "CUDAGraph") or not hasattr(torch.cuda, "graph"):
        return False
    cuda_device = _cuda_device(device)
    try:
        with _capture_lock, torch.cuda.device(cuda_device):
            current = torch.cuda.current_stream(cuda_device)
            warmup = torch.cuda.Stream(device=cuda_device)
            warmup.wait_stream(current)
            with torch.cuda.stream(warmup):
                probe = torch.arange(32, device=cuda_device, dtype=torch.float32)
                for _ in range(3):
                    expected = probe.square().add_(1)
            current.wait_stream(warmup)
            torch.cuda.synchronize(cuda_device)
            graph = torch.cuda.CUDAGraph()
            with torch.cuda.graph(graph, stream=warmup):
                captured = probe.square() + 1
            probe.copy_(torch.arange(32, device=cuda_device, dtype=torch.float32))
            graph.replay()
            torch.cuda.synchronize(cuda_device)
            valid = torch.equal(
                captured.cpu(), torch.arange(32, dtype=torch.float32).square() + 1
            )
            del captured, expected, graph, probe
            return bool(valid)
    except Exception:
        logger.exception("CUDA Graph support probe failed on %s", cuda_device)
        return False


def _user_preference():
    value = os.environ.get(ENV_NAME)
    # Older processes exported an automatic result with this marker.
    return None if value == os.environ.get(AUTO_ENV_NAME) else value


def configure_cuda_graph(device):
    """Probe each ordinal once. Never export a device verdict as user policy."""
    global _probe_result
    if _device_type(device) != "cuda" or _user_preference() == "0":
        return False
    try:
        device = _cuda_device(device)
    except (AssertionError, RuntimeError):
        return False
    with _probe_lock:
        if _probe_result is None:
            _probe_result = {}
        if device.index not in _probe_result:
            _probe_result[device.index] = detect_cuda_graph_support(device)
        return _probe_result[device.index]


def cuda_graph_enabled(device):
    if _device_type(device) != "cuda":
        return False
    preference = _user_preference()
    if preference == "0":
        return False
    try:
        index = _cuda_device(device).index
    except (AssertionError, RuntimeError):
        return False
    result = (_probe_result or {}).get(index)
    if result is not None:
        return result
    # The client configures its adapter before streaming. An explicitly
    # enabled standalone caller must still pass the device probe.
    return preference == "1" and configure_cuda_graph(device)


def _tensor_signature(tensor):
    return (
        tuple(tensor.shape),
        tuple(tensor.stride()),
        str(tensor.dtype),
        str(tensor.device),
        bool(tensor.requires_grad),
    )


class _CapturedCall:
    def __init__(self, function, inputs):
        started = time.perf_counter()
        self.device = inputs[0].device
        with _capture_lock, torch.cuda.device(self.device), torch.no_grad():
            self.inputs = tuple(torch.empty_like(value) for value in inputs)
            for static, value in zip(self.inputs, inputs):
                static.copy_(value)
            current = torch.cuda.current_stream(self.device)
            stream = torch.cuda.Stream(device=self.device)
            stream.wait_stream(current)
            with torch.cuda.stream(stream):
                for _ in range(3):
                    function(*self.inputs)
            current.wait_stream(stream)
            self.graph = torch.cuda.CUDAGraph()
            # torch.cuda.graph's default capture stream is shared across devices.
            with torch.cuda.graph(self.graph, stream=stream):
                self.output = function(*self.inputs)
        self.capture_ms = (time.perf_counter() - started) * 1000.0
        self.done_event = None

    def replay(self, inputs):
        # The cache lock protects launch through event recording. The audio
        # callback's current CUDA device may differ from the selected adapter.
        with torch.cuda.device(self.device):
            stream = torch.cuda.current_stream(self.device)
            if self.done_event is not None:
                stream.wait_event(self.done_event)
            event = torch.cuda.Event(blocking=False)
            try:
                for static, value in zip(self.inputs, inputs):
                    static.copy_(value, non_blocking=True)
                self.graph.replay()
                return _clone_output(self.output)
            finally:
                event.record(stream)
                self.done_event = event


def _wait_until_done(entry):
    # Keep the graph, static buffers and outputs alive while the GPU is using
    # them. The stream event includes the final output copies.
    try:
        entry.done_event.synchronize()
    except RuntimeError:
        logger.exception("CUDA Graph completion failed on %s", entry.device)


def _retire(entry):
    if entry.done_event is None:
        return
    try:
        if not entry.done_event.query():
            _retire_pool.submit(_wait_until_done, entry)
    except RuntimeError:
        # The executor may have stopped during interpreter shutdown.
        _wait_until_done(entry)


def _release_entries(entries):
    while entries:
        _retire(entries.popitem()[1])


class _GraphCache:
    def __init__(self):
        self.entries = OrderedDict()
        self.closed = False
        # Owners can be dropped directly when switching models.
        self.release = weakref.finalize(self, _release_entries, self.entries)
        self.release.atexit = False
        self.failures = set()
        self.lock = threading.RLock()
        self.capture_count = 0
        self.replay_count = 0
        self.fallback_count = 0
        self.eviction_count = 0
        self.capture_ms = 0.0

    def run(self, key, function, inputs):
        signature = key + tuple(_tensor_signature(value) for value in inputs)
        with self.lock:
            if self.closed or signature in self.failures:
                self.fallback_count += 1
                return function(*inputs)
            entry = self.entries.get(signature)
            if entry is None:
                try:
                    entry = _CapturedCall(function, inputs)
                except Exception:
                    self.failures.add(signature)
                    self.fallback_count += 1
                    logger.exception("CUDA Graph capture failed for %s; using eager", key)
                    return function(*inputs)
                self.entries[signature] = entry
                self.capture_count += 1
                self.capture_ms += entry.capture_ms
                try:
                    max_entries = max(1, int(os.environ.get(MAX_CACHE_ENV, "8")))
                except ValueError:
                    max_entries = 8
                while len(self.entries) > max_entries:
                    _retire(self.entries.popitem(last=False)[1])
                    self.eviction_count += 1
            else:
                self.entries.move_to_end(signature)
            output = entry.replay(inputs)
            self.replay_count += 1
            return output

    def close(self):
        with self.lock:
            self.closed = True
            self.release()
            self.failures.clear()


def run_cuda_graph(owner, namespace, function, *inputs):
    if not inputs or not cuda_graph_enabled(inputs[0].device):
        return function(*inputs)
    if any(value.device != inputs[0].device for value in inputs[1:]):
        return function(*inputs)
    with _owner_lock:
        cache = getattr(owner, "_rvc_cuda_graph_cache", None)
        if cache is None:
            cache = _GraphCache()
            setattr(owner, "_rvc_cuda_graph_cache", cache)
    return cache.run((str(namespace),), function, inputs)


def clear_cuda_graph_cache(owner):
    with _owner_lock:
        cache = getattr(owner, "_rvc_cuda_graph_cache", None)
        if cache is None:
            return
        delattr(owner, "_rvc_cuda_graph_cache")
    cache.close()


def get_cuda_graph_stats(owner):
    cache = getattr(owner, "_rvc_cuda_graph_cache", None)
    if cache is None:
        return {
            "entries": 0,
            "failures": 0,
            "captures": 0,
            "replays": 0,
            "fallbacks": 0,
            "evictions": 0,
            "capture_ms": 0.0,
        }
    with cache.lock:
        return {
            "entries": len(cache.entries),
            "failures": len(cache.failures),
            "captures": cache.capture_count,
            "replays": cache.replay_count,
            "fallbacks": cache.fallback_count,
            "evictions": cache.eviction_count,
            "capture_ms": cache.capture_ms,
        }
