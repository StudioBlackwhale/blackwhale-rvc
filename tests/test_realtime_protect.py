"""Realtime 子音・息の保護: settings mapping, feature blending, UI row and old files."""
from types import SimpleNamespace
import unittest

import torch

from infer.lib.feature_protect import protect_features
import realtime_backend as backend
from model_settings import GENERAL_PARAMETER_ROWS, factory_settings
from settings_transfer import decode_transfer
import test_model_settings as fixtures

KEY = "子音・息の保護"


class ProtectMappingTests(unittest.TestCase):
    def test_strength_maps_to_pipeline_units_and_back(self):
        for strength, protect in ((0, 0.5), (34, 0.33), (100, 0.0), (50, 0.25)):
            self.assertEqual(backend.protect_from_strength(strength), protect)
            self.assertEqual(backend.protect_to_strength(protect), strength)
        for bad in (None, "x", float("nan"), float("inf")):
            self.assertEqual(backend.protect_from_strength(bad), 0.5)
        self.assertEqual(backend.protect_from_strength(-5), 0.5)
        self.assertEqual(backend.protect_from_strength(500), 0.0)

    def test_row_defaults_to_off_so_saved_models_sound_the_same(self):
        row = next(r for r in GENERAL_PARAMETER_ROWS if r[0] == KEY)
        self.assertEqual(row[1:6], ("int", 0, 100, 1, 0))
        self.assertEqual(factory_settings()["parameters"][KEY], 0)
        self.assertEqual(backend.RealtimeSettings.__dataclass_fields__["protect"].default, 0.5)

    def test_old_export_without_the_key_imports_as_off(self):
        values = factory_settings()
        del values["parameters"][KEY]
        document = {"format": "newrvc-model-settings", "version": 1, "settings": {"version": 2, "values": values}}
        self.assertEqual(decode_transfer(document)["values"]["parameters"][KEY], 0)
        partial = decode_transfer(document, partial=True)["values"]["parameters"]
        self.assertNotIn(KEY, partial)  # partial import keeps the current value


class ProtectBlendTests(unittest.TestCase):
    def setUp(self):
        self.feats = torch.full((1, 4, 3), 2.0)
        self.original = torch.zeros((1, 4, 3))
        self.pitchf = torch.tensor([[0.0, 220.0, 0.5, 180.0]])

    def test_unvoiced_frames_take_original_features(self):
        out = protect_features(self.feats, self.original, self.pitchf, 0.25)
        torch.testing.assert_close(out[0, :, 0], torch.tensor([0.5, 2.0, 0.5, 2.0]))

    def test_off_and_full_strength(self):
        self.assertIs(protect_features(self.feats, self.original, self.pitchf, 0.5), self.feats)
        out = protect_features(self.feats, self.original, self.pitchf, 0.0)
        torch.testing.assert_close(out[0, :, 1], torch.tensor([0.0, 2.0, 0.0, 2.0]))

    def test_half_precision_keeps_dtype(self):
        out = protect_features(self.feats.half(), self.original.half(), self.pitchf, 0.33)
        self.assertEqual(out.dtype, torch.float16)


class ProtectUiTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.w = self.fixture.window

    def row(self):
        return {r.title: r for r in self.w._model_slider_rows()}[KEY]

    def test_general_card_row_round_trips_through_settings(self):
        row = self.row()
        self.assertTrue(row.toolTip())
        row.value_box.setValue(40)
        state = self.w._collect_runtime_state()
        self.assertEqual(state["parameters"][KEY], 40)
        state.update(model_path=fixtures.main_window.__file__, audio_input="in", audio_output="out")
        settings = backend.RealtimeSettings.from_state(dict(state, model_path=self._model()))
        self.assertEqual(settings.protect, 0.3)

    def test_disabled_without_an_index_file_but_keeps_its_value(self):
        from pathlib import Path
        row = self.row()
        row.value_box.setValue(40)
        self.w._collect_runtime_state()
        self.assertTrue(row.isEnabled())
        Path(self.w.presets[0]["index_path"]).unlink()
        state = self.w._collect_runtime_state()
        self.assertFalse(row.isEnabled())
        self.assertEqual(row.value_box.value(), 40)
        self.assertEqual(state["parameters"][KEY], 40)
        self.assertEqual(state["parameters"]["Index使用率"], 0.0)  # so the engine never applies it

    def test_index_rate_zero_with_a_file_leaves_it_enabled(self):
        rows = {r.title: r for r in self.w._model_slider_rows()}
        rows["Index使用率"].value_box.setValue(0.0)
        self.w._collect_runtime_state()
        self.assertTrue(self.row().isEnabled())

    def _model(self):
        import tempfile, os
        handle, path = tempfile.mkstemp(suffix=".pth")
        os.close(handle)
        self.addCleanup(os.remove, path)
        return path


class EngineAppliesProtectPerBlock(unittest.TestCase):
    def test_block_sets_protect_on_the_model_before_inference(self):
        seen = []
        engine = backend.HeadlessRealtimeEngine.__new__(backend.HeadlessRealtimeEngine)

        class Stop(Exception):
            pass

        def infer(*args):
            seen.append(engine.rvc.protect)
            raise Stop

        engine.rvc = SimpleNamespace(infer=infer)
        settings = SimpleNamespace(protect=0.2, f0method="rmvpe", threhold=-60)
        import numpy as np
        engine.block_frame, engine.block_frame_16k, engine.zc = 800, 160, 80
        engine.config = SimpleNamespace(device="cpu")
        engine.samplerate = 8000
        engine.input_wav = torch.zeros(4000)
        engine.input_wav_res = torch.zeros(8000)
        engine.skip_head, engine.return_length = 10, 20
        engine.resampler, engine.resampler2 = object(), None
        engine._run_resampler = lambda _, __, audio: torch.zeros(160 * (audio.shape[0] // 80))
        engine.function = "vc"
        engine.rms_buffer = np.zeros(320, dtype=np.float32)
        from unittest.mock import patch
        import torch.nn.functional as functional
        with patch.multiple(backend, torch=torch, F=functional, np=np), self.assertRaises(Stop):
            engine._process_rvc_block(np.full(800, 0.1, dtype=np.float32), settings)
        self.assertEqual(seen, [0.2])


if __name__ == "__main__":
    unittest.main()
