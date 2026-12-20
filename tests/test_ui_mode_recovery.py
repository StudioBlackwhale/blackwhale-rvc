"""Regression checks for model identity, per-mode transfer and shared monitor controls."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

import test_model_settings as fixtures
from model_settings import factory_settings
from realtime_backend import BackendError, RealtimeSettings
from settings_transfer import decode_transfer, encode_transfer

ui = fixtures.main_window


class UiModeRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(ui, 'GlobalHotkeys'))
        self.enterContext(patch.object(ui.MainWindow, '_startup_actions'))
        self.enterContext(patch('tts_bridge.bundled_chatterbox', return_value=True))
        fixture = self.fixture = fixtures.ModelSettingsUiTests()
        fixture.setUpClass()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.w = fixture.window
        self.path = fixture.root / 'exchange.json'

    def _read(self):
        return json.loads(self.path.read_text(encoding='utf-8'))

    def _accept(self, model_id='a'):
        with patch.object(ui, 'AppMessageDialog') as dialog:
            dialog.return_value.exec.return_value = 1
            self.assertTrue(self.w.import_model_settings(self.path, model_id))

    def test_rejected_preset_with_same_model_restores_live_pitch_index_and_selection(self):
        w = self.w
        c = w.backend_controller
        model = self.fixture.root / 'shared.pth'
        model.touch()
        for preset in w.presets:
            preset.update(model_path=str(model))
        w.presets[1].update(index_path=str(self.fixture.root / 'missing.index'),
                            settings={'version': 2, 'values': {'parameters': {'ピッチ': 8, 'Index使用率': .25}}})
        w.select_preset('a')
        self.fixture.general_row().value_box.setValue(14)  # deliberately unsaved
        live = RealtimeSettings.from_state(w._collect_runtime_state())
        self.assertEqual(live.preset_id, 'a')
        c.engine.settings = live
        c.is_running = True
        w._on_backend_started()
        c.reset_mock()

        def reject(state):
            with self.assertRaises(BackendError):
                RealtimeSettings.from_state(state)
            w._on_backend_error('Missing index')

        c.update.side_effect = reject
        w.select_preset('b')
        self.assertEqual((w.selected_preset_id, w._confirmed_preset_id), ('a', 'a'))
        self.assertEqual(w.runtime_state['parameters']['ピッチ'], live.pitch)
        self.assertEqual(w.runtime_state['index_path'], live.index_path)
        c.preload.assert_not_called()
        c.start.assert_not_called()
        c.update.assert_called_once()

    def test_live_id_wins_over_stale_confirmation_on_shared_model(self):
        w = self.w
        c = w.backend_controller
        common = self.fixture.root / 'shared.pth'
        common.touch()
        for preset in w.presets:
            preset['model_path'] = str(common)
        w.select_preset('b')
        c.engine.settings = RealtimeSettings.from_state(w._collect_runtime_state())
        w.select_preset('a')
        c.is_running = True
        w._confirmed_preset_id = 'a'
        w._on_backend_error('later request failed')
        self.assertEqual(w.selected_preset_id, 'b')
        self.assertEqual(w._confirmed_preset_id, 'b')

    def test_successful_hot_switch_remains_confirmed_after_stop(self):
        w = self.w
        c = w.backend_controller
        model = self.fixture.root / 'shared.pth'
        model.touch()
        for preset in w.presets:
            preset.update(model_path=str(model), index_path='')
        c.engine.settings = RealtimeSettings.from_state(w._collect_runtime_state())
        c.is_running = True
        w._on_backend_started()
        c.update.side_effect = lambda state: setattr(c.engine, 'settings', RealtimeSettings.from_state(state))
        w.select_preset('b')
        self.assertEqual(w._confirmed_preset_id, 'b')
        c.is_running = False
        w.select_preset('a')
        w._on_backend_preload_error('preparation failed after stop')
        self.assertEqual(w.selected_preset_id, 'b')

    def test_file_import_legacy_only_applies_shared_controls_to_file_snapshot(self):
        w = self.w
        self.fixture.general_row().value_box.setValue(14)
        w.on_save_preset_clicked()
        realtime = deepcopy(w.presets[0]['settings'])
        self.assertTrue(w.enter_file_mode())
        w._file_row('ピッチ').value_box.setValue(10)
        w._file_row('音高の平滑化').value_box.setValue(2)
        w.file_noise_checks['output_noise_cancel'].setChecked(True)
        w.export_model_settings(self.path, 'a')
        document = self._read()
        self.assertEqual(document['mode'], 'file')
        self.assertEqual(document['settings']['values']['parameters']['ピッチ'], 10)
        state = factory_settings()
        state['parameters']['ピッチ'] = 5
        self.path.write_text(json.dumps(encode_transfer(state)), encoding='utf-8')
        self._accept()
        self.assertEqual(w._file_row('ピッチ').value_box.value(), 5)
        self.assertEqual(w._file_row('音高の平滑化').value_box.value(), 2)
        self.assertTrue(w.file_noise_checks['output_noise_cancel'].isChecked())
        saved = json.loads(ui.PRESETS_PATH.read_text(encoding='utf-8'))[0]
        self.assertEqual(saved['settings'], realtime)
        self.assertEqual(saved['file_settings']['values']['parameters']['ピッチ'], 5)
        self.assertTrue(w.leave_file_mode())
        self.assertEqual(self.fixture.general_row().value_box.value(), 14)
        w.select_preset('b')
        w.select_preset('a')
        self.assertEqual(self.fixture.general_row().value_box.value(), 14)

    def test_offline_roundtrip_for_other_preset_and_text_mode_isolation(self):
        w = self.w
        self.assertTrue(w.enter_file_mode())
        w._file_row('ピッチ').value_box.setValue(9)
        w.file_noise_checks['dpdfnet_enabled'].setChecked(True)
        w.export_model_settings(self.path, 'a')
        original = self._read()
        self._accept('b')
        self.assertEqual(w.selected_preset_id, 'a')
        w._file_row('ピッチ').value_box.setValue(-2)
        w.export_model_settings(self.path, 'b')
        self.assertEqual(self._read(), original)
        file_snapshot = deepcopy(w.presets[1]['file_settings'])
        self.assertTrue(w.enter_text_mode())
        with self.assertRaises(ValueError):
            w.import_model_settings(self.path, 'b')
        w._file_row('ピッチ').value_box.setValue(-4)
        w.export_model_settings(self.path, 'a')
        document = self._read()
        self.assertEqual(document['mode'], 'text')
        self.assertNotIn('dpdfnet_enabled', document['settings']['values'])
        with self.assertRaises(ValueError):
            decode_transfer(document, partial=True)
        self._accept('b')
        w.select_preset('b')
        self.assertEqual(w._file_row('ピッチ').value_box.value(), -4)
        self.assertEqual(w.presets[1]['file_settings'], file_snapshot)
        self.assertNotIn('settings', w.presets[1])

    def test_offline_import_rejects_invalid_payloads_before_saving(self):
        w = self.w
        self.assertTrue(w.enter_file_mode())
        before = ui.PRESETS_PATH.read_bytes()
        w.export_model_settings(self.path)
        valid = self._read()
        for key, value in [('parameters', {'ピッチ': 5}), ('parameters', None),
                           ('algorithm', 'fcpe'), ('output_noise_cancel', 1),
                           ('unknown', True), ('parameters', dict(valid['settings']['values']['parameters'],
                                                                   ピッチ=25))]:
            document = deepcopy(valid)
            document['settings']['values'][key] = value
            self.path.write_text(json.dumps(document), encoding='utf-8')
            with self.assertRaises(ValueError):
                w.import_model_settings(self.path)
            self.assertEqual(ui.PRESETS_PATH.read_bytes(), before)

    def test_shared_muted_output_can_be_explicitly_unmuted_from_either_popup(self):
        w = self.w
        w.show()
        self.fixture.app.processEvents()
        for mini in (False, True):
            w.audio_monitor_combo.setCurrentIndex(0)
            w.footer_monitor_volume_slider.setValue(-9)
            w.footer_monitor_volume_slider.setValue(-31)
            w.audio_monitor_combo.setCurrentIndex(1)
            w.on_output_mode_changed('monitor')
            self.assertTrue(w.runtime_state['monitor_muted'])
            self.assertFalse(w.footer_monitor_volume_slider.isEnabled())
            if mini:
                w.enter_mini_mode()
                button = w._mini_window.volume_button
                self.addCleanup(w._mini_window.hide)
            else:
                button = w.device_volume_buttons['monitor']
            button.click()
            panel = button.panel
            self.assertTrue(panel.unmute_monitor.isVisible())
            panel.unmute_monitor.click()
            self.assertFalse(panel.unmute_monitor.isVisible())
            self.assertFalse(w.runtime_state['monitor_muted'])
            self.assertEqual(w.monitor_volume_spin.value(), -9)
            self.assertFalse(panel.rows['monitor'][1].isEnabled())
            panel.hide()


if __name__ == '__main__':
    unittest.main()
