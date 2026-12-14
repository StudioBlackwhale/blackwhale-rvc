from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from rvc_ui_layout_prototype.app_environment import PROFILE

_original_argv = sys.argv[:]
try:
    # Legacy RVC modules parse argv while the backend is imported.
    sys.argv = [sys.argv[0]]
    from rvc_ui_layout_prototype.realtime_backend import (  # noqa: E402
        HeadlessRealtimeEngine,
        RealtimeSettings,
        _normalize_hostapi,
    )
finally:
    sys.argv = _original_argv


class _ProcessMemoryCounters(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


class _ThreadEntry32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ThreadID", wintypes.DWORD),
        ("th32OwnerProcessID", wintypes.DWORD),
        ("tpBasePri", wintypes.LONG),
        ("tpDeltaPri", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
    ]


class _NvmlMemoryInfo(ctypes.Structure):
    _fields_ = [
        ("total", ctypes.c_ulonglong),
        ("free", ctypes.c_ulonglong),
        ("used", ctypes.c_ulonglong),
    ]


class _NvmlUtilization(ctypes.Structure):
    _fields_ = [
        ("gpu", ctypes.c_uint),
        ("memory", ctypes.c_uint),
    ]


class _NvmlSampler:
    """Small read-only NVML sampler that does not synchronize CUDA work."""

    def __init__(self, device_index: int = 0):
        self._dll = None
        self._handle = ctypes.c_void_p()
        self._active = False
        self._error = None
        if os.name != "nt":
            self._error = "NVML sampling is implemented for Windows only"
            return
        try:
            self._dll = ctypes.WinDLL("nvml.dll")
            init = getattr(self._dll, "nvmlInit_v2", self._dll.nvmlInit)
            init.argtypes = []
            init.restype = ctypes.c_int
            if init() != 0:
                raise RuntimeError("nvmlInit failed")
            get_handle = getattr(
                self._dll,
                "nvmlDeviceGetHandleByIndex_v2",
                self._dll.nvmlDeviceGetHandleByIndex,
            )
            get_handle.argtypes = [ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)]
            get_handle.restype = ctypes.c_int
            code = get_handle(int(device_index), ctypes.byref(self._handle))
            if code != 0:
                raise RuntimeError(f"nvmlDeviceGetHandleByIndex failed: {code}")
            self._dll.nvmlDeviceGetUtilizationRates.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(_NvmlUtilization),
            ]
            self._dll.nvmlDeviceGetUtilizationRates.restype = ctypes.c_int
            self._dll.nvmlDeviceGetMemoryInfo.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(_NvmlMemoryInfo),
            ]
            self._dll.nvmlDeviceGetMemoryInfo.restype = ctypes.c_int
            self._active = True
        except Exception as exc:
            self._error = f"{type(exc).__name__}: {exc}"
            self.close()

    def snapshot(self) -> dict:
        result = {
            "available": self._active,
            "error": self._error,
            "gpu_utilization_percent": 0,
            "memory_controller_utilization_percent": 0,
            "device_memory_used_bytes": 0,
            "device_memory_free_bytes": 0,
            "device_memory_total_bytes": 0,
        }
        if not self._active:
            return result
        utilization = _NvmlUtilization()
        memory = _NvmlMemoryInfo()
        utilization_code = self._dll.nvmlDeviceGetUtilizationRates(
            self._handle, ctypes.byref(utilization)
        )
        memory_code = self._dll.nvmlDeviceGetMemoryInfo(
            self._handle, ctypes.byref(memory)
        )
        if utilization_code == 0:
            result["gpu_utilization_percent"] = int(utilization.gpu)
            result["memory_controller_utilization_percent"] = int(
                utilization.memory
            )
        if memory_code == 0:
            result["device_memory_used_bytes"] = int(memory.used)
            result["device_memory_free_bytes"] = int(memory.free)
            result["device_memory_total_bytes"] = int(memory.total)
        if utilization_code != 0 or memory_code != 0:
            result["error"] = (
                f"NVML sample failed: utilization={utilization_code}, "
                f"memory={memory_code}"
            )
        return result

    def close(self) -> None:
        if self._dll is not None and self._active:
            shutdown = getattr(self._dll, "nvmlShutdown", None)
            if shutdown is not None:
                shutdown.argtypes = []
                shutdown.restype = ctypes.c_int
                shutdown()
        self._active = False


def _native_thread_count() -> int:
    if os.name != "nt":
        return threading.active_count()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_snapshot = kernel32.CreateToolhelp32Snapshot
    create_snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    create_snapshot.restype = wintypes.HANDLE
    thread_first = kernel32.Thread32First
    thread_first.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ThreadEntry32)]
    thread_first.restype = wintypes.BOOL
    thread_next = kernel32.Thread32Next
    thread_next.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ThreadEntry32)]
    thread_next.restype = wintypes.BOOL
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [wintypes.HANDLE]
    close_handle.restype = wintypes.BOOL

    snapshot = create_snapshot(0x00000004, 0)
    if snapshot == ctypes.c_void_p(-1).value:
        return threading.active_count()
    entry = _ThreadEntry32()
    entry.dwSize = ctypes.sizeof(entry)
    count = 0
    try:
        ok = thread_first(snapshot, ctypes.byref(entry))
        while ok:
            if entry.th32OwnerProcessID == os.getpid():
                count += 1
            ok = thread_next(snapshot, ctypes.byref(entry))
    finally:
        close_handle(snapshot)
    return count


def _torch_gpu_snapshot() -> dict:
    torch_module = sys.modules.get("torch")
    if torch_module is None or not torch_module.cuda.is_available():
        return {
            "available": False,
            "allocated_bytes": 0,
            "reserved_bytes": 0,
            "max_allocated_bytes": 0,
            "max_reserved_bytes": 0,
        }
    return {
        "available": True,
        "allocated_bytes": int(torch_module.cuda.memory_allocated()),
        "reserved_bytes": int(torch_module.cuda.memory_reserved()),
        "max_allocated_bytes": int(torch_module.cuda.max_memory_allocated()),
        "max_reserved_bytes": int(torch_module.cuda.max_memory_reserved()),
    }


def _process_snapshot(gpu_sampler: _NvmlSampler | None = None) -> dict:
    rss = 0
    if os.name == "nt":
        counters = _ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        get_current_process = kernel32.GetCurrentProcess
        get_current_process.argtypes = []
        get_current_process.restype = wintypes.HANDLE
        get_process_memory_info = psapi.GetProcessMemoryInfo
        get_process_memory_info.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(_ProcessMemoryCounters),
            wintypes.DWORD,
        ]
        get_process_memory_info.restype = wintypes.BOOL
        if get_process_memory_info(
            get_current_process(), ctypes.byref(counters), counters.cb
        ):
            rss = int(counters.WorkingSetSize)
    return {
        "rss_bytes": rss,
        "native_threads": _native_thread_count(),
        "python_threads": threading.active_count(),
        "process_cpu_seconds": time.process_time(),
        "torch_cuda": _torch_gpu_snapshot(),
        "gpu": gpu_sampler.snapshot() if gpu_sampler is not None else {},
    }


def _merge_counts(target: dict, source: dict) -> None:
    for key, value in source.items():
        target[key] = target.get(key, 0) + int(value)


def _quiesce_stream_and_snapshot(engine: HeadlessRealtimeEngine) -> dict:
    """Stop new callbacks, wait for the active callback, then take a stable snapshot."""

    engine._running = False
    with engine.processing_lock:
        engine._close_stream_now()
        return engine.performance_snapshot()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run one real audio stream and capture full-callback DPDFNet/RVC telemetry."
    )
    parser.add_argument("--duration-seconds", type=float, default=1800.0)
    parser.add_argument("--report-interval-seconds", type=float, default=5.0)
    parser.add_argument("--host-api", default="MME")
    parser.add_argument("--disabled", action="store_true")
    parser.add_argument("--restart-check-seconds", type=float, default=0.0)
    parser.add_argument(
        "--block-time",
        type=float,
        default=None,
        help="Override the saved block time in seconds for this measurement only.",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=PROFILE.data_directory(PROJECT_ROOT) / "ui_state.json",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT
        / "docs"
        / "measurements"
        / "dpdfnet_pre_rvc_latency"
        / "real_device_long_test_latest.json",
    )
    args = parser.parse_args()

    state = json.loads(args.state_file.read_text(encoding="utf-8"))
    configured_host = _normalize_hostapi(state.get("audio_host", ""))
    requested_host = _normalize_hostapi(args.host_api)
    if configured_host != requested_host:
        raise RuntimeError(
            f"Saved devices use {state.get('audio_host')!r}, not {args.host_api!r}. "
            "Select and save the requested host/devices in the UI first."
        )
    if args.block_time is not None:
        if not math.isfinite(args.block_time) or args.block_time <= 0:
            parser.error("--block-time must be a finite positive number")
    state["dpdfnet_enabled"] = not args.disabled
    settings = RealtimeSettings.from_state(state)
    if args.block_time is not None:
        settings.block_time = float(args.block_time)
    engine = HeadlessRealtimeEngine()
    engine.begin_operation()
    gpu_sampler = _NvmlSampler(device_index=0)
    before_start = _process_snapshot(gpu_sampler)
    stream_started = None
    final_pipeline = None
    restart = {
        "requested": args.restart_check_seconds > 0,
        "started": False,
        "duration_seconds": 0.0,
        "pipeline": None,
        "runtime_error": None,
    }
    samples = []
    stream_status_counts = {}
    runtime_error = None
    started = False

    try:
        runtime_argv = sys.argv[:]
        try:
            sys.argv = [sys.argv[0]]
            started = bool(engine.start(settings))
        finally:
            sys.argv = runtime_argv
        if not started:
            raise RuntimeError("audio stream did not start")
        stream_started = _process_snapshot(gpu_sampler)
        started_at = time.monotonic()
        previous_process_at = started_at
        previous_cpu_seconds = stream_started["process_cpu_seconds"]
        target_output_samples = int(
            math.ceil(max(0.0, args.duration_seconds) * engine.samplerate)
        )
        callback_seconds = engine.block_frame / float(engine.samplerate)
        safety_deadline = started_at + max(0.0, args.duration_seconds) + max(
            60.0, 10.0 * callback_seconds
        )
        next_report = started_at
        while True:
            pipeline = engine.performance_snapshot()
            completed_output_samples = pipeline["sample_accounting"][
                "final_output_total_samples"
            ]
            if completed_output_samples >= target_output_samples:
                break
            now = time.monotonic()
            if now >= safety_deadline:
                raise RuntimeError(
                    "audio stream did not deliver the requested duration: "
                    f"{completed_output_samples}/{target_output_samples} samples"
                )
            time.sleep(min(0.25, max(0.0, safety_deadline - now)))
            pending_error = engine.take_runtime_error()
            if pending_error:
                raise RuntimeError(pending_error)
            now = time.monotonic()
            if now < next_report:
                continue
            pipeline = engine.performance_snapshot()
            _merge_counts(stream_status_counts, engine.take_stream_status_counts())
            process = _process_snapshot(gpu_sampler)
            sample_interval = max(1e-9, now - previous_process_at)
            cpu_delta = max(
                0.0, process["process_cpu_seconds"] - previous_cpu_seconds
            )
            process["cpu_percent_single_core_equivalent"] = (
                100.0 * cpu_delta / sample_interval
            )
            process["cpu_percent_machine"] = (
                process["cpu_percent_single_core_equivalent"]
                / max(1, os.cpu_count() or 1)
            )
            previous_process_at = now
            previous_cpu_seconds = process["process_cpu_seconds"]
            sample = {
                "elapsed_seconds": now - started_at,
                "process": process,
                "callback": pipeline["callback"],
                "sample_accounting": pipeline["sample_accounting"],
                "enhancer": pipeline["enhancer"],
            }
            sample["sample_accounting"]["in_flight_samples"] = max(
                0,
                sample["sample_accounting"]["microphone_input_total_samples"]
                - sample["sample_accounting"]["final_output_total_samples"],
            )
            samples.append(sample)
            callback = sample["callback"]
            accounting = sample["sample_accounting"]
            print(
                "long-test "
                f"elapsed={sample['elapsed_seconds']:.1f}s "
                f"callbacks={callback['callbacks']} "
                f"avg={callback['average_ms']:.2f}ms "
                f"p95={callback['p95_ms']:.2f}ms "
                f"p99={callback['p99_ms']:.2f}ms "
                f"max={callback['max_ms']:.2f}ms "
                f"deadline_misses={callback['deadline_misses']} "
                f"samples={accounting['final_output_total_samples']} "
                f"rss={process['rss_bytes']} threads={process['native_threads']}",
                flush=True,
            )
            next_report += max(0.5, args.report_interval_seconds)
        final_pipeline = _quiesce_stream_and_snapshot(engine)
        _merge_counts(stream_status_counts, engine.take_stream_status_counts())
        if args.restart_check_seconds > 0:
            engine.stop()
            engine.begin_operation()
            restart_started_at = time.monotonic()
            restart["started"] = bool(engine.start(settings))
            if not restart["started"]:
                raise RuntimeError("audio stream did not restart")
            restart_deadline = restart_started_at + args.restart_check_seconds
            while time.monotonic() < restart_deadline:
                time.sleep(
                    min(0.25, max(0.0, restart_deadline - time.monotonic()))
                )
                pending_error = engine.take_runtime_error()
                if pending_error:
                    raise RuntimeError(f"restart failed: {pending_error}")
            restart["duration_seconds"] = time.monotonic() - restart_started_at
            restart["pipeline"] = _quiesce_stream_and_snapshot(engine)
            engine.stop()
    except Exception as exc:
        runtime_error = f"{type(exc).__name__}: {exc}"
        if restart["requested"]:
            restart["runtime_error"] = runtime_error
    finally:
        before_stop = _process_snapshot(gpu_sampler)
        engine.stop()
        engine.release()
        after_release = _process_snapshot(gpu_sampler)
        gpu_sampler.close()

    rss_values = [item["process"]["rss_bytes"] for item in samples]
    native_thread_values = [item["process"]["native_threads"] for item in samples]
    cpu_single_values = [
        item["process"]["cpu_percent_single_core_equivalent"] for item in samples
    ]
    cpu_machine_values = [
        item["process"]["cpu_percent_machine"] for item in samples
    ]
    underflow_count = sum(
        count for key, count in stream_status_counts.items() if "underflow" in key.lower()
    )
    overflow_count = sum(
        count for key, count in stream_status_counts.items() if "overflow" in key.lower()
    )
    sample_rate = int(getattr(engine, "samplerate", 0))
    block_samples = int(getattr(engine, "block_frame", 0))
    actual_block_time_seconds = (
        block_samples / float(sample_rate) if sample_rate and block_samples else 0.0
    )
    callback_summary = final_pipeline["callback"] if final_pipeline else {}
    callback_deadline_ms = float(callback_summary.get("budget_ms", 0.0))
    callback_p99_deadline_ratio = (
        float(callback_summary.get("p99_ms", 0.0)) / callback_deadline_ms
        if callback_deadline_ms > 0
        else 0.0
    )
    callback_max_deadline_ratio = (
        float(callback_summary.get("max_ms", 0.0)) / callback_deadline_ms
        if callback_deadline_ms > 0
        else 0.0
    )
    result = {
        "completed": runtime_error is None and started,
        "runtime_error": runtime_error,
        "requested_duration_seconds": args.duration_seconds,
        "target_output_samples": int(
            math.ceil(max(0.0, args.duration_seconds) * getattr(engine, "samplerate", 0))
        ),
        "completed_output_samples": (
            final_pipeline["sample_accounting"]["final_output_total_samples"]
            if final_pipeline
            else 0
        ),
        "completed_audio_seconds": (
            final_pipeline["sample_accounting"]["final_output_total_samples"]
            / float(getattr(engine, "samplerate", 0))
            if final_pipeline and getattr(engine, "samplerate", 0)
            else 0.0
        ),
        "host_api": args.host_api,
        "dpdfnet_enabled": not args.disabled,
        "requested_block_time_seconds": args.block_time,
        "actual_block_time_seconds": actual_block_time_seconds,
        "sample_rate": sample_rate,
        "input_samples_per_callback": block_samples,
        "rvc_block_samples": block_samples,
        "callback_budget_ms": callback_deadline_ms,
        "callback_p99_deadline_ratio": callback_p99_deadline_ratio,
        "callback_max_deadline_ratio": callback_max_deadline_ratio,
        "ui_total_delay_ms": int(round(engine.delay_time * 1000.0)),
        "final_pipeline": final_pipeline,
        "stream_status_counts": stream_status_counts,
        "underrun_count": underflow_count,
        "overflow_count": overflow_count,
        "process": {
            "before_start": before_start,
            "stream_started": stream_started,
            "before_stop": before_stop,
            "after_release": after_release,
            "steady_rss_min": min(rss_values) if rss_values else 0,
            "steady_rss_max": max(rss_values) if rss_values else 0,
            "steady_rss_delta": (
                max(rss_values) - min(rss_values) if rss_values else 0
            ),
            "steady_native_threads_min": (
                min(native_thread_values) if native_thread_values else 0
            ),
            "steady_native_threads_max": (
                max(native_thread_values) if native_thread_values else 0
            ),
            "steady_cpu_percent_single_core_average": (
                sum(cpu_single_values) / len(cpu_single_values)
                if cpu_single_values
                else 0
            ),
            "steady_cpu_percent_single_core_max": (
                max(cpu_single_values) if cpu_single_values else 0
            ),
            "steady_cpu_percent_machine_average": (
                sum(cpu_machine_values) / len(cpu_machine_values)
                if cpu_machine_values
                else 0
            ),
            "steady_cpu_percent_machine_max": (
                max(cpu_machine_values) if cpu_machine_values else 0
            ),
        },
        "restart_check": restart,
        "samples": samples,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "samples"}, indent=2))
    print(f"Saved long-test report to {args.output.resolve()}")
    return 0 if result["completed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
