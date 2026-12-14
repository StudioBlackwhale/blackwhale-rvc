import ast
import inspect
import os
import textwrap
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import torch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
DEPENDENCY_ROOT = os.environ.get("NEWRVC_DEPENDENCY_ROOT")
if DEPENDENCY_ROOT and DEPENDENCY_ROOT not in sys.path:
    sys.path.insert(1, DEPENDENCY_ROOT)

from infer.lib.rtrvc import RVC
from infer.lib import jit


class SynthesizerCacheTests(unittest.TestCase):
    def test_jit_cache_is_bound_to_the_weights_loaded_at_export(self):
        config = SimpleNamespace(device=torch.device('cpu'), dml=False, use_jit=True, is_half=False)
        baseline = SimpleNamespace(model=object(), pth_path='')

        def load_voice(path):
            return RVC(0, 0, str(path), '', 0, 1, None, None, config, last_rvc=baseline)

        def load_weights(path, device):
            return MagicMock(), {'config': [1, 1, 48000], 'weight': {}}

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'synth.pth'
            cache = path.with_suffix('.jit')
            path.write_bytes(b'old weights')
            with patch('infer.lib.jit.get_synthesizer.get_synthesizer', side_effect=load_weights) as source, \
                    patch.object(jit, 'export', return_value={'model': b'jit'}), \
                    patch.object(torch.jit, 'load', return_value=MagicMock()):
                load_voice(path)
                self.assertTrue(cache.is_file())
                load_voice(path)
                self.assertEqual(source.call_count, 1)
                replacement = path.with_name('replacement.pth')
                replacement.write_bytes(b'new weights')
                stamp = path.stat().st_mtime_ns
                os.utime(replacement, ns=(stamp, stamp))
                os.replace(replacement, path)
                load_voice(path)
                self.assertEqual(source.call_count, 2)
                legacy = jit.load(str(cache))
                del legacy['source_stamp']
                jit.save(legacy, str(cache))
                load_voice(path)
                self.assertEqual(source.call_count, 3)


class _Rmvpe:
    def __init__(self, values):
        self.values = np.asarray(values)

    def infer_from_audio(self, audio, thred=0.03):
        del audio, thred
        return self.values.copy()


class _Runtime:
    def __init__(self, effective=True, scale=2.0, failure=None):
        self.is_effective = effective
        self.scale = scale
        self.failure = failure
        self.calls = []

    def map_numpy(self, values, new_frame_count):
        self.calls.append((np.asarray(values).copy(), new_frame_count))
        if self.failure is not None:
            raise self.failure
        return np.asarray(values) * self.scale


def _bare_rvc(raw_f0, runtime=None):
    rvc = object.__new__(RVC)
    rvc.model_rmvpe = _Rmvpe(raw_f0)
    rvc.adaptive_f0_runtime = runtime
    rvc.adaptive_residual_pitch = 0.0
    rvc.adaptive_f0_last_error = None
    rvc.f0_up_key = 12
    rvc.formant_shift = 2.0
    rvc.get_f0_post = lambda f0: (np.asarray(f0).copy(), np.asarray(f0).copy())
    return rvc


class RvcF0IntegrationTests(unittest.TestCase):
    def test_disabled_path_is_bit_identical_to_legacy_rmvpe_math(self):
        raw = np.asarray([0.0, 110.0, 220.0, 440.0], dtype=np.float64)
        rvc = _bare_rvc(raw)
        _, continuous = RVC.get_f0_rmvpe(rvc, None, 10.0, new_frame_count=20)
        expected = raw * pow(2, 10.0 / 12.0)
        np.testing.assert_array_equal(continuous, expected)

    def test_zero_strength_runtime_is_not_called(self):
        runtime = _Runtime(effective=False, failure=AssertionError("mapper must be bypassed"))
        raw = np.asarray([0.0, 110.0, 220.0], dtype=np.float32)
        rvc = _bare_rvc(raw, runtime)
        _, continuous = RVC.get_f0_rmvpe(rvc, None, 10.0, new_frame_count=32)
        np.testing.assert_array_equal(continuous, raw * pow(2, 10.0 / 12.0))
        self.assertEqual(runtime.calls, [])

    def test_mapping_precedes_residual_pitch_and_preserves_vuv(self):
        runtime = _Runtime(effective=True, scale=2.0)
        raw = np.asarray([0.0, 110.0, 220.0], dtype=np.float64)
        rvc = _bare_rvc(raw, runtime)
        residual_minus_formant = -2.0
        _, continuous = RVC.get_f0_rmvpe(
            rvc, None, residual_minus_formant, new_frame_count=24
        )
        expected = raw * 2.0 * pow(2, residual_minus_formant / 12.0)
        np.testing.assert_array_equal(continuous, expected)
        self.assertEqual(np.flatnonzero(continuous).tolist(), [1, 2])
        self.assertEqual(runtime.calls[0][1], 24)

    def test_mapper_failure_disables_runtime_and_uses_legacy_pitch(self):
        runtime = _Runtime(effective=True, failure=RuntimeError("mapping failed"))
        raw = np.asarray([110.0, 220.0], dtype=np.float64)
        rvc = _bare_rvc(raw, runtime)
        _, continuous = RVC.get_f0_rmvpe(rvc, None, -2.0, new_frame_count=10)
        expected = raw * pow(2, (rvc.f0_up_key - rvc.formant_shift) / 12.0)
        np.testing.assert_array_equal(continuous, expected)
        self.assertIsNone(rvc.adaptive_f0_runtime)
        self.assertIn("mapping failed", rvc.adaptive_f0_last_error)

    def test_only_rmvpe_contains_the_mapper_call(self):
        rmvpe_source = inspect.getsource(RVC.get_f0_rmvpe)
        fcpe_source = inspect.getsource(RVC.get_f0_fcpe)
        get_f0_source = inspect.getsource(RVC.get_f0)
        self.assertIn("runtime.map_numpy", rmvpe_source)
        self.assertNotIn("adaptive_f0", fcpe_source)
        tree = ast.parse(textwrap.dedent(get_f0_source))
        calls = [
            node.func.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        ]
        self.assertEqual(calls.count("get_f0_rmvpe"), 1)

    def test_call_order_and_existing_cache_generator_contract_are_guarded(self):
        rmvpe_source = inspect.getsource(RVC.get_f0_rmvpe)
        self.assertLess(rmvpe_source.index("infer_from_audio"), rmvpe_source.index("map_numpy"))
        self.assertLess(rmvpe_source.index("map_numpy"), rmvpe_source.index("f0 *= pow"))
        self.assertLess(rmvpe_source.index("f0 *= pow"), rmvpe_source.index("get_f0_post"))
        infer_source = inspect.getsource(RVC.infer)
        self.assertIn("pitch_key - self.formant_shift", infer_source)
        self.assertIn("self.cache_pitch[:-shift] = self.cache_pitch[shift:].clone()", infer_source)
        self.assertIn("self.cache_pitchf[:-shift] = self.cache_pitchf[shift:].clone()", infer_source)
        self.assertIn("cache_pitch,\n                    cache_pitchf", infer_source)


if __name__ == "__main__":
    unittest.main()
