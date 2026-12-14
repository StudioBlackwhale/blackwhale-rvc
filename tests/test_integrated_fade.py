"""Mode-local fade memories and the unchanged resolved timing contract."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint
from fade_modes import (MODE_KEY, factory_fade_modes, read_fade_modes, mode_pair,
                        switch_fade_mode, valid_fade_modes, INTEGRATED_HINT, SEPARATE_HINT)
from realtime_timing import FADE_KEY as F, LOOKAHEAD_KEY as R, LEGACY_FADE_KEY as C
from model_settings import factory_settings, encode_settings, restore_settings
from settings_transfer import encode_transfer, decode_transfer
from ui_i18n import SUPPORTED_LANGUAGES, set_language, tr
import test_model_settings as fixtures
from model_management import SnapshotEditor
from program_settings import encode_backup, decode_backup
from realtime_backend import RealtimeSettings


class FadeModeCodecTests(unittest.TestCase):
    def state(self, memory):
        state = factory_settings()
        state[MODE_KEY] = deepcopy(memory)
        state['parameters'][F], state['parameters'][R] = mode_pair(memory)
        return state

    def test_every_integrated_tick_uses_the_legacy_split(self):
        for tick in range(1, 51):
            memory = dict(factory_fade_modes(), combined=tick / 100)
            self.assertEqual(mode_pair(memory), (min(tick, 4) / 100, max(0, tick - 4) / 100))

    def test_exact_boundary_examples(self):
        for value, pair in ((.01, (.01, 0)), (.04, (.04, 0)), (.05, (.04, .01)),
                            (.20, (.04, .16)), (.50, (.04, .46))):
            self.assertEqual(mode_pair(dict(factory_fade_modes(), combined=value)), pair)

    def test_first_separate_switch_derives_once_then_remembers_each_mode(self):
        memory = dict(factory_fade_modes(), combined=.20)
        memory = switch_fade_mode(memory, False)
        self.assertEqual((memory['fade'], memory['lookahead']), (.04, .16))
        memory.update(fade=.12, lookahead=.30)
        memory = switch_fade_mode(memory, True)
        memory['combined'] = .50
        memory = switch_fade_mode(memory, False)
        self.assertEqual((memory['fade'], memory['lookahead']), (.12, .30))
        self.assertEqual(memory['combined'], .50)

    def test_legacy_pairs_convert_only_when_exactly_representable(self):
        for pair, expected in (((.04, .16), True), ((.02, 0), True),
                               ((.02, .18), False), ((.15, .16), False), ((.04, 3), False)):
            memory = read_fade_modes({'parameters': {F: pair[0], R: pair[1]}})
            self.assertEqual(memory['integrated'], expected)
            self.assertEqual(mode_pair(memory), pair)
            self.assertTrue(memory['separate_saved'])

    def test_explicit_separate_mode_does_not_reenable_itself_on_restore(self):
        memory = switch_fade_mode(factory_fade_modes(), False)
        state = self.state(memory)
        self.assertFalse(restore_settings(encode_settings(state), factory_settings())[MODE_KEY]['integrated'])

    def test_both_mode_memories_survive_model_transfer_and_backup(self):
        memory = dict(factory_fade_modes(), combined=.50, separate_saved=True, fade=.12, lookahead=.70)
        for active in (True, False):
            memory['integrated'] = active
            state = self.state(memory)
            decoded = decode_transfer(encode_transfer(state))
            self.assertEqual(restore_settings(decoded, factory_settings()), state)
            preset = dict(id='a', name='A', model_path='a.pth', settings=encode_settings(state))
            presets, ui = decode_backup(encode_backup([preset], state))
            self.assertEqual(presets[0]['settings']['values'][MODE_KEY], memory)
            self.assertEqual(ui[MODE_KEY], memory)

    def test_old_records_without_metadata_remain_readable(self):
        state = factory_settings()
        state.pop(MODE_KEY)
        for params in ({C: .20}, {F: .04, R: .16}, {F: .12, R: .16}):
            old = deepcopy(state)
            old['parameters'].pop(F)
            old['parameters'].pop(R)
            old['parameters'].update(params)
            saved = dict(version=1, values=old)
            decoded = decode_transfer(dict(format='newrvc-model-settings', version=1, settings=saved))
            restored = restore_settings(decoded, factory_settings())
            self.assertEqual(mode_pair(restored[MODE_KEY]), (restored['parameters'][F], restored['parameters'][R]))

    def test_invalid_metadata_is_rejected_on_import_but_cannot_change_audio_on_restore(self):
        for bad in (None, [], {}, dict(factory_fade_modes(), combined=.51),
                    dict(factory_fade_modes(), combined=float('nan')),
                    dict(factory_fade_modes(), integrated=1), dict(factory_fade_modes(), fade=.16)):
            self.assertFalse(valid_fade_modes(bad))
            state = factory_settings()
            state[MODE_KEY] = bad
            state['parameters'].update({F: .12, R: .18})
            restored = restore_settings(encode_settings(state), factory_settings())
            self.assertEqual(mode_pair(restored[MODE_KEY]), (.12, .18))
            with self.assertRaises(ValueError):
                decode_transfer(dict(format='newrvc-model-settings', version=1, settings=encode_settings(state)))


class FadeModeUiTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.w, self.app = self.fixture.window, self.fixture.app

    def test_ranges_visibility_and_atomic_backend_updates(self):
        controls = self.w.fade_controls
        self.assertTrue(controls.integrated)
        self.assertEqual(controls.fade.maximum, .50)
        self.assertTrue(controls.future.isHidden())
        backend = self.w.backend_controller
        backend.is_running = True
        backend.reset_mock()
        controls.fade.value_box.setValue(.50)
        self.assertEqual(backend.update.call_count, 1)
        self.assertEqual((backend.update.call_args.args[0]['parameters'][F],
                          backend.update.call_args.args[0]['parameters'][R]), (.04, .46))
        backend.reset_mock()
        self.w.integrated_fade_check.click()
        self.assertEqual(backend.update.call_count, 1)
        self.assertEqual(controls.fade.maximum, .15)
        self.assertFalse(controls.future.isHidden())
        self.assertEqual((controls.fade.value_box.value(), controls.future.value_box.value()), (.04, .46))

    def test_standby_values_are_not_changed_by_edits_to_the_other_mode(self):
        c = self.w.fade_controls
        c.fade.value_box.setValue(.20)
        self.w.integrated_fade_check.click()
        c.fade.value_box.setValue(.12)
        c.future.value_box.setValue(.33)
        self.w.integrated_fade_check.click()
        self.assertEqual(c.fade.value_box.value(), .20)
        c.fade.value_box.setValue(.50)
        self.w.integrated_fade_check.click()
        self.assertEqual((c.fade.value_box.value(), c.future.value_box.value()), (.12, .33))

    def test_two_models_save_restore_and_relaunch_both_memories(self):
        c = self.w.fade_controls
        c.fade.value_box.setValue(.20)
        self.w.integrated_fade_check.click()
        c.fade.value_box.setValue(.12)
        c.future.value_box.setValue(.33)
        self.w.on_save_preset_clicked()
        a = self.w._collect_runtime_state()[MODE_KEY]
        self.w.select_preset('b')
        c.fade.value_box.setValue(.50)
        self.w.on_save_preset_clicked()
        b = self.w._collect_runtime_state()[MODE_KEY]
        self.w.select_preset('a')
        self.assertEqual(c.memory(), a)
        self.w.select_preset('b')
        self.assertEqual(c.memory(), b)
        self.w._save_ui_state()
        other = self.fixture.create_window()
        self.assertEqual(other.fade_controls.memory(), b)
        other.select_preset('a')
        self.assertEqual(other.fade_controls.memory(), a)

    def test_saving_does_not_resend_inference_settings(self):
        backend = self.w.backend_controller
        backend.is_running = True
        self.w.fade_controls.fade.value_box.setValue(.20)
        backend.reset_mock()
        self.w.on_save_preset_clicked()
        backend.update.assert_not_called()

    def test_backend_receives_only_the_resolved_timing_pair(self):
        model = self.fixture.root / 'model.pth'
        model.touch()
        for value, expected in ((.04, (.04, 0)), (.05, (.04, .01)), (.50, (.04, .46))):
            self.w.fade_controls.fade.value_box.setValue(value)
            settings = RealtimeSettings.from_state(dict(self.w._collect_runtime_state(),
                                                        model_path=str(model), audio_input='Mic', audio_output='Out'))
            self.assertEqual((settings.fade_time, settings.lookahead_time), expected)

    def test_partial_timing_import_keeps_the_other_actual_value(self):
        c = self.w.fade_controls
        c.fade.value_box.setValue(.20)
        path = self.fixture.root / 'partial.json'
        path.write_text(json.dumps(dict(format='newrvc-model-settings', version=1,
                                       settings=dict(version=2, values=dict(parameters={F: .02})))), encoding='utf-8')
        with patch('main_window.AppMessageDialog') as dialog:
            dialog.return_value.exec.return_value = True
            self.assertTrue(self.w.import_model_settings(path))
        self.assertFalse(c.integrated)
        self.assertEqual((c.fade.value_box.value(), c.future.value_box.value()), (.02, .16))

    def test_mode_descriptions_and_fade_tooltip_update_together(self):
        set_language('ko_KR')
        self.w.integrated_fade_check.setChecked(True)
        self.assertIn('0.15', self.w.integrated_fade_check.toolTip())
        self.assertIn('충분한 검증', tr(self.w.fade_controls.fade.property('i18n_toolTip')))
        self.assertEqual(self.w.fade_controls.fade.maximum, .15)
        self.w.integrated_fade_check.setChecked(False)
        self.assertIn('0.04', self.w.integrated_fade_check.toolTip())
        self.assertIn('0.50', self.w.fade_controls.fade.toolTip())

    def test_unsaved_changes_do_not_leak_to_other_models(self):
        initial = self.w.fade_controls.memory()
        self.w.fade_controls.fade.value_box.setValue(.50)
        self.w.select_preset('b')
        self.assertEqual(self.w.fade_controls.memory(), initial)
        self.w.select_preset('a')
        self.assertEqual(self.w.fade_controls.memory(), initial)

    def test_layout_moves_exactly_one_row_and_keeps_requested_baselines(self):
        self.w.show()
        self.w.resize(1180, 960)
        self.app.processEvents()
        rows = {row.title: row for row in self.w._model_slider_rows()}
        y = lambda item: item.mapTo(self.w, QPoint(0, item.height() // 2)).y()
        self.assertEqual(y(rows['追加推論時間']), y(rows['子音・息の保護']))
        integrated_top = self.w.performance_card_frame.mapTo(self.w, QPoint()).y()
        self.w.integrated_fade_check.click()
        self.app.processEvents()
        self.assertLess(y(rows[F]), y(rows[R]))
        self.assertLess(y(rows[R]), y(self.w.vocoder_check))
        self.assertEqual(y(rows['追加推論時間']), y(rows['子音・息の保護']))
        self.assertEqual(integrated_top - self.w.performance_card_frame.mapTo(self.w, QPoint()).y(), 40)

    def test_editor_uses_the_same_memories_without_changing_live_audio(self):
        editor = SnapshotEditor(self.w.presets[0], 'settings', self.w)
        self.addCleanup(editor.deleteLater)
        page = editor.pages['settings'] if isinstance(editor.pages, dict) else editor.pages[0]
        page.fade_controls.fade.value_box.setValue(.50)
        page.integrated_fade_check.click()
        page.fade_controls.fade.value_box.setValue(.12)
        result = page.result_snapshot()['values']
        self.assertEqual(result['parameters'][F], .12)
        self.assertEqual(result[MODE_KEY]['combined'], .50)
        self.assertEqual(self.w.fade_controls.fade.value_box.value(), .05)

    def test_labels_and_both_mode_descriptions_in_all_languages(self):
        for language in SUPPORTED_LANGUAGES:
            set_language(language)
            for source in ('前の音声を参照', '後の音声を参照', '統合フェードを使用', INTEGRATED_HINT, SEPARATE_HINT):
                if language != 'ja_JP':
                    self.assertNotEqual(tr(source), source)
        set_language('ko_KR')
        self.assertEqual(tr('追加推論時間'), '이전 음성 참조')
        self.assertEqual(tr('後方文脈'), '이후 음성 참조')


if __name__ == '__main__':
    unittest.main()
