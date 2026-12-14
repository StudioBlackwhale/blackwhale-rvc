"""Release factory defaults and preservation of explicitly saved preferences."""
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_model_settings as fixtures
import main_window
from model_settings import factory_settings, encode_settings, restore_settings
from fade_modes import read_fade_modes, mode_pair, switch_fade_mode
from program_settings import preferences
from sample_models import load_samples, sample_settings, sync_presets


class ReleaseDefaultsTests(unittest.TestCase):
    def test_requested_model_defaults(self):
        state = factory_settings()
        self.assertEqual(state['parameters'], {
            'ノイズゲート': -60, 'ピッチ': 17, '音色': .5, 'Index使用率': 0,
            '音量バランス': .95, '子音・息の保護': 0, 'サンプリング長さ': .75,
            'プロセス数': 4, 'フェード長': .04, '後方文脈': .16, '追加推論時間': 3,
        })
        self.assertEqual(state['algorithm'], 'rmvpe')
        self.assertTrue(state['dpdfnet_enabled'])
        self.assertFalse(state['output_noise_cancel'])
        self.assertFalse(state['vocoder'])

    def test_fade_default_and_first_separation(self):
        memory = read_fade_modes(factory_settings())
        self.assertTrue(memory['integrated'])
        self.assertEqual(memory['combined'], .20)
        self.assertEqual(mode_pair(memory), (.04, .16))
        self.assertEqual(mode_pair(switch_fade_mode(memory, False)), (.04, .16))

    def test_application_defaults_and_saved_overrides(self):
        prefs = preferences(None)
        expected = dict(dark_mode=False, start_last=True, preload=True,
                        auto_start=False, startup_mode='realtime', show_tooltips=True,
                        auto_device_sample_rate=True, confirm_passthrough=True,
                        low_latency_monitor=False)
        for key, value in expected.items():
            self.assertEqual(prefs[key], value, key)
        saved = dict(dark_mode=True, preload=False, auto_device_sample_rate=False,
                     confirm_passthrough=False, low_latency_monitor=True,
                     startup_mode='file', show_tooltips=False)
        for key, value in saved.items():
            self.assertEqual(preferences(saved)[key], value, key)

    def test_existing_model_values_are_not_reset(self):
        old = factory_settings()
        old.update(dpdfnet_enabled=False, vocoder=True)
        old['parameters'].update({'ピッチ': -4, '音色': -.3, 'Index使用率': .7,
                                 'サンプリング長さ': .5, '追加推論時間': 2.5,
                                 'フェード長': .04, '後方文脈': .01})
        old['fade_modes'].update(combined=.05, lookahead=.01)
        before = deepcopy(old)
        self.assertEqual(restore_settings(encode_settings(old), factory_settings()), before)
        self.assertEqual(old, before)

    def test_sample_defaults_and_existing_sample_preservation(self):
        samples = load_samples()
        self.assertTrue(samples)
        for sample in samples:
            self.assertEqual(sample_settings(sample['parameters'])['values'], factory_settings())
        presets, _ = sync_presets([], samples, 'test')
        presets[0]['settings']['values']['parameters']['ピッチ'] = 8
        presets[0]['settings']['values']['dpdfnet_enabled'] = False
        before = deepcopy(presets)
        restored, _ = sync_presets(presets, samples, 'later')
        self.assertEqual(restored, before)

    def test_new_install_ui_and_legacy_config(self):
        fixture = fixtures.ModelSettingsUiTests()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        # A fresh installer writes only its chosen language.
        main_window.UI_STATE_PATH.write_text('{"language":"ko_KR"}', encoding='utf-8')
        window = fixture.create_window()
        state = window._collect_runtime_state()
        for key, value in factory_settings()['parameters'].items():
            self.assertEqual(state['parameters'][key], value, (key, window.ui_state, window.presets))
        self.assertTrue(window.dpdfnet_toggle.isChecked())
        self.assertFalse(window.integrated_fade_check.isChecked())
        self.assertTrue(window.close_to_tray)
        self.assertFalse(state['wasapi_exclusive'])
        legacy = window._load_legacy_ui_state()
        self.assertEqual(legacy['parameters']['ピッチ'], 17)
        self.assertEqual(legacy['parameters']['ノイズゲート'], -60)
        self.assertTrue(legacy['dpdfnet_enabled'])

    def test_old_legacy_noise_setting_is_not_reinterpreted(self):
        fixture = fixtures.ModelSettingsUiTests()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        window = fixture.window
        old = json.loads((Path(main_window.__file__).parents[1] / 'configs/config.json').read_text('utf-8'))
        old.pop('dpdfnet_enabled')
        old['I_noise_reduce'] = True
        with patch.object(main_window.json, 'loads', return_value=old):
            self.assertFalse(window._load_legacy_ui_state()['dpdfnet_enabled'])
