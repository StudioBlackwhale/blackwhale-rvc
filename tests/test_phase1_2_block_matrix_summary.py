from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tools.summarize_phase1_2_block_matrix import summarize_run


class BlockMatrixSummaryTests(unittest.TestCase):
    def test_deadline_sample_and_quiescent_fifo_summary(self) -> None:
        data = {
            "completed": True,
            "host_api": "MME",
            "dpdfnet_enabled": True,
            "sample_rate": 48000,
            "rvc_block_samples": 4800,
            "completed_audio_seconds": 20.0,
            "underrun_count": 0,
            "overflow_count": 0,
            "final_pipeline": {
                "callback": {
                    "callbacks": 200,
                    "average_ms": 40.0,
                    "p95_ms": 50.0,
                    "p99_ms": 60.0,
                    "max_ms": 80.0,
                    "budget_ms": 100.0,
                    "deadline_misses": 0,
                },
                "sample_accounting": {
                    "microphone_input_total_samples": 960000,
                    "dpdfnet_input_total_samples": 960000,
                    "dpdfnet_output_total_samples": 960000,
                    "rvc_input_total_samples": 960000,
                    "final_output_total_samples": 960000,
                    "dpdfnet_latency_samples": 2879,
                },
                "enhancer": {
                    "input_fifo_samples": 0,
                    "output_fifo_samples": 479,
                    "dry_delay_fifo_samples": 2879,
                    "source_pending_samples": 2400,
                },
            },
            "restart_check": {"requested": True, "started": True, "runtime_error": None},
            "samples": [
                {
                    "elapsed_seconds": 10.0,
                    "sample_accounting": {
                        "microphone_input_total_samples": 4800,
                        "final_output_total_samples": 0,
                    },
                    "enhancer": {
                        "input_fifo_samples": 0,
                        "output_fifo_samples": 479,
                        "dry_delay_fifo_samples": 7679,
                        "source_pending_samples": 7200,
                    },
                    "process": {},
                },
                {
                    "elapsed_seconds": 15.0,
                    "sample_accounting": {"in_flight_samples": 0},
                    "enhancer": {
                        "input_fifo_samples": 0,
                        "output_fifo_samples": 479,
                        "dry_delay_fifo_samples": 2879,
                        "source_pending_samples": 2400,
                    },
                    "process": {},
                },
            ],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "run.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            summary = summarize_run(path, Path(directory))

        self.assertEqual(summary["deadline_ratio"]["p99"], 0.6)
        self.assertTrue(summary["sample_accounting"]["exact"])
        self.assertEqual(
            summary["settled_fifo"]["dry_delay_fifo_samples"]["max"], 2879
        )
        self.assertFalse(summary["whole_block_latency_detected"])
        self.assertTrue(summary["strict_pass"])

    def test_full_block_latency_and_deadline_miss_fail(self) -> None:
        data = {
            "completed": True,
            "host_api": "MME",
            "dpdfnet_enabled": True,
            "sample_rate": 48000,
            "rvc_block_samples": 38400,
            "final_pipeline": {
                "callback": {"budget_ms": 800.0, "deadline_misses": 1},
                "sample_accounting": {
                    "microphone_input_total_samples": 38400,
                    "dpdfnet_input_total_samples": 38400,
                    "dpdfnet_output_total_samples": 38400,
                    "rvc_input_total_samples": 38400,
                    "final_output_total_samples": 38400,
                    "dpdfnet_latency_samples": 38400,
                },
            },
            "restart_check": {"requested": False},
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "run.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            summary = summarize_run(path, Path(directory))

        self.assertTrue(summary["whole_block_latency_detected"])
        self.assertFalse(summary["strict_pass"])


if __name__ == "__main__":
    unittest.main()
