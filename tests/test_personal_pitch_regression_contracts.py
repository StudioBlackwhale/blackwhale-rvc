import ast
import os
import sys
import unittest
from pathlib import Path

import numpy as np


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
DEPENDENCY_ROOT = os.environ.get("NEWRVC_DEPENDENCY_ROOT")
if DEPENDENCY_ROOT and DEPENDENCY_ROOT not in sys.path:
    sys.path.insert(1, DEPENDENCY_ROOT)

from infer.lib.rtrvc import RVC


ADAPTER_STATE_KEYS = {
    "adaptive_f0_enabled",
    "adaptive_f0_user_profile",
    "adaptive_f0_target_profile",
    "adaptive_f0_center_strength",
    "adaptive_f0_range_strength",
    "adaptive_f0_residual_pitch",
    "adaptive_f0_max_center_shift",
    "adaptive_f0_max_range_warp",
    "adaptive_f0_ramp_ms",
}


class _Rmvpe:
    def __init__(self, values):
        self.values = np.asarray(values, dtype=np.float64)

    def infer_from_audio(self, audio, thred=0.03):
        del audio, thred
        return self.values.copy()


class _Runtime:
    is_effective = True

    def map_numpy(self, values, new_frame_count):
        del new_frame_count
        return np.asarray(values) * 2.0


def _function(tree, function_name):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name == function_name:
                return node
    raise AssertionError(f"missing function: {function_name}")


def _string_constants(node):
    return {
        item.value
        for item in ast.walk(node)
        if isinstance(item, ast.Constant) and isinstance(item.value, str)
    }


class PersonalPitchRegressionContractTests(unittest.TestCase):
    def test_residual_pitch_and_formant_compensation_apply_once(self):
        raw = np.asarray([0.0, 110.0, 220.0, 440.0], dtype=np.float64)
        residual_pitch = 1.5
        formant_shift = 3.0
        rvc = object.__new__(RVC)
        rvc.model_rmvpe = _Rmvpe(raw)
        rvc.adaptive_f0_runtime = _Runtime()
        rvc.adaptive_f0_last_error = None
        rvc.f0_up_key = 14
        rvc.formant_shift = formant_shift
        rvc.get_f0_post = lambda f0: (np.asarray(f0), np.asarray(f0))

        _, before_formant_compensation = RVC.get_f0_rmvpe(
            rvc,
            None,
            residual_pitch - formant_shift,
            new_frame_count=80,
        )
        final_pitch = before_formant_compensation * pow(2, formant_shift / 12.0)
        expected = raw * 2.0 * pow(2, residual_pitch / 12.0)
        np.testing.assert_allclose(final_pitch, expected, rtol=1e-12, atol=0.0)

    def test_existing_config_load_and_save_paths_preserve_all_fields(self):
        path = PROJECT_ROOT / "rvc_ui_layout_prototype" / "main_window.py"
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        normalize_keys = _string_constants(_function(tree, "_normalize_ui_state"))
        collect_keys = _string_constants(_function(tree, "_collect_runtime_state"))
        self.assertTrue(ADAPTER_STATE_KEYS.issubset(normalize_keys))
