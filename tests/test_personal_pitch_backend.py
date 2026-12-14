import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from infer.prosody.profile import (
    F0Profile,
    PITCH_FORMULA,
    PITCH_UNIT,
    RmvpeSignature,
    TargetBinding,
    save_f0_profile,
    sha256_file,
)
from rvc_ui_layout_prototype import realtime_backend


QUANTILES = (40.0, 42.0, 44.0, 47.0, 50.0, 53.0, 56.0, 58.0, 60.0)


def _state(model_path: Path, **overrides):
    state = {
        "model_path": str(model_path),
        "index_path": "",
        "audio_host": "test host",
        "audio_input": "test input",
        "audio_output": "test output",
        "sample_rate": 48000,
        "algorithm": "rmvpe",
        "parameters": {"Index使用率": 0.0, "ピッチ": 14},
    }
    state.update(overrides)
    return state


def _write_profile_pair(root: Path, model_path: Path):
    rmvpe_path = root / "assets" / "rmvpe" / "rmvpe.pt"
    rmvpe_path.parent.mkdir(parents=True)
    rmvpe_path.write_bytes(b"rmvpe checkpoint")
    signature = RmvpeSignature(
        name="rmvpe",
        implementation="newrvcv2.infer.lib.rmvpe.RMVPE",
        checkpoint_sha256=sha256_file(rmvpe_path),
        threshold=0.03,
        sample_rate=16000,
        hop_length=160,
        f0_min=50.0,
        f0_max=1100.0,
        precision="float32",
    )
    user = F0Profile(
        schema_version=1,
        profile_type="user",
        status="preview",
        pitch_unit=PITCH_UNIT,
        pitch_formula=PITCH_FORMULA,
        extractor=signature,
        voiced_frames=4000,
        voiced_seconds=40.0,
        quantiles=QUANTILES,
    )
    target = F0Profile(
        schema_version=1,
        profile_type="target",
        status="preview",
        pitch_unit=PITCH_UNIT,
        pitch_formula=PITCH_FORMULA,
        extractor=signature,
        voiced_frames=4000,
        voiced_seconds=40.0,
        quantiles=tuple(value + 8.0 for value in QUANTILES),
        target_binding=TargetBinding(
            model_id=model_path.stem,
            model_sha256=sha256_file(model_path),
            profile_revision="1",
        ),
    )
    user_path = root / "profiles" / "user.json"
    target_path = root / "profiles" / "target.json"
    save_f0_profile(user_path, user)
    save_f0_profile(target_path, target)
    return user_path, target_path


class _Runtime:
    def __init__(self):
        self.strengths = []
        self.is_effective = True

    def set_strengths(self, center, width):
        self.strengths.append((center, width))


class _Rvc:
    def __init__(self, runtime=None):
        self.adaptive_f0_runtime = runtime
        self.adaptive_f0_last_error = None
        self.runtime_changes = []
        self.residual_changes = []

    def change_adaptive_f0_runtime(self, runtime, residual):
        self.adaptive_f0_runtime = runtime
        self.runtime_changes.append((runtime, residual))

    def change_adaptive_residual_pitch(self, residual):
        self.residual_changes.append(residual)

    def change_key(self, value):
        pass

    def change_formant(self, value):
        pass

    def change_index_rate(self, value):
        pass


class PersonalPitchBackendTests(unittest.TestCase):
    def test_old_state_defaults_disabled_and_residual_does_not_inherit_legacy_pitch(self):
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / "voice.pth"
            model.write_bytes(b"voice")
            settings = realtime_backend.RealtimeSettings.from_state(_state(model))
            self.assertFalse(settings.adaptive_f0_enabled)
            self.assertEqual(settings.pitch, 14)
            self.assertEqual(settings.adaptive_f0_residual_pitch, 0.0)
            self.assertEqual(settings.adaptive_f0_ramp_ms, 200.0)

    def test_settings_round_trip_all_adapter_fields(self):
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / "voice.pth"
            model.write_bytes(b"voice")
            settings = realtime_backend.RealtimeSettings.from_state(
                _state(
                    model,
                    adaptive_f0_enabled=True,
                    adaptive_f0_user_profile="user.json",
                    adaptive_f0_target_profile="target.json",
                    adaptive_f0_center_strength=0.4,
                    adaptive_f0_range_strength=0.7,
                    adaptive_f0_residual_pitch=-1.5,
                    adaptive_f0_ramp_ms=250,
                )
            )
            restored = realtime_backend.RealtimeSettings.from_state(
                realtime_backend._settings_to_state(settings)
            )
            self.assertEqual(restored, settings)

    def test_disabled_and_unsupported_paths_do_not_hash_or_read_profiles(self):
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / "voice.pth"
            model.write_bytes(b"voice")
            engine = realtime_backend.HeadlessRealtimeEngine()
            engine.config = SimpleNamespace(is_half=False)
            engine._cached_sha256 = mock.Mock(side_effect=AssertionError("must not hash"))
            disabled = realtime_backend.RealtimeSettings.from_state(_state(model))
            self.assertIsNone(engine._build_adaptive_f0_runtime(disabled))
            unsupported = realtime_backend.RealtimeSettings.from_state(
                _state(model, adaptive_f0_enabled=True, algorithm="fcpe")
            )
            self.assertIsNone(engine._build_adaptive_f0_runtime(unsupported))
            self.assertFalse(unsupported.adaptive_f0_enabled)
            self.assertEqual(engine._cached_sha256.call_count, 0)

    def test_valid_profiles_create_one_runtime_and_bind_the_target_model(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            model = root / "voice.pth"
            model.write_bytes(b"voice model")
            user_path, target_path = _write_profile_pair(root, model)
            settings = realtime_backend.RealtimeSettings.from_state(
                _state(
                    model,
                    adaptive_f0_enabled=True,
                    adaptive_f0_user_profile=str(user_path),
                    adaptive_f0_target_profile=str(target_path),
                )
            )
            engine = realtime_backend.HeadlessRealtimeEngine()
            engine.config = SimpleNamespace(is_half=False)
            with mock.patch.object(realtime_backend, "PROJECT_ROOT", root):
                runtime = engine._build_adaptive_f0_runtime(settings)
            self.assertIsNotNone(runtime)
            self.assertTrue(settings.adaptive_f0_enabled)
            self.assertEqual(engine.adaptive_f0_status, "initialized")

    def test_model_mismatch_disables_adapter_but_keeps_backend_available(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            model = root / "voice.pth"
            model.write_bytes(b"voice model")
            user_path, target_path = _write_profile_pair(root, model)
            model.write_bytes(b"changed voice model")
            settings = realtime_backend.RealtimeSettings.from_state(
                _state(
                    model,
                    adaptive_f0_enabled=True,
                    adaptive_f0_user_profile=str(user_path),
                    adaptive_f0_target_profile=str(target_path),
                )
            )
            engine = realtime_backend.HeadlessRealtimeEngine()
            engine.config = SimpleNamespace(is_half=False)
            with mock.patch.object(realtime_backend, "PROJECT_ROOT", root):
                self.assertIsNone(engine._build_adaptive_f0_runtime(settings))
            self.assertFalse(settings.adaptive_f0_enabled)
            self.assertEqual(engine.adaptive_f0_status, "initialization_failed")

    def test_live_profile_change_builds_before_atomic_runtime_replacement(self):
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / "voice.pth"
            model.write_bytes(b"voice")
            old = realtime_backend.RealtimeSettings.from_state(_state(model))
            new = realtime_backend.RealtimeSettings.from_state(
                _state(
                    model,
                    adaptive_f0_enabled=True,
                    adaptive_f0_user_profile="user.json",
                    adaptive_f0_target_profile="target.json",
                )
            )
            engine = realtime_backend.HeadlessRealtimeEngine()
            engine._running = True
            engine.stream = object()
            engine.settings = old
            engine.rvc = _Rvc()
            replacement = _Runtime()
            build_thread_ids = []

            def build(settings):
                build_thread_ids.append(threading.get_ident())
                return replacement

            engine._build_adaptive_f0_runtime = build
            engine.update_settings(new)
            self.assertEqual(build_thread_ids, [threading.get_ident()])
            self.assertEqual(engine.rvc.runtime_changes, [(replacement, 0.0)])
            self.assertIs(engine.rvc.adaptive_f0_runtime, replacement)

    def test_strength_change_reuses_runtime_without_profile_reload(self):
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / "voice.pth"
            model.write_bytes(b"voice")
            base_state = _state(
                model,
                adaptive_f0_enabled=True,
                adaptive_f0_user_profile="user.json",
                adaptive_f0_target_profile="target.json",
            )
            old = realtime_backend.RealtimeSettings.from_state(base_state)
            new = realtime_backend.RealtimeSettings.from_state(
                {**base_state, "adaptive_f0_center_strength": 0.3, "adaptive_f0_range_strength": 0.6}
            )
            runtime = _Runtime()
            engine = realtime_backend.HeadlessRealtimeEngine()
            engine._running = True
            engine.stream = object()
            engine.settings = old
            engine.rvc = _Rvc(runtime)
            engine._build_adaptive_f0_runtime = mock.Mock(
                side_effect=AssertionError("strength changes must not reload profiles")
            )
            engine.update_settings(new)
            self.assertEqual(runtime.strengths, [(0.3, 0.6)])
            self.assertEqual(engine._build_adaptive_f0_runtime.call_count, 0)


if __name__ == "__main__":
    unittest.main()
