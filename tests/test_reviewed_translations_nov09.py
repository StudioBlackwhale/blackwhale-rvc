"""Reviewed tooltip translations are complete, live, and presentation-only."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

import test_model_settings as fixtures
from fade_modes import INTEGRATED_FADE_TIP, SEPARATE_HINT
from main_window import PARAMETER_TOOLTIPS
from program_settings import ProgramSettingsDialog
from model_management import SnapshotEditor
from PySide6.QtWidgets import QWidget
from ui_i18n import (PARAMETER_ALIASES, SUPPORTED_LANGUAGES, set_language,
                     tr, with_parameter_aliases, retranslate_tree)


class ReviewedTranslationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ModelSettingsUiTests.setUpClass()

    def tearDown(self):
        set_language('ja_JP')

    def test_every_reviewed_japanese_help_override_has_other_locale_entries(self):
        root = Path(__file__).resolve().parents[1] / 'i18n/locale'
        data = json.loads((root / 'ja_JP.json').read_text(encoding='utf-8'))
        overrides = data['desktop_tooltips']
        self.assertEqual(len(overrides), 74)
        for language in SUPPORTED_LANGUAGES:
            set_language(language)
            catalog = json.loads((root / (language + '.json')).read_text(encoding='utf-8'))['desktop']
            for source, japanese in overrides.items():
                if language == 'ja_JP':
                    self.assertEqual(tr(source), japanese.replace('サンプリング長さ', 'サンプリング長'))
                else:
                    self.assertIn(source, catalog)
                    self.assertTrue(catalog[source].strip())
                    self.assertEqual(tr(source), catalog[source])
                    if language != 'ko_KR':
                        self.assertNotRegex(tr(source), '[가-힣]')

    def test_reviewed_limits_warnings_and_aliases_translate_in_each_language(self):
        integrated = with_parameter_aliases({'フェード長': INTEGRATED_FADE_TIP})['フェード長']
        for language in SUPPORTED_LANGUAGES:
            set_language(language)
            decimal = ',' if language in ('es_ES', 'pt_BR', 'ru_RU', 'fr_FR', 'de_DE') else '.'
            self.assertIn(f'0{decimal}50', tr(integrated))
            self.assertIn(f'0{decimal}04', tr(integrated))
            self.assertIn(f'0{decimal}15', tr(SEPARATE_HINT))
            self.assertIn('Chunk', tr(PARAMETER_ALIASES['サンプリング長さ']))
            self.assertIn('+12', tr(PARAMETER_TOOLTIPS['ピッチ']))
            self.assertIn('DPDFNet', tr('RVC変換前のマイク入力をAIでノイズ除去します。\nノイズゲート・出力ノイズ除去とは別の機能です。それぞれ個別に有効・無効を切り替えます。'))

    def test_only_future_numeric_hint_describes_waiting_for_future_audio(self):
        terms = {'ja_JP': '待つ', 'ko_KR': '기다려야', 'en_US': 'Waiting',
                 'zh_CN': '等待', 'zh_TW': '等待', 'es_ES': 'espera', 'pt_BR': 'espera',
                 'ru_RU': 'ожидания', 'fr_FR': 'attente', 'de_DE': 'Wartezeit'}
        for language in SUPPORTED_LANGUAGES:
            set_language(language)
            past = tr('指定した秒数分の過去の音声を変換時に参照します。')
            future = tr('指定した秒数分の未来の音声を変換時に参照します。')
            self.assertNotIn(terms[language], past)
            self.assertIn(terms[language], future)

    def test_japanese_caption_path_remains_unchanged_outside_reviewed_help(self):
        set_language('ja_JP')
        for caption in ('設定', '保存', 'ファイル追加', 'ビデオフォーマット', 'オーディオフォーマット'):
            self.assertEqual(tr(caption), caption)
        self.assertEqual(tr('サンプリング長さ'), 'サンプリング長')

    def test_language_switch_updates_real_controls_without_audio_or_value_changes(self):
        fixture = fixtures.ModelSettingsUiTests()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        w = fixture.window
        w.enter_file_mode()
        self.addCleanup(w.shutdown_file_conversion)
        dialog = ProgramSettingsDialog(w)
        self.addCleanup(dialog.deleteLater)
        before = deepcopy(w._slider_values())
        presets = deepcopy(w.presets)
        backend = w.backend_controller
        backend.reset_mock()
        for index, language in enumerate(SUPPORTED_LANGUAGES):
            w.on_language_changed(index, persist=False)
            retranslate_tree(dialog)
            self.assertEqual(w.file_add_button.text(), tr('ファイル追加'))
            self.assertEqual(w.file_add_button.toolTip(), tr('ファイルを追加します。'))
            self.assertEqual(w.audio_monitor_combo.toolTip(), tr('ヘッドホンを使用してください。スピーカーやループバック入力はハウリングの原因になります。'))
            self.assertEqual(dialog.startup_file_radio.toolTip(), tr('起動時にファイル変換モードを開きます。'))
            self.assertEqual(dialog.low_latency_monitor_check.toolTip(), tr(
                '追加遅延と同期処理を使わず、変換後すぐに再生します。音が途切れたり、遅れが残る場合があります。'))
            self.assertEqual(dialog.monitor_delay_spin.toolTip(), tr('メイン出力の再生予定時刻に加える時間です。出力時刻が不明な場合は最初の音声が基準です。モニタ機器が通知しない遅延は補正できません。値が小さすぎると音が途切れることがあります。'))
            self.assertEqual(dialog.monitor_delay_spin.accessibleName(), tr('モニタの追加遅延'))
            self.assertNotEqual(dialog.startup_file_radio.toolTip(), dialog.startup_realtime_radio.toolTip())
            self.assertEqual(before, w._slider_values())
            self.assertEqual(presets, w.presets)
        backend.start.assert_not_called()
        backend.update.assert_not_called()

    def test_open_submenus_do_not_keep_tooltips_from_the_previous_language(self):
        fixture = fixtures.ModelSettingsUiTests()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        w = fixture.window
        settings = ProgramSettingsDialog(w)
        editor = SnapshotEditor(w.presets[0], 'settings', w)
        self.addCleanup(settings.deleteLater)
        self.addCleanup(editor.deleteLater)
        root = Path(__file__).resolve().parents[1] / 'i18n/locale'
        overrides = json.loads((root / 'ja_JP.json').read_text(encoding='utf-8'))['desktop_tooltips']
        inverse = {text: source for source, text in overrides.items()}
        tracked = []
        for widget in w.findChildren(QWidget):
            source = inverse.get(widget.toolTip())
            if source:
                tracked.append((widget, source))
        self.assertGreater(len(tracked), 30)
        for index in (*range(1, len(SUPPORTED_LANGUAGES)), 0):
            w.on_language_changed(index, persist=False)
            for widget, source in tracked:
                with self.subTest(language=SUPPORTED_LANGUAGES[index], widget=widget.objectName(), source=source):
                    self.assertEqual(widget.toolTip(), tr(source))
