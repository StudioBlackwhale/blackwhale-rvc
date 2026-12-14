from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.signal import correlate, correlation_lags


PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tools.dpdfnet_stream import (  # noqa: E402
    DPDFNET_MODEL_SHA256,
    DpdfNetInputEnhancer,
)


def _measure_offset(reference: np.ndarray, candidate: np.ndarray) -> dict:
    correlation = correlate(candidate, reference, mode="full", method="fft")
    lags = correlation_lags(candidate.size, reference.size, mode="full")
    correlation_lag = int(lags[int(np.argmax(np.abs(correlation)))])
    input_peak = int(np.argmax(np.abs(reference)))
    output_peak = int(np.argmax(np.abs(candidate)))
    return {
        "input_peak_sample": input_peak,
        "output_peak_sample": output_peak,
        "peak_offset_samples": output_peak - input_peak,
        "correlation_offset_samples": correlation_lag,
    }


def _render(adapter: DpdfNetInputEnhancer, audio: np.ndarray, block: int) -> np.ndarray:
    return np.concatenate(
        [adapter.process_exact(audio[start : start + block]) for start in range(0, audio.size, block)]
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_ROOT / "docs" / "measurements" / "dpdfnet_pre_rvc_latency",
    )
    parser.add_argument("--sample-rate", type=int, default=48000)
    parser.add_argument("--sampling-length", type=float, default=0.80)
    parser.add_argument(
        "--sampling-lengths",
        type=float,
        nargs="+",
        default=[0.20, 0.40, 0.80, 1.00],
    )
    parser.add_argument("--baseline-total-ms", type=float, default=1730.0)
    parser.add_argument("--pre-fix-total-ms", type=float, default=3390.0)
    args = parser.parse_args()

    sample_rate = int(args.sample_rate)
    block_samples = int(round(sample_rate * args.sampling_length))
    model_path = PROJECT_ROOT / "assets" / "dpdfnet" / "dpdfnet2_48khz_hr.onnx"
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    duration_samples = sample_rate * 4
    impulse = np.zeros(duration_samples, dtype=np.float32)
    click = np.hanning(97).astype(np.float32)
    click_start = sample_rate
    impulse[click_start : click_start + click.size] = click
    disabled = impulse.copy()

    adapter = DpdfNetInputEnhancer(
        max_callback_frames=block_samples,
        model_path=model_path,
        expected_sha256=DPDFNET_MODEL_SHA256,
        wet_mix=1.0,
    )
    if not adapter.initialize(sample_rate):
        raise RuntimeError(adapter.last_error)
    enabled_after = _render(adapter, impulse, block_samples)
    impulse_stats = adapter.performance_snapshot()
    model_hop_samples = adapter.model_hop_samples
    adapter.close()

    old_block_queue_samples = 2 * block_samples
    enabled_before = np.concatenate(
        (np.zeros(old_block_queue_samples, dtype=np.float32), enabled_after)
    )[: impulse.size]

    wavfile.write(output_dir / "latest_input_impulse.wav", sample_rate, impulse)
    wavfile.write(output_dir / "latest_pre_rvc_disabled.wav", sample_rate, disabled)
    wavfile.write(
        output_dir / "latest_rejected_two_block_reference.wav",
        sample_rate,
        enabled_before,
    )
    wavfile.write(output_dir / "latest_pre_rvc_enabled.wav", sample_rate, enabled_after)

    stability = DpdfNetInputEnhancer(
        max_callback_frames=block_samples,
        model_path=model_path,
        expected_sha256=DPDFNET_MODEL_SHA256,
        wet_mix=1.0,
    )
    if not stability.initialize(sample_rate):
        raise RuntimeError(stability.last_error)
    depths = []
    silence = np.zeros(block_samples, dtype=np.float32)
    stability_blocks = int(round(60.0 / args.sampling_length))
    for _ in range(stability_blocks):
        output = stability.process_exact(silence)
        if output.size != silence.size:
            raise RuntimeError("DPDFNet exact-length contract failed")
        snapshot = stability.performance_snapshot()
        depths.append(
            {
                "input": snapshot["input_fifo_samples"],
                "output": snapshot["output_fifo_samples"],
                "dry": snapshot["dry_delay_fifo_samples"],
                "source": snapshot["source_pending_samples"],
            }
        )
    stability_stats = stability.performance_snapshot()
    stability.close()

    disabled_measurement = _measure_offset(impulse, disabled)
    before_measurement = _measure_offset(impulse, enabled_before)
    after_measurement = _measure_offset(impulse, enabled_after)
    latency_samples = int(after_measurement["correlation_offset_samples"])
    latency_ms = latency_samples * 1000.0 / sample_rate
    sampling_length_regression = []
    measured_latencies = []
    for sampling_length in args.sampling_lengths:
        current_block_samples = int(round(sample_rate * sampling_length))
        if current_block_samples == block_samples:
            current_measurement = after_measurement
            current_stats = impulse_stats
        else:
            current = DpdfNetInputEnhancer(
                max_callback_frames=current_block_samples,
                model_path=model_path,
                expected_sha256=DPDFNET_MODEL_SHA256,
                wet_mix=1.0,
            )
            if not current.initialize(sample_rate):
                raise RuntimeError(current.last_error)
            current_output = _render(current, impulse, current_block_samples)
            current_measurement = _measure_offset(impulse, current_output)
            current_stats = current.performance_snapshot()
            current.close()
        current_latency = int(current_measurement["correlation_offset_samples"])
        measured_latencies.append(current_latency)
        forbidden = {
            current_block_samples,
            2 * current_block_samples,
            38400,
            76800,
        }
        whole_block_detected = current_latency in forbidden
        sampling_length_regression.append(
            {
                "sampling_length_seconds": sampling_length,
                "rvc_block_samples": current_block_samples,
                "measured_latency_samples": current_latency,
                "measured_latency_ms": current_latency * 1000.0 / sample_rate,
                "latency_to_block_ratio": current_latency
                / float(current_block_samples),
                "model_hop_samples": model_hop_samples,
                "whole_block_delay_detected": whole_block_detected,
                "peak_offset_samples": current_measurement["peak_offset_samples"],
            }
        )

    hop_samples = model_hop_samples
    latency_spread = max(measured_latencies) - min(measured_latencies)
    if latency_spread > hop_samples:
        raise RuntimeError(
            "DPDFNet latency changed with RVC sampling length: "
            f"values={measured_latencies}, hop={hop_samples}"
        )
    if any(item["whole_block_delay_detected"] for item in sampling_length_regression):
        raise RuntimeError(
            "A complete RVC block was detected in DPDFNet pre-RVC latency: "
            f"{sampling_length_regression}"
        )
    result = {
        "settings": {
            "sample_rate": sample_rate,
            "sampling_length_seconds": args.sampling_length,
            "rvc_block_samples": block_samples,
        },
        "measured_pre_rvc_offsets": {
            "disabled": disabled_measurement,
            "enabled_before_fix": before_measurement,
            "enabled_after_fix": after_measurement,
        },
        "dpdfnet_delay_breakdown": {
            "algorithm_signal_delay_samples": impulse_stats[
                "model_signal_delay_device_samples"
            ],
            "stream_delivery_buffer_samples": impulse_stats[
                "delivery_latency_samples"
            ],
            "measured_total_samples": latency_samples,
            "measured_total_ms": latency_ms,
            "whole_rvc_block_queue_samples_after_fix": 0,
        },
        "total_latency_ms": {
            "rvc_existing_measured_baseline": args.baseline_total_ms,
            "enabled_before_fix_measured": args.pre_fix_total_ms,
            "enabled_after_fix_estimate": args.baseline_total_ms + latency_ms,
        },
        "sampling_length_regression": sampling_length_regression,
        "sampling_length_latency_spread_samples": latency_spread,
        "sixty_second_stability": {
            "blocks": stability_blocks,
            "input_total_samples": stability_stats["input_total_samples"],
            "output_total_samples": stability_stats["output_total_samples"],
            "input_fifo_min_max": [
                min(item["input"] for item in depths),
                max(item["input"] for item in depths),
            ],
            "output_fifo_min_max": [
                min(item["output"] for item in depths),
                max(item["output"] for item in depths),
            ],
            "dry_delay_fifo_min_max": [
                min(item["dry"] for item in depths),
                max(item["dry"] for item in depths),
            ],
            "source_pending_min_max": [
                min(item["source"] for item in depths),
                max(item["source"] for item in depths),
            ],
            "average_processing_ms": stability_stats["average_ms"],
            "p95_processing_ms": stability_stats["p95_ms"],
            "max_processing_ms": stability_stats["max_ms"],
        },
    }
    report_path = output_dir / "measurement_latest.json"
    report_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    regression_path = output_dir / "sampling_length_regression.json"
    regression_path.write_text(
        json.dumps(sampling_length_regression, indent=2), encoding="utf-8"
    )
    print(json.dumps(result, indent=2))
    print(f"Saved measurement artifacts to {output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
