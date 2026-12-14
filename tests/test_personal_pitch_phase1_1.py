import json
import math
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
import torch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
DEPENDENCY_ROOT = os.environ.get("NEWRVC_DEPENDENCY_ROOT")
if DEPENDENCY_ROOT and DEPENDENCY_ROOT not in sys.path:
    sys.path.insert(1, DEPENDENCY_ROOT)

from infer.lib.rtrvc import RVC
from tools.stress_personal_pitch_runtime_switching import run_stress


class _Rmvpe:
    def __init__(self, values):
        self.values = np.asarray(values, dtype=np.float64)

    def infer_from_audio(self, audio, thred=0.03):
        del audio, thred
        return self.values.copy()


class _MappedRuntime:
    def __init__(self, strength: float, full_shift_semitones: float = 6.0):
        self.strength = float(strength)
        self.full_shift_semitones = float(full_shift_semitones)
        self.calls = []

    @property
    def is_effective(self):
        return self.strength > 0.0

    def map_numpy(self, values, new_frame_count):
        self.calls.append(int(new_frame_count))
        source = np.asarray(values)
        return source * pow(
            2.0, self.full_shift_semitones * self.strength / 12.0
        )


class _Hubert:
    def extract_features(self, source, padding_mask, output_layer):
        del padding_mask, output_layer
        frames = max(1, source.shape[1] // 320)
        return (torch.zeros((1, frames, 4), dtype=source.dtype),)


class _Generator:
    def __init__(self, samples_per_frame: int):
        self.samples_per_frame = int(samples_per_frame)
        self.calls = []

    def infer(
        self,
        feats,
        p_len,
        pitch,
        pitchf,
        sid,
        skip_head,
        return_length,
        return_length2,
    ):
        del sid, skip_head
        self.calls.append(
            {
                "feats_shape": tuple(feats.shape),
                "p_len_shape": tuple(p_len.shape),
                "pitch_shape": tuple(pitch.shape),
                "pitchf_shape": tuple(pitchf.shape),
                "pitch": pitch.detach().cpu().clone(),
                "pitchf": pitchf.detach().cpu().clone(),
            }
        )
        frames = int(return_length2.item())
        base_frames = int(return_length.item())
        del base_frames
        length = frames * self.samples_per_frame
        return torch.zeros((1, 1, length), dtype=torch.float32), None, None


def _bare_rvc(raw_f0, runtime):
    rvc = object.__new__(RVC)
    rvc.config = SimpleNamespace(is_half=False)
    rvc.device = torch.device("cpu")
    rvc.version = "v2"
    rvc.model = _Hubert()
    rvc.model_rmvpe = _Rmvpe(raw_f0)
    rvc.net_g = _Generator(samples_per_frame=441)
    rvc.index_rate = 0.0
    rvc.if_f0 = 1
    rvc.f0_up_key = 17.0
    rvc.formant_shift = 0.0
    rvc.adaptive_f0_runtime = runtime
    rvc.adaptive_residual_pitch = 0.0
    rvc.adaptive_f0_last_error = None
    rvc.n_cpu = 1
    rvc.tgt_sr = 44100
    rvc.f0_min = 50
    rvc.f0_max = 1100
    rvc.f0_mel_min = 1127 * np.log(1 + rvc.f0_min / 700)
    rvc.f0_mel_max = 1127 * np.log(1 + rvc.f0_max / 700)
    rvc.cache_pitch = torch.zeros(512, dtype=torch.long)
    rvc.cache_pitchf = torch.zeros(512, dtype=torch.float32)
    rvc.resample_kernel = {}
    return rvc


def _coarse_f0(values):
    f0 = np.asarray(values, dtype=np.float64)
    f0_mel_min = 1127 * np.log(1 + 50 / 700)
    f0_mel_max = 1127 * np.log(1 + 1100 / 700)
    mel = 1127 * np.log(1 + f0 / 700)
    voiced = mel > 0
    mel[voiced] = (mel[voiced] - f0_mel_min) * 254 / (
        f0_mel_max - f0_mel_min
    ) + 1
    mel[mel <= 1] = 1
    mel[mel > 255] = 255
    return np.rint(mel).astype(np.int64)


class PersonalPitchPhase11Tests(unittest.TestCase):
    def test_retained_live_first_enable_runs_outside_callback_lock(self):
        result_path = (
            PROJECT_ROOT
            / "docs"
            / "measurements"
            / "personal_pitch_phase1_1"
            / "live_profile_enable_mme.json"
        )
        result = json.loads(result_path.read_text(encoding="utf-8"))
        self.assertTrue(result["completed"])
        self.assertTrue(result["passed"])
        self.assertFalse(result["dpdfnet_enabled"])
        self.assertTrue(result["profiles_are_synthetic_fixtures"])
        self.assertFalse(result["processing_lock_owned_during_hash"])
        self.assertGreaterEqual(result["callbacks_completed_during_hash"], 1)
        self.assertTrue(result["sample_accounting_continuous"])
        self.assertEqual(result["callback"]["deadline_misses"], 0)
        self.assertEqual(result["stream_status_counts"], {})
        self.assertEqual(
            result["final_sample_accounting"]["dpdfnet_latency_samples"], 0
        )

    def test_retained_real_device_runs_preserve_sample_accounting(self):
        measurement_root = (
            PROJECT_ROOT
            / "docs"
            / "measurements"
            / "personal_pitch_phase1_1"
        )
        cases = (
            ("mme_dpdfnet_disabled_30min.json", False),
            ("mme_dpdfnet_enabled_30min.json", True),
            ("wasapi_44100_dpdfnet_disabled_30min.json", False),
            ("wasapi_44100_dpdfnet_enabled_audio_duration_30min.json", True),
        )
        for filename, enabled in cases:
            with self.subTest(filename=filename):
                result = json.loads(
                    (measurement_root / filename).read_text(encoding="utf-8")
                )
                self.assertTrue(result["completed"])
                self.assertIsNone(result["runtime_error"])
                self.assertEqual(result["underrun_count"], 0)
                self.assertEqual(result["overflow_count"], 0)

                pipeline = result["final_pipeline"]
                accounting = pipeline["sample_accounting"]
                callback = pipeline["callback"]
                expected_samples = int(
                    math.ceil(
                        result["requested_duration_seconds"]
                        * result["sample_rate"]
                    )
                )
                self.assertGreaterEqual(
                    accounting["final_output_total_samples"], expected_samples
                )
                self.assertEqual(callback["deadline_misses"], 0)
                self.assertEqual(accounting["whole_block_queue_samples"], 0)
                self.assertEqual(accounting["rvc_input_fifo_samples"], 0)
                self.assertEqual(
                    accounting["microphone_input_total_samples"],
                    accounting["rvc_input_total_samples"],
                )
                self.assertEqual(
                    accounting["rvc_input_total_samples"],
                    accounting["final_output_total_samples"],
                )

                if enabled:
                    self.assertEqual(
                        accounting["microphone_input_total_samples"],
                        accounting["dpdfnet_input_total_samples"],
                    )
                    self.assertEqual(
                        accounting["dpdfnet_input_total_samples"],
                        accounting["dpdfnet_output_total_samples"],
                    )
                    self.assertGreater(accounting["dpdfnet_latency_samples"], 0)
                    self.assertLess(
                        accounting["dpdfnet_latency_samples"],
                        accounting["rvc_block_samples"],
                    )
                else:
                    self.assertEqual(accounting["dpdfnet_input_total_samples"], 0)
                    self.assertEqual(accounting["dpdfnet_output_total_samples"], 0)
                    self.assertEqual(accounting["dpdfnet_latency_samples"], 0)

                restart = result["restart_check"]
                self.assertTrue(restart["started"])
                self.assertIsNone(restart["runtime_error"])
                restarted = restart["pipeline"]["sample_accounting"]
                self.assertEqual(
                    restarted["microphone_input_total_samples"],
                    restarted["rvc_input_total_samples"],
                )
                self.assertEqual(
                    restarted["rvc_input_total_samples"],
                    restarted["final_output_total_samples"],
                )

    def test_pitch_formant_strength_matrix_preserves_generator_contracts(self):
        raw = np.geomspace(95.0, 420.0, 32).astype(np.float64)
        raw[[0, 5, 11, 19, 27]] = 0.0
        input_wav = torch.zeros(16000, dtype=torch.float32)
        output_lengths = set()
        generator_shapes = set()

        with mock.patch("infer.lib.rtrvc.printt"):
            for residual_pitch in (-2.0, 0.0, 2.0):
                for formant in (-1.0, 0.0, 1.0):
                    for strength in (0.3, 0.6, 1.0):
                        with self.subTest(
                            residual_pitch=residual_pitch,
                            formant=formant,
                            strength=strength,
                        ):
                            runtime = _MappedRuntime(strength)
                            rvc = _bare_rvc(raw, runtime)
                            rvc.formant_shift = formant
                            rvc.adaptive_residual_pitch = residual_pitch
                            output = RVC.infer(
                                rvc,
                                input_wav,
                                block_frame_16k=3200,
                                skip_head=0,
                                return_length=100,
                                f0method="rmvpe",
                            )

                            call = rvc.net_g.calls[-1]
                            output_lengths.add(int(output.numel()))
                            generator_shapes.add(
                                (
                                    call["feats_shape"],
                                    call["p_len_shape"],
                                    call["pitch_shape"],
                                    call["pitchf_shape"],
                                )
                            )
                            self.assertEqual(runtime.calls, [20])
                            self.assertEqual(rvc.cache_pitch.shape, (512,))
                            self.assertEqual(rvc.cache_pitchf.shape, (512,))

                            mapped = raw * pow(2.0, 6.0 * strength / 12.0)
                            before_formant = mapped * pow(
                                2.0, (residual_pitch - formant) / 12.0
                            )
                            formant_factor = pow(2.0, formant / 12.0)
                            generator_scale = np.ceil(100 * formant_factor) / 100
                            expected_pitchf = before_formant[3:-1] * generator_scale
                            actual_pitchf = call["pitchf"].numpy()[0, -28:]
                            np.testing.assert_allclose(
                                actual_pitchf,
                                expected_pitchf,
                                rtol=2e-6,
                                atol=1e-6,
                            )
                            np.testing.assert_array_equal(
                                actual_pitchf > 0,
                                raw[3:-1] > 0,
                            )
                            np.testing.assert_array_equal(
                                call["pitch"].numpy()[0, -28:],
                                _coarse_f0(before_formant)[3:-1],
                            )

        self.assertEqual(output_lengths, {44100})
        self.assertEqual(
            generator_shapes,
            {((1, 100, 4), (1,), (1, 100), (1, 100))},
        )

    def test_mapping_does_not_add_a_callback_boundary_pitch_jump(self):
        source_midi = np.linspace(48.0, 60.0, 202, dtype=np.float64)
        source_hz = 440.0 * np.exp2((source_midi - 69.0) / 12.0)
        runtime = _MappedRuntime(0.6)
        rvc = _bare_rvc(source_hz[:101], runtime)
        rvc.formant_shift = -1.0

        _, first = RVC.get_f0_rmvpe(
            rvc, None, 2.0 - rvc.formant_shift, new_frame_count=40
        )
        rvc.model_rmvpe.values = source_hz[101:]
        _, second = RVC.get_f0_rmvpe(
            rvc, None, 2.0 - rvc.formant_shift, new_frame_count=40
        )
        first = first.detach().cpu().numpy()
        second = second.detach().cpu().numpy()
        first_midi = 69.0 + 12.0 * np.log2(first / 440.0)
        second_midi = 69.0 + 12.0 * np.log2(second / 440.0)
        source_boundary_step = source_midi[101] - source_midi[100]
        mapped_boundary_step = second_midi[0] - first_midi[-1]
        self.assertLess(
            abs(float(mapped_boundary_step - source_boundary_step)),
            1e-4,
        )
        self.assertLess(float(np.max(np.abs(np.diff(first_midi)))), 0.1)
        self.assertLess(float(np.max(np.abs(np.diff(second_midi)))), 0.1)

    def test_runtime_switch_stress_1000_iterations(self):
        result = run_stress(iterations=1000, output_path=None)
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["iterations_completed"], 1000)
        self.assertEqual(result["exceptions"], [])
        self.assertEqual(result["partial_runtime_reads"], 0)
        self.assertEqual(result["runtime_references_alive_after_disable"], 0)
        self.assertEqual(result["threads_delta"], 0)
        self.assertEqual(result["audio_stream_factory_calls"], 0)


if __name__ == "__main__":
    unittest.main()
