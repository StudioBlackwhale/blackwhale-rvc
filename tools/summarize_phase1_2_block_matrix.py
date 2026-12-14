from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
from typing import Any, Iterable


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INPUTS = (
    "docs/measurements/personal_pitch_phase1_2/block_matrix/mme_010_off_300s.json",
    "docs/measurements/personal_pitch_phase1_2/block_matrix/mme_010_on_300s.json",
    "docs/measurements/personal_pitch_phase1_2/block_matrix/mme_050_off_300s.json",
    "docs/measurements/personal_pitch_phase1_2/block_matrix/mme_050_on_300s.json",
    "docs/measurements/personal_pitch_phase1_2/block_matrix/wasapi_010_off_300s.json",
    "docs/measurements/personal_pitch_phase1_2/block_matrix/wasapi_010_on_300s.json",
    "docs/measurements/personal_pitch_phase1_2/block_matrix/wasapi_050_off_300s.json",
    "docs/measurements/personal_pitch_phase1_2/block_matrix/wasapi_050_on_300s.json",
    "docs/measurements/personal_pitch_phase1_1/mme_dpdfnet_disabled_30min.json",
    "docs/measurements/personal_pitch_phase1_1/mme_dpdfnet_enabled_30min.json",
    "docs/measurements/personal_pitch_phase1_1/wasapi_44100_dpdfnet_disabled_30min.json",
    "docs/measurements/personal_pitch_phase1_1/wasapi_44100_dpdfnet_enabled_audio_duration_30min.json",
)
FIFO_FIELDS = (
    "input_fifo_samples",
    "output_fifo_samples",
    "dry_delay_fifo_samples",
    "source_pending_samples",
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _nested(mapping: dict[str, Any], *keys: str, default: Any = 0) -> Any:
    value: Any = mapping
    for key in keys:
        if not isinstance(value, dict):
            return default
        value = value.get(key, default)
    return value


def _settled_samples(data: dict[str, Any]) -> list[dict[str, Any]]:
    settled = []
    for sample in data.get("samples", []):
        if float(sample.get("elapsed_seconds", 0.0)) < 10.0:
            continue
        accounting = sample.get("sample_accounting") or {}
        in_flight = accounting.get("in_flight_samples")
        if in_flight is None:
            in_flight = max(
                0,
                int(accounting.get("microphone_input_total_samples", 0))
                - int(accounting.get("final_output_total_samples", 0)),
            )
        if int(in_flight) != 0:
            continue
        settled.append(sample)
    return settled


def _series_summary(values: Iterable[int]) -> dict[str, Any]:
    items = [int(value) for value in values]
    if not items:
        return {
            "first": 0,
            "last": 0,
            "min": 0,
            "max": 0,
            "average": 0.0,
            "stable": True,
        }
    return {
        "first": items[0],
        "last": items[-1],
        "min": min(items),
        "max": max(items),
        "average": sum(items) / float(len(items)),
        "stable": items[0] == items[-1] and min(items) == max(items),
    }


def summarize_run(path: Path, project_root: Path = PROJECT_ROOT) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    pipeline = data.get("final_pipeline") or {}
    callback = pipeline.get("callback") or {}
    accounting = pipeline.get("sample_accounting") or {}
    enhancer = pipeline.get("enhancer") or {}
    process = data.get("process") or {}
    sample_rate = int(data.get("sample_rate", 0))
    block_samples = int(data.get("rvc_block_samples", 0))
    block_seconds = (
        float(data.get("actual_block_time_seconds", 0.0))
        or (block_samples / float(sample_rate) if sample_rate else 0.0)
    )
    deadline_ms = float(callback.get("budget_ms", data.get("callback_budget_ms", 0.0)))
    p99_ms = float(callback.get("p99_ms", 0.0))
    max_ms = float(callback.get("max_ms", 0.0))
    dpdfnet_enabled = bool(data.get("dpdfnet_enabled", pipeline.get("enabled", False)))
    microphone_samples = int(accounting.get("microphone_input_total_samples", 0))
    rvc_samples = int(accounting.get("rvc_input_total_samples", 0))
    final_samples = int(accounting.get("final_output_total_samples", 0))
    dpdfnet_input_samples = int(accounting.get("dpdfnet_input_total_samples", 0))
    dpdfnet_output_samples = int(accounting.get("dpdfnet_output_total_samples", 0))
    sample_accounting_exact = microphone_samples == rvc_samples == final_samples
    if dpdfnet_enabled:
        sample_accounting_exact = sample_accounting_exact and (
            microphone_samples == dpdfnet_input_samples == dpdfnet_output_samples
        )

    latency_samples = int(accounting.get("dpdfnet_latency_samples", 0))
    latency_ms = 1000.0 * latency_samples / sample_rate if sample_rate else 0.0
    forbidden_latency_values = {
        block_samples,
        2 * block_samples,
        38400,
        76800,
    }
    whole_block_latency_detected = bool(
        dpdfnet_enabled and latency_samples in forbidden_latency_values
    )

    settled = _settled_samples(data)
    fifo = {}
    for field in FIFO_FIELDS:
        values = [
            int((sample.get("enhancer") or {}).get(field, 0))
            for sample in settled
            if sample.get("enhancer") is not None
        ]
        if not values and enhancer:
            values = [int(enhancer.get(field, 0))]
        fifo[field] = _series_summary(values)

    rss_values = [
        int(_nested(sample, "process", "rss_bytes")) for sample in settled
    ]
    thread_values = [
        int(_nested(sample, "process", "native_threads")) for sample in settled
    ]
    torch_values = [
        int(_nested(sample, "process", "torch_cuda", "allocated_bytes"))
        for sample in settled
    ]
    torch_reserved_values = [
        int(_nested(sample, "process", "torch_cuda", "reserved_bytes"))
        for sample in settled
    ]
    nvml_values = [
        int(_nested(sample, "process", "gpu", "device_memory_used_bytes"))
        for sample in settled
    ]
    gpu_utilization_values = [
        int(_nested(sample, "process", "gpu", "gpu_utilization_percent"))
        for sample in settled
    ]
    resource_trend = {
        "rss_bytes": _series_summary(rss_values),
        "native_threads": _series_summary(thread_values),
        "torch_allocated_bytes": _series_summary(torch_values),
        "torch_reserved_bytes": _series_summary(torch_reserved_values),
        "gpu_utilization_percent": _series_summary(gpu_utilization_values),
        "nvml_system_device_memory_used_bytes": _series_summary(nvml_values),
        "cpu_machine_average_percent": float(
            process.get("steady_cpu_percent_machine_average", 0.0)
        ),
    }

    deadline_misses = int(callback.get("deadline_misses", 0))
    underruns = int(data.get("underrun_count", 0))
    overflows = int(data.get("overflow_count", 0))
    restart = data.get("restart_check") or {}
    restart_passed = not restart.get("requested") or (
        bool(restart.get("started")) and not restart.get("runtime_error")
    )
    strict_pass = bool(
        data.get("completed")
        and sample_accounting_exact
        and deadline_misses == 0
        and underruns == 0
        and overflows == 0
        and restart_passed
        and not whole_block_latency_detected
    )

    try:
        source = path.resolve().relative_to(project_root.resolve()).as_posix()
    except ValueError:
        source = str(path.resolve())
    return {
        "source": source,
        "source_sha256": _sha256(path),
        "host_api": str(data.get("host_api", "")),
        "dpdfnet_enabled": dpdfnet_enabled,
        "sample_rate": sample_rate,
        "block_time_seconds": block_seconds,
        "input_samples_per_callback": block_samples,
        "callback_deadline_ms": deadline_ms,
        "audio_seconds": float(data.get("completed_audio_seconds", 0.0)),
        "callbacks": int(callback.get("callbacks", 0)),
        "callback_ms": {
            "average": float(callback.get("average_ms", 0.0)),
            "p95": float(callback.get("p95_ms", 0.0)),
            "p99": p99_ms,
            "max": max_ms,
        },
        "deadline_ratio": {
            "p99": p99_ms / deadline_ms if deadline_ms else 0.0,
            "max": max_ms / deadline_ms if deadline_ms else 0.0,
        },
        "deadline_misses": deadline_misses,
        "underruns": underruns,
        "overflows": overflows,
        "sample_accounting": {
            "microphone_input_total_samples": microphone_samples,
            "dpdfnet_input_total_samples": dpdfnet_input_samples,
            "dpdfnet_output_total_samples": dpdfnet_output_samples,
            "rvc_input_total_samples": rvc_samples,
            "final_output_total_samples": final_samples,
            "exact": sample_accounting_exact,
        },
        "dpdfnet_latency_samples": latency_samples,
        "dpdfnet_latency_ms": latency_ms,
        "latency_to_block_ratio": (
            latency_samples / float(block_samples) if block_samples else 0.0
        ),
        "whole_block_latency_detected": whole_block_latency_detected,
        "settled_fifo": fifo,
        "resource_trend": resource_trend,
        "restart_passed": restart_passed,
        "strict_pass": strict_pass,
    }


def _csv_row(run: dict[str, Any]) -> dict[str, Any]:
    callback = run["callback_ms"]
    ratio = run["deadline_ratio"]
    samples = run["sample_accounting"]
    resources = run["resource_trend"]
    return {
        "source": run["source"],
        "host_api": run["host_api"],
        "dpdfnet_enabled": run["dpdfnet_enabled"],
        "sample_rate": run["sample_rate"],
        "block_time_seconds": run["block_time_seconds"],
        "input_samples_per_callback": run["input_samples_per_callback"],
        "audio_seconds": run["audio_seconds"],
        "callbacks": run["callbacks"],
        "callback_deadline_ms": run["callback_deadline_ms"],
        "callback_average_ms": callback["average"],
        "callback_p95_ms": callback["p95"],
        "callback_p99_ms": callback["p99"],
        "callback_max_ms": callback["max"],
        "p99_deadline_percent": 100.0 * ratio["p99"],
        "max_deadline_percent": 100.0 * ratio["max"],
        "deadline_misses": run["deadline_misses"],
        "underruns": run["underruns"],
        "overflows": run["overflows"],
        "sample_accounting_exact": samples["exact"],
        "dpdfnet_latency_samples": run["dpdfnet_latency_samples"],
        "dpdfnet_latency_ms": run["dpdfnet_latency_ms"],
        "latency_to_block_ratio": run["latency_to_block_ratio"],
        "whole_block_latency_detected": run["whole_block_latency_detected"],
        "rss_first_last_delta_bytes": (
            resources["rss_bytes"]["last"] - resources["rss_bytes"]["first"]
        ),
        "native_threads_first": resources["native_threads"]["first"],
        "native_threads_last": resources["native_threads"]["last"],
        "gpu_utilization_average_percent": resources["gpu_utilization_percent"][
            "average"
        ],
        "torch_allocated_first_last_delta_bytes": (
            resources["torch_allocated_bytes"]["last"]
            - resources["torch_allocated_bytes"]["first"]
        ),
        "torch_reserved_first_last_delta_bytes": (
            resources["torch_reserved_bytes"]["last"]
            - resources["torch_reserved_bytes"]["first"]
        ),
        "nvml_system_memory_first_last_delta_bytes": (
            resources["nvml_system_device_memory_used_bytes"]["last"]
            - resources["nvml_system_device_memory_used_bytes"]["first"]
        ),
        "restart_passed": run["restart_passed"],
        "strict_pass": run["strict_pass"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Summarize Phase 1.2 block-time device measurements."
    )
    parser.add_argument(
        "--output-json",
        type=Path,
        default=PROJECT_ROOT
        / "docs/measurements/personal_pitch_phase1_2/block_matrix_summary.json",
    )
    parser.add_argument(
        "--output-csv",
        type=Path,
        default=PROJECT_ROOT
        / "docs/measurements/personal_pitch_phase1_2/block_matrix_summary.csv",
    )
    parser.add_argument("inputs", nargs="*", type=Path)
    args = parser.parse_args()

    paths = args.inputs or [PROJECT_ROOT / relative for relative in DEFAULT_INPUTS]
    runs = [summarize_run(path) for path in paths]
    runs.sort(
        key=lambda run: (
            run["block_time_seconds"],
            run["host_api"],
            run["dpdfnet_enabled"],
        )
    )
    result = {
        "schema_version": 1,
        "decision": "NOT A RELEASE CANDIDATE",
        "gui_block_time": {"minimum_seconds": 0.10, "default_seconds": 0.50},
        "observed_typical_seconds": 0.50,
        "long_stability_seconds": 0.80,
        "runs": runs,
    }
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(result, indent=2), encoding="utf-8")

    rows = [_csv_row(run) for run in runs]
    args.output_csv.parent.mkdir(parents=True, exist_ok=True)
    with args.output_csv.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(f"Saved {len(runs)} rows to {args.output_json}")
    print(f"Saved {len(rows)} rows to {args.output_csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
