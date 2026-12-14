from __future__ import annotations

import argparse
import builtins
import csv
import gc
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MODEL_PATH = PROJECT_ROOT / "assets" / "dpdfnet" / "dpdfnet2_48khz_hr.onnx"
MODEL_SHA256 = "7f0575a5cec0ba4ffd8f8bd657e06d007e4ccdd955d76faab922b9d3291dc14b"
CACHE_ENV_VARS = (
    "CUDA_CACHE_PATH",
    "NUMBA_CACHE_DIR",
    "TORCHINDUCTOR_CACHE_DIR",
    "TRITON_CACHE_DIR",
    "MPLCONFIGDIR",
    "HF_HOME",
    "XDG_CACHE_HOME",
    "LOCALAPPDATA",
    "TEMP",
    "TMP",
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _rss_bytes() -> int | None:
    try:
        import psutil

        return int(psutil.Process().memory_info().rss)
    except Exception:
        return None


def _child(args: argparse.Namespace) -> int:
    project_root_text = str(PROJECT_ROOT)
    if project_root_text not in sys.path:
        sys.path.insert(0, project_root_text)
    perf_now = time.perf_counter()
    mapped_t0 = perf_now - (time.time() - args.parent_wall_t0)
    process = {
        "schema_version": 1,
        "run_id": args.run_id,
        "cache_mode": args.cache_mode,
        "t0_absolute": mapped_t0,
        "events_seconds_from_t0": {},
        "process_spans": {},
        "cycles": [],
        "environment": {
            "python": sys.version,
            "executable": sys.executable,
            "cache_vars": {name: os.environ.get(name) for name in CACHE_ENV_VARS},
        },
        "model": {
            "path": str(MODEL_PATH),
            "expected_sha256": MODEL_SHA256,
            "actual_sha256": None,
            "size_bytes": MODEL_PATH.stat().st_size if MODEL_PATH.is_file() else None,
        },
        "error": None,
    }

    def since_t0(value: float | None = None) -> float:
        return float((time.perf_counter() if value is None else value) - mapped_t0)

    current_cycle: dict | None = None
    package_patched = False
    original_import = builtins.__import__

    def timed_import(name, globals=None, locals=None, fromlist=(), level=0):
        nonlocal package_patched
        is_dpdfnet = name == "dpdfnet"
        was_loaded = "dpdfnet" in sys.modules
        started = time.perf_counter() if is_dpdfnet and not was_loaded else None
        result = original_import(name, globals, locals, fromlist, level)
        if is_dpdfnet and started is not None and current_cycle is not None:
            ended = time.perf_counter()
            current_cycle["spans"]["dpdfnet_package_import"] = {
                "start_seconds_from_t0": since_t0(started),
                "end_seconds_from_t0": since_t0(ended),
                "duration_seconds": ended - started,
            }
        if is_dpdfnet and not package_patched:
            module = sys.modules["dpdfnet"]
            original_stream_enhancer = module.StreamEnhancer

            def timed_stream_enhancer(*factory_args, **factory_kwargs):
                started_session = time.perf_counter()
                instance = original_stream_enhancer(*factory_args, **factory_kwargs)
                ended_session = time.perf_counter()
                if current_cycle is not None:
                    current_cycle["spans"]["stream_enhancer_session"] = {
                        "start_seconds_from_t0": since_t0(started_session),
                        "end_seconds_from_t0": since_t0(ended_session),
                        "duration_seconds": ended_session - started_session,
                    }
                    current_cycle["stream_enhancer_constructions"] += 1
                return instance

            module.StreamEnhancer = timed_stream_enhancer
            package_patched = True
        return result

    try:
        process["events_seconds_from_t0"]["D0_process_start"] = 0.0
        import_started = time.perf_counter()
        from tools.dpdfnet_stream import DpdfNetInputEnhancer, _ContextResampler

        import_ended = time.perf_counter()
        process["events_seconds_from_t0"]["D1_adapter_imported"] = since_t0(import_ended)
        process["process_spans"]["adapter_import"] = {
            "start_seconds_from_t0": since_t0(import_started),
            "end_seconds_from_t0": since_t0(import_ended),
            "duration_seconds": import_ended - import_started,
        }
        process["model"]["actual_sha256"] = _sha256(MODEL_PATH)

        original_validate = DpdfNetInputEnhancer._validate_model_file
        original_probe = DpdfNetInputEnhancer._measure_model_signal_delay_samples
        original_resampler_init = _ContextResampler.__init__

        def timed_validate(self):
            started = time.perf_counter()
            try:
                return original_validate(self)
            finally:
                ended = time.perf_counter()
                if current_cycle is not None:
                    current_cycle["spans"]["model_validation_sha256"] = {
                        "start_seconds_from_t0": since_t0(started),
                        "end_seconds_from_t0": since_t0(ended),
                        "duration_seconds": ended - started,
                    }

        def timed_probe(self):
            started = time.perf_counter()
            try:
                return original_probe(self)
            finally:
                ended = time.perf_counter()
                if current_cycle is not None:
                    current_cycle["spans"]["latency_probe"] = {
                        "start_seconds_from_t0": since_t0(started),
                        "end_seconds_from_t0": since_t0(ended),
                        "duration_seconds": ended - started,
                    }

        def timed_resampler_init(self, *resampler_args, **resampler_kwargs):
            started = time.perf_counter()
            try:
                return original_resampler_init(self, *resampler_args, **resampler_kwargs)
            finally:
                ended = time.perf_counter()
                if current_cycle is not None:
                    current_cycle["context_resampler_constructions"].append(ended - started)

        DpdfNetInputEnhancer._validate_model_file = timed_validate
        DpdfNetInputEnhancer._measure_model_signal_delay_samples = timed_probe
        _ContextResampler.__init__ = timed_resampler_init
        builtins.__import__ = timed_import

        for cycle_number in (1, 2):
            gc.collect()
            current_cycle = {
                "cycle": cycle_number,
                "events_seconds_from_t0": {},
                "spans": {},
                "stream_enhancer_constructions": 0,
                "context_resampler_constructions": [],
                "dpdfnet_package_preloaded": "dpdfnet" in sys.modules,
                "rss_before_bytes": _rss_bytes(),
                "rss_after_initialize_bytes": None,
                "rss_after_close_bytes": None,
                "initialize_ok": False,
                "is_ready": False,
                "last_error": None,
                "latency_samples": None,
                "latency_ms": None,
                "providers": None,
            }
            process["cycles"].append(current_cycle)
            cycle_started = time.perf_counter()
            current_cycle["events_seconds_from_t0"]["D2_initialize_start"] = since_t0(cycle_started)
            enhancer = DpdfNetInputEnhancer(
                max_callback_frames=35280,
                model_path=MODEL_PATH,
                model="dpdfnet2_48khz_hr",
                wet_mix=1.0,
                expected_sha256=MODEL_SHA256,
            )
            ok = enhancer.initialize(44100)
            initialized = time.perf_counter()
            current_cycle["events_seconds_from_t0"]["D3_initialize_complete"] = since_t0(initialized)
            current_cycle["spans"]["initialize_total"] = {
                "start_seconds_from_t0": since_t0(cycle_started),
                "end_seconds_from_t0": since_t0(initialized),
                "duration_seconds": initialized - cycle_started,
            }
            current_cycle["initialize_ok"] = bool(ok)
            current_cycle["is_ready"] = bool(enhancer.is_ready)
            current_cycle["last_error"] = enhancer.last_error
            current_cycle["latency_samples"] = int(enhancer.latency_samples)
            current_cycle["latency_ms"] = enhancer.latency_samples / 44.1
            runtime = getattr(getattr(enhancer, "_enhancer", None), "_runtime", None)
            session = getattr(runtime, "session", None)
            if session is not None:
                current_cycle["providers"] = list(session.get_providers())
            current_cycle["rss_after_initialize_bytes"] = _rss_bytes()
            enhancer.close()
            del enhancer
            gc.collect()
            closed = time.perf_counter()
            current_cycle["events_seconds_from_t0"]["D4_close_complete"] = since_t0(closed)
            current_cycle["rss_after_close_bytes"] = _rss_bytes()
            if not ok:
                raise RuntimeError(f"DPDFNet initialization failed: {current_cycle['last_error']}")

        process["events_seconds_from_t0"]["D5_process_measurement_complete"] = since_t0()
    except Exception as exc:
        process["error"] = f"{type(exc).__name__}: {exc}"
        process["traceback"] = traceback.format_exc()
    finally:
        builtins.__import__ = original_import
        Path(args.child_output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.child_output).write_text(
            json.dumps(process, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    return 1 if process["error"] else 0


def _cache_environment(base: dict[str, str], cache_root: Path | None) -> dict[str, str]:
    env = dict(base)
    if cache_root is None:
        return env
    cache_root.mkdir(parents=True, exist_ok=False)
    for name in CACHE_ENV_VARS:
        target = cache_root / name.lower()
        target.mkdir(parents=True, exist_ok=True)
        env[name] = str(target)
    return env


def _parent(args: argparse.Namespace) -> int:
    output_dir = Path(args.output_dir).resolve()
    raw_dir = output_dir / "dpdfnet_raw"
    log_dir = output_dir / "dpdfnet_logs"
    cache_work = output_dir / "dpdfnet_cache_work"
    raw_dir.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)
    cache_work.mkdir(parents=True, exist_ok=True)
    records = []
    failures = []

    for cache_mode in ("isolated_empty_cache", "existing_cache_new_process"):
        for repetition in range(1, args.repetitions + 1):
            run_id = f"dpdfnet_{cache_mode}_r{repetition}"
            child_output = raw_dir / f"{run_id}.json"
            log_path = log_dir / f"{run_id}.log"
            cache_root = cache_work / run_id if cache_mode == "isolated_empty_cache" else None
            env = _cache_environment(os.environ, cache_root)
            parent_wall_t0 = time.time()
            command = [
                sys.executable,
                str(Path(__file__).resolve()),
                "--child",
                "--child-output",
                str(child_output),
                "--run-id",
                run_id,
                "--cache-mode",
                cache_mode,
                "--parent-wall-t0",
                repr(parent_wall_t0),
            ]
            started = time.perf_counter()
            with log_path.open("w", encoding="utf-8") as log_handle:
                completed = subprocess.run(
                    command,
                    cwd=str(PROJECT_ROOT),
                    env=env,
                    stdout=log_handle,
                    stderr=subprocess.STDOUT,
                    timeout=args.timeout,
                    check=False,
                )
            elapsed = time.perf_counter() - started
            if child_output.is_file():
                record = json.loads(child_output.read_text(encoding="utf-8"))
                record["orchestrator_elapsed_seconds"] = elapsed
                record["child_exit_code"] = completed.returncode
                records.append(record)
            else:
                failures.append({"run_id": run_id, "reason": "missing child output"})
            if completed.returncode != 0:
                failures.append({"run_id": run_id, "reason": f"exit {completed.returncode}"})
            if cache_root is not None:
                shutil.rmtree(cache_root, ignore_errors=True)

    payload = {
        "schema_version": 1,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "settings": {
            "model": "dpdfnet2_48khz_hr",
            "model_path": str(MODEL_PATH),
            "model_sha256": MODEL_SHA256,
            "sample_rate": 44100,
            "max_callback_frames": 35280,
            "execution_provider_required": ["CPUExecutionProvider"],
            "repetitions": args.repetitions,
            "initializations_per_process": 2,
        },
        "records": records,
        "failures": failures,
    }
    json_path = output_dir / "dpdfnet_measurement.json"
    csv_path = output_dir / "dpdfnet_measurement.csv"
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    rows = []
    span_names = (
        "adapter_import",
        "model_validation_sha256",
        "dpdfnet_package_import",
        "stream_enhancer_session",
        "latency_probe",
        "initialize_total",
    )
    for record in records:
        for cycle in record.get("cycles", []):
            row = {
                "run_id": record["run_id"],
                "cache_mode": record["cache_mode"],
                "cycle": cycle["cycle"],
                "initialize_ok": cycle["initialize_ok"],
                "is_ready": cycle["is_ready"],
                "package_preloaded": cycle["dpdfnet_package_preloaded"],
                "stream_enhancer_constructions": cycle["stream_enhancer_constructions"],
                "context_resampler_constructions": len(cycle["context_resampler_constructions"]),
                "context_resampler_total_seconds": sum(cycle["context_resampler_constructions"]),
                "latency_samples": cycle["latency_samples"],
                "latency_ms": cycle["latency_ms"],
                "providers": json.dumps(cycle["providers"]),
                "rss_before_bytes": cycle["rss_before_bytes"],
                "rss_after_initialize_bytes": cycle["rss_after_initialize_bytes"],
                "rss_after_close_bytes": cycle["rss_after_close_bytes"],
                "orchestrator_elapsed_seconds": record["orchestrator_elapsed_seconds"],
                "error": cycle["last_error"] or record.get("error"),
            }
            for span_name in span_names:
                if span_name == "adapter_import":
                    value = record.get("process_spans", {}).get(span_name, {}).get("duration_seconds")
                else:
                    value = cycle.get("spans", {}).get(span_name, {}).get("duration_seconds")
                row[f"{span_name}_seconds"] = value
            rows.append(row)
    fieldnames = list(rows[0]) if rows else []
    with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    print(json.dumps({"records": len(records), "failures": failures, "json": str(json_path), "csv": str(csv_path)}, indent=2))
    return 1 if failures else 0


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Measure DPDFNet process/cache initialization phases.")
    parser.add_argument("--output-dir")
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--child", action="store_true")
    parser.add_argument("--child-output")
    parser.add_argument("--run-id")
    parser.add_argument("--cache-mode")
    parser.add_argument("--parent-wall-t0", type=float)
    args = parser.parse_args()
    if args.child:
        for required in ("child_output", "run_id", "cache_mode", "parent_wall_t0"):
            if getattr(args, required) is None:
                parser.error(f"--{required.replace('_', '-')} is required in child mode")
    elif not args.output_dir:
        parser.error("--output-dir is required")
    return args


if __name__ == "__main__":
    parsed = _parse_args()
    raise SystemExit(_child(parsed) if parsed.child else _parent(parsed))
