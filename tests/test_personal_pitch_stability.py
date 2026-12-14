import sys
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tools.benchmark_personal_pitch_adapter import run_benchmark
from tools.test_personal_pitch_adapter_stability import run_stability


class PersonalPitchStabilityTests(unittest.TestCase):
    def test_mapper_performance_contract(self):
        result = run_benchmark(iterations=1000, window_frames=512)
        self.assertTrue(result["passes_targets"], result["enabled_mapper"])
        self.assertFalse(result["new_cpu_gpu_sync"])

    def test_irregular_stream_contract_and_twenty_profile_switches(self):
        result = run_stability(duration_minutes=0.5, seed=1234)
        self.assertTrue(result["passed"], result)
        self.assertEqual(
            result["total_new_frames_processed"],
            result["total_new_frames_expected"],
        )
        self.assertEqual(result["vuv_position_changes"], 0)
        self.assertEqual(result["length_errors"], 0)
        self.assertEqual(result["audio_history_frames"], 0)
        self.assertEqual(result["queue_depth"], 0)
        self.assertEqual(result["profile_switches"], 20)
        self.assertEqual(result["leaked_switched_runtimes"], 0)


if __name__ == "__main__":
    unittest.main()
