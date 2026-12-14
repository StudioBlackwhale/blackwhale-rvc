"""Fade/lookahead compatibility, persistence, live contracts, and DSP boundaries."""
from copy import deepcopy
from dataclasses import replace
import itertools
import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
from rvc_ui_layout_prototype.realtime_timing import (
    FADE_KEY as F, LOOKAHEAD_KEY as R, LEGACY_FADE_KEY as C,
    RealtimeTiming, legacy_config_parameters, migrate_timing_parameters,
    FADE_LONGER_THAN_BLOCK,
)
from model_settings import factory_settings, migrate_parameters, encode_settings, restore_settings
from settings_transfer import decode_transfer, encode_transfer
import realtime_backend as backend
import test_model_settings as fixtures


class TimingTests(unittest.TestCase):
    def test_legacy_frame_equivalence_2754_cases(self):
        count = 0
        for rate, tick, b, p in itertools.product((32000, 40000, 44100, 48000, 88200, 96000),
                                                  range(51), (.1, .5, 2), (.05, 2.5, 5)):
            values = migrate_parameters({C: tick / 100})
            t = RealtimeTiming.from_seconds(rate, b, p, values[F], values[R])
            z = rate // 100
            old_c = max(z, int(np.round(max(.01, tick / 100) * rate / z)) * z)
            old_o = min(old_c, 4 * z)
            self.assertEqual(t.total, t.past + t.block + old_c + z)
            self.assertEqual(t.overlap, old_o)
            self.assertEqual(t.return_length, (t.block + old_o + z) // z)
            for offset in (0, z // 2, z):
                self.assertEqual(t.alignment_samples(offset), old_c + z - offset)
            count += 1
        self.assertEqual(count, 2754)

    def test_requested_040_plus_160_is_legacy_200(self):
        self.assertEqual(migrate_parameters({C: .20}), {F: .04, R: .16})
        self.assertEqual(RealtimeTiming.from_seconds(48000, .5, 2.5, .04, .16).total, 154080)

    def test_independent_controls_do_not_recombine_into_capped_overlap(self):
        a = RealtimeTiming.from_seconds(48000, .1, .5, .02, .18)
        b = RealtimeTiming.from_seconds(48000, .1, .5, .04, .16)
        self.assertEqual(a.total, b.total)
        self.assertNotEqual(a.overlap, b.overlap)
        self.assertNotEqual(a.return_length, b.return_length)
        self.assertEqual(a.alignment_samples(240), b.alignment_samples(240))

    def test_all_new_ui_combinations_are_in_bounds(self):
        # Phase 2 bounds: fade 0.01-0.15 s (never longer than the block), lookahead 0-3 s,
        # with the UI maximum of 5 s extra inference time and a 2 s block.
        for rate, f, r, b in itertools.product((32000, 44100, 48000, 96000), range(1, 16),
                                               range(0, 301, 3), (.1, .15, 2)):
            if f / 100 > b:
                continue
            t = RealtimeTiming.from_seconds(rate, b, 5, f / 100, r / 100)
            self.assertLessEqual(t.overlap, t.block)
            self.assertLessEqual(t.total // t.quantum, 1024)
            self.assertEqual(t.return_length * t.quantum - t.search, t.block + t.overlap)

    def test_defaults_zero_and_conflict_policy_are_explicit(self):
        self.assertEqual(migrate_parameters({C: 0}), {F: .01, R: 0})
        self.assertEqual(migrate_parameters({C: .05}), {F: .04, R: .01})
        old = {C: .2, F: .02, R: 0}
        new = migrate_parameters(old)
        self.assertEqual(new, {F: .02, R: 0})
        self.assertEqual(migrate_parameters(new), new)
        self.assertIn(C, old)
        self.assertEqual(migrate_parameters({F: .02}), {F: .02})

    def test_invalid_or_unverified_lengths_rejected_not_silently_capped(self):
        for values in ({F: 0}, {F: .16}, {R: -.01}, {R: 3.01},
                       {F: .015}, {C: .005}, {C: -.1}, {C: .51},
                       {F: float('nan')}, {R: float('inf')}, {F: True}, {R: '0.16'}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                migrate_timing_parameters(values, strict=True)
        with self.assertRaises(ValueError):
            RealtimeTiming.from_seconds(48000, .1, 11, .04, .1)

    def test_phase2_bounds_and_fade_longer_than_block(self):
        self.assertEqual(migrate_timing_parameters({F: .15, R: 3.0}, strict=True), {F: .15, R: 3.0})
        t = RealtimeTiming.from_seconds(48000, 2, 5, .15, 3)
        self.assertEqual((t.overlap, t.lookahead), (7200, 144000))
        self.assertLessEqual(t.total // t.quantum, 1024)
        with self.assertRaises(ValueError) as caught:
            RealtimeTiming.from_seconds(48000, .1, .5, .15, 0)
        self.assertEqual(str(caught.exception), FADE_LONGER_THAN_BLOCK)
        # Legacy single values still split into at most 40 ms of overlap.
        self.assertEqual(migrate_parameters({C: .50}), {F: .04, R: .46})

    def test_legacy_config_round_trip_prefers_explicit_pair(self):
        values = legacy_config_parameters({'crossfade_length': .2})
        self.assertEqual(values, {F: .04, R: .16})
        values = legacy_config_parameters({'timing_version': 2, 'crossfade_length': .2,
                                           'fade_time': .02, 'lookahead_time': .18})
        self.assertEqual(values, {F: .02, R: .18})


class CodecTests(unittest.TestCase):
    def old_state(self, value=.2):
        state = factory_settings()
        state['parameters'].pop(F)
        state['parameters'].pop(R)
        state['parameters'][C] = value
        return state

    def test_old_preset_and_transfer_migrate_and_save_as_v2(self):
        old = {'version': 1, 'values': self.old_state()}
        restored = restore_settings(old, factory_settings())
        self.assertEqual((restored['parameters'][F], restored['parameters'][R]), (.04, .16))
        self.assertEqual(encode_settings(restored)['version'], 2)
        decoded = decode_transfer({'format': 'newrvc-model-settings', 'version': 1, 'settings': old})
        self.assertEqual(decoded['version'], 2)
        self.assertNotIn(C, decoded['values']['parameters'])
        self.assertIn(C, old['values']['parameters'])
        self.assertEqual(restore_settings(encode_settings(restored), factory_settings()), restored)

    def test_partial_import_does_not_inject_missing_defaults(self):
        for params, expected in (({C: .2}, {F: .04, R: .16}), ({F: .02}, {F: .02}),
                                 ({R: 0}, {R: 0}), ({'ピッチ': 5}, {'ピッチ': 5})):
            doc = {'format': 'newrvc-model-settings', 'version': 1,
                   'settings': {'version': 1, 'values': {'parameters': params}}}
            self.assertEqual(decode_transfer(doc, partial=True)['values']['parameters'], expected)

    def test_strict_transfer_rejects_invalid_before_rounding(self):
        for value in (-1, .005, .51, float('nan'), '0.2', True):
            doc = {'format': 'newrvc-model-settings', 'version': 1,
                   'settings': {'version': 1, 'values': self.old_state(value)}}
            with self.subTest(value=value), self.assertRaises(ValueError):
                decode_transfer(doc)

    def test_unknown_versions_still_rejected(self):
        doc = encode_transfer(factory_settings())
        doc['settings']['version'] = 999
        with self.assertRaises(ValueError):
            decode_transfer(doc)
        self.assertEqual(restore_settings(doc['settings'], factory_settings()), factory_settings())

    def test_old_and_new_complete_backups_are_readable(self):
        from program_settings import encode_backup, decode_backup
        for version, state in ((1, self.old_state()), (2, factory_settings())):
            presets = [{'id': 'a', 'name': 'A', 'model_path': 'a.pth', 'index_path': '', 'icon_path': '',
                        'settings': {'version': version, 'values': state}}]
            saved, ui = decode_backup(encode_backup(presets, state))
            restored = restore_settings(saved[0]['settings'], factory_settings())
            normalized = migrate_parameters(ui['parameters'])
            self.assertEqual(restored['parameters'][F], normalized[F])
            self.assertEqual(restored['parameters'][R], normalized[R])


class UiTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.w = self.fixture.window
        # These tests exercise the independent controls; integrated-mode defaults
        # and conversion are covered separately by test_integrated_fade.
        self.w.integrated_fade_check.setChecked(True)

    def rows(self):
        return {r.title: r for r in self.w._model_slider_rows()}

    def test_initial_defaults_and_one_tick_restores_are_not_swallowed(self):
        rows = self.rows()
        self.assertEqual((rows[F].value_box.value(), rows[R].value_box.value()), (.04, .01))
        for fade, lookahead in ((.03, 0), (.04, .01), (.03, .02), (.02, .01)):
            rows[F].set_value(fade)
            rows[R].set_value(lookahead)
            self.assertEqual((rows[F].value_box.value(), rows[R].value_box.value()), (fade, lookahead))

    def test_old_selected_model_is_migrated_and_new_pair_survives_relaunch(self):
        self.w.presets[0]['settings'] = {'version': 1, 'values': {'parameters': {C: .2}}}
        self.w.on_restore_settings_clicked()
        rows = self.rows()
        self.assertFalse(self.w.integrated_fade_check.isChecked())
        self.assertEqual(rows[F].value_box.value(), .20)
        self.assertEqual(self.w._collect_runtime_state()['parameters'][F], .04)
        self.w.integrated_fade_check.setChecked(True)
        self.assertEqual(rows[F].value_box.value(), .04)
        self.assertEqual(rows[R].value_box.value(), .16)
        rows[F].set_value(.02)
        rows[R].set_value(.18)
        self.w.on_save_preset_clicked()
        other = self.fixture.create_window()
        self.assertEqual((other._collect_runtime_state()['parameters'][F],
                          other._collect_runtime_state()['parameters'][R]), (.02, .18))
        self.assertEqual(other.presets[0]['settings']['version'], 2)
        self.assertNotIn(C, other.presets[0]['settings']['values']['parameters'])

    def test_partial_import_preserves_other_timing_value(self):
        rows = self.rows()
        rows[R].set_value(.16)
        doc = {'format': 'newrvc-model-settings', 'version': 1,
               'settings': {'version': 2, 'values': {'parameters': {F: .02}}}}
        path = self.fixture.root / 'partial.json'
        path.write_text(json.dumps(doc), encoding='utf-8')
        with patch('main_window.AppMessageDialog') as dialog:
            dialog.return_value.exec.return_value = True
            self.assertTrue(self.w.import_model_settings(path))
        self.assertEqual((rows[F].value_box.value(), rows[R].value_box.value()), (.02, .16))

    def test_reset_restores_legacy_default_equivalent(self):
        self.rows()[F].set_value(.02)
        self.rows()[R].set_value(.3)
        self.w.on_reset_clicked()
        self.assertFalse(self.w.integrated_fade_check.isChecked())
        state = self.w._collect_runtime_state()['parameters']
        self.assertEqual((state[F], state[R]), (.04, .16))
        self.assertEqual(self.rows()[F].value_box.value(), .20)

    def test_whole_backup_migrates_before_default_values_can_mask_legacy_fade(self):
        from program_settings import encode_backup
        state = self.w._collect_runtime_state()
        state['parameters'].pop(F)
        state['parameters'].pop(R)
        state['parameters'][C] = .20
        path = self.fixture.root / 'old-backup.json'
        path.write_text(json.dumps(encode_backup(self.w.presets, state)), encoding='utf-8')
        with patch('program_actions.AppMessageDialog') as dialog:
            dialog.return_value.exec.return_value = 1
            self.assertTrue(self.w.restore_all_settings(path))
        self.assertEqual((self.rows()[F].value_box.value(), self.rows()[R].value_box.value()), (.04, .16))
        self.assertTrue(self.w._save_ui_state())
        other = self.fixture.create_window()
        self.assertEqual(other._collect_runtime_state()['parameters'][R], .16)

    def test_actual_prepare_builds_new_shapes_and_resets_histories(self):
        import torch
        model = self.fixture.root / 'model.pth'
        model.touch()
        state = dict(self.w._collect_runtime_state(), model_path=str(model), audio_input='Mic', audio_output='Out')
        state['parameters'] = {F: .04, R: .16}
        settings = backend.RealtimeSettings.from_state(state)
        e = backend.HeadlessRealtimeEngine()
        e.config = SimpleNamespace(device='cpu')
        e._select_stream_samplerate = lambda _: 48000
        e.get_device_channels = lambda: 2
        e._build_adaptive_f0_runtime = lambda _: None
        e._initialize_input_enhancer = lambda _: None
        fake_model = SimpleNamespace(tgt_sr=48000)
        resampler = MagicMock()
        with patch.multiple(backend, torch=torch, np=np,
                            tat=SimpleNamespace(Resample=resampler),
                            rvc_for_realtime=SimpleNamespace(RVC=lambda *a, **kw: fake_model)):
            self.assertTrue(e._start_vc(settings, start_stream=False))
            self.assertEqual((e.sola_buffer_frame, e.lookahead_frame, e.context_tail_frame), (1920, 7680, 9600))
            self.assertEqual(e.return_length, 55)
            self.assertEqual(e.input_wav.numel(), 154080)
            self.assertEqual(e.input_wav_res.numel(), 51360)
            e.input_wav.fill_(1)
            e.sola_buffer.fill_(1)
            new = replace(settings, fade_time=.02, lookahead_time=.18)
            self.assertTrue(e._start_vc(new, start_stream=False))
            self.assertEqual(e.sola_buffer_frame, 960)
            self.assertEqual(e.return_length, 53)
            self.assertEqual(e.input_wav.numel(), 154080)
            self.assertEqual(e.input_wav.count_nonzero().item(), 0)
            self.assertEqual(e.sola_buffer.count_nonzero().item(), 0)
            self.assertEqual(e.output_buffer.count_nonzero().item(), 0)
            self.assertEqual(e._prepared_signature, backend._settings_signature(new))

    def test_card_geometry_and_all_languages(self):
        from ui_i18n import set_language, tr
        from theme_manager import set_dark
        from main_window import PARAMETER_TOOLTIPS
        self.addCleanup(set_dark, False)
        self.addCleanup(set_language, 'ja_JP')
        self.w.show()
        self.w.resize(1020, 820)
        for index, lang in enumerate(('ja_JP', 'ko_KR', 'en_US', 'zh_CN', 'zh_TW')):
            self.w.language_combo.setCurrentIndex(index)
            for dark in (False, True):
                set_dark(dark)
                self.fixture.app.processEvents()
                rows = self.rows()
                card = self.w.performance_card_frame
                for row in (rows[F], rows[R], rows['追加推論時間']):
                    self.assertTrue(card.rect().contains(row.geometry()))
                    if row.title_label.wordWrap():
                        self.assertLessEqual(row.title_label.heightForWidth(row.title_label.width()),
                                             row.title_label.height())
                    else:
                        self.assertLessEqual(row.title_label.fontMetrics().horizontalAdvance(row.title_label.text()),
                                             row.title_label.width())
                for key in (F, R, '追加推論時間', '追加コンテキスト'):
                    if lang != 'ja_JP':
                        self.assertNotEqual(tr(PARAMETER_TOOLTIPS[key]), PARAMETER_TOOLTIPS[key])
                self.assertEqual((rows[F].minimum, rows[F].maximum), (.01, .15))
                self.assertEqual((rows[R].minimum, rows[R].maximum), (0, 3))
                if lang in ('ko_KR', 'en_US'):
                    output = Path(os.environ['TEMP']).parent / 'previews'
                    output.mkdir(exist_ok=True)
                    self.w.grab().save(str(output / f'fade-split-{lang}-{dark}.png'))

    def test_backend_roundtrip_and_restart_even_with_same_total(self):
        model = self.fixture.root / 'model.pth'
        model.touch()
        state = dict(self.w._collect_runtime_state(), model_path=str(model), audio_input='Mic', audio_output='Out')
        state['parameters'] = {C: .2}
        old = backend.RealtimeSettings.from_state(state)
        self.assertEqual((old.fade_time, old.lookahead_time), (.04, .16))
        new = replace(old, fade_time=.02, lookahead_time=.18)
        self.assertTrue(backend._settings_need_restart(old, new))
        self.assertNotEqual(backend._settings_signature(old), backend._settings_signature(new))
        roundtrip = backend.RealtimeSettings.from_state(backend._settings_to_state(new))
        self.assertEqual((roundtrip.fade_time, roundtrip.lookahead_time), (.02, .18))
        for field in ('fade_time', 'lookahead_time'):
            self.assertIn(field, backend.STRUCTURAL_SETTING_FIELDS)
            self.assertIn(field, backend.PREPARED_SETTING_FIELDS)


class DspTests(unittest.TestCase):
    """Real CPU DSP / mock model, comparing legacy vs split array construction."""
    def build(self, legacy, value, pv, rms, denoise, function):
        import torch
        values = migrate_parameters({C: value})
        t = RealtimeTiming.from_seconds(8000, .1, .05, values[F], values[R])
        e = backend.HeadlessRealtimeEngine()
        e.settings = SimpleNamespace(threhold=-60, rms_mix_rate=rms, use_pv=pv, f0method='rmvpe')
        e.function = function
        e.samplerate = 8000
        e.zc = 80
        e.block_frame = t.block
        e.block_frame_16k = 160 * t.block // t.quantum
        e.extra_frame = t.past
        old_c = max(80, int(np.round(max(.01, value) * 100)) * 80)
        e.context_tail_frame = old_c if legacy else t.tail
        e.sola_buffer_frame = min(old_c, 320) if legacy else t.overlap
        e.sola_search_frame = 80
        e.channels = 2
        e.config = SimpleNamespace(device='cpu')
        total = e.extra_frame + old_c + 80 + e.block_frame if legacy else t.total
        e.input_wav = torch.zeros(total)
        e.input_wav_res = torch.zeros(160 * total // 80)
        e.rms_buffer = np.zeros(320, dtype=np.float32)
        e.sola_buffer = torch.zeros(e.sola_buffer_frame)
        e.sola_den_kernel = torch.ones(1, 1, e.sola_buffer_frame)
        e.fade_in_window = torch.sin(.5 * np.pi * torch.linspace(0, 1, e.sola_buffer_frame)) ** 2
        e.fade_out_window = 1 - e.fade_in_window
        e.output_buffer = e.input_wav.clone()
        e.output_denoiser = (lambda audio, history: audio * (.9 + history.square().mean() * .01)) if denoise else None
        e.resampler = object()
        e.resampler2 = None
        e.skip_head = e.extra_frame // 80
        e.return_length = (e.block_frame + e.sola_buffer_frame + 80) // 80 if legacy else t.return_length
        e.rvc = SimpleNamespace(infer=lambda *args: e.input_wav[e.extra_frame:e.extra_frame + e.return_length * 80].clone() * .7)
        e._run_resampler = lambda _, __, audio: torch.repeat_interleave(audio, 2)
        return e

    def test_legacy_and_split_dsp_match_over_multiple_blocks(self):
        import torch
        import torch.nn.functional as functional
        torch.set_num_threads(2)
        generator = np.random.default_rng(77)
        blocks = [generator.normal(0, .1, (800,)).astype(np.float32) for _ in range(4)]
        for value, pv, rms, denoise, function in itertools.product((0, .02, .04, .05, .2, .5),
                                                                 (False, True), (1, .35), (False, True), ('vc', 'im')):
            with self.subTest(value=value, pv=pv, rms=rms, denoise=denoise, function=function):
                old = self.build(True, value, pv, rms, denoise, function)
                new = self.build(False, value, pv, rms, denoise, function)
                with patch.multiple(backend, torch=torch, F=functional, np=np), patch.object(backend.sys, 'platform', 'win32'):
                    for block in blocks:
                        expected = old._process_rvc_block(block.copy(), old.settings)
                        actual = new._process_rvc_block(block.copy(), new.settings)
                        np.testing.assert_array_equal(actual, expected)
                        self.assertEqual(old._sola_offset, new._sola_offset)
                        torch.testing.assert_close(new.output_buffer, old.output_buffer, rtol=0, atol=0)
