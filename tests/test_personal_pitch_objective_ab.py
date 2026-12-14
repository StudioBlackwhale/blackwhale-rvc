import sys
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tools.evaluate_personal_pitch_adapter_ab import evaluate


class PersonalPitchObjectiveAbTests(unittest.TestCase):
    def test_four_required_synthetic_source_target_groups(self):
        result = evaluate()
        self.assertTrue(result["passed"], result)
        self.assertFalse(result["listening_test_performed"])
        self.assertEqual(len(result["scenarios"]), 4)
        for scenario in result["scenarios"]:
            with self.subTest(scenario=scenario["scenario"]):
                c = scenario["variants"]["C_adaptive_residual_0"]
                self.assertEqual(c["vuv_position_changes"], 0)
                self.assertEqual(c["new_octave_jumps"], 0)
                self.assertGreater(c["contour_correlation"], 0.95)
                self.assertGreater(c["delta_f0_correlation"], 0.90)


if __name__ == "__main__":
    unittest.main()
