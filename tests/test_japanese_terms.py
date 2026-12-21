"""Upstream Japanese glossary, localized literal glosses, and stable setting keys."""
from copy import deepcopy
import re
import unittest

from PySide6.QtGui import QFont, QFontMetricsF
import test_model_settings as fixtures
from main_window import PARAMETER_TOOLTIPS
from model_settings import snapshot
from ui_i18n import PARAMETER_ALIASES, SUPPORTED_LANGUAGES, set_language, tr, wrapped_text_lines


class JapaneseTermsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ModelSettingsUiTests.setUpClass()

    def tearDown(self):
        set_language('ja_JP')

    def test_japanese_sampling_length_is_shortened_in_all_display_contexts(self):
        set_language('ja_JP')
        for text in ('サンプリング長さ', 'サンプリング長さの推奨',
                     '現在のサンプリング長さ: {block}秒',
                     'フェード長はサンプリング長さ以下にしてください。'):
            self.assertEqual(tr(text), text.replace('サンプリング長さ', 'サンプリング長'))
        self.assertIn('サンプリング長さ', PARAMETER_TOOLTIPS)
        self.assertIn('サンプリング長さ', PARAMETER_ALIASES)

    def test_aliases_use_upstream_japanese_instead_of_english_alternatives(self):
        set_language('ja_JP')
        expected = {'アルゴリズム': 'ピッチ方式', '音色': '性別係数／声質の太さ',
                    'ピッチ': '音程設定', 'Index使用率': '検索特徴率',
                    '音量バランス': 'ラウドネス係数', 'サンプリング長さ': 'サンプル長',
                    'プロセス数': 'harvestプロセス数', 'フェード長': 'フェードイン/フェードアウト長',
                    '追加推論時間': '追加推論時間', '音高の平滑化': 'フィルター半径',
                    '子音・息の保護': '明確な子音と呼吸音を保護'}
        self.assertEqual(set(expected), set(PARAMETER_ALIASES))
        for key, label in expected.items():
            self.assertIn('「' + label + '」', tr(PARAMETER_ALIASES[key]))
            self.assertIn('他のRVCクライアント', tr(PARAMETER_ALIASES[key]))
        self.assertNotIn('他のRVCクライアント', tr(PARAMETER_TOOLTIPS['追加推論時間']))

    def test_every_other_language_retains_japanese_and_adds_literal_translation(self):
        for language in SUPPORTED_LANGUAGES[1:]:
            set_language(language)
            for source in PARAMETER_ALIASES.values():
                translated = tr(source)
                self.assertNotEqual(source, translated)
                for name in re.findall('「([^」]+)」', source):
                    self.assertIn(name + '(', translated)
                    self.assertRegex(translated, re.escape(name) + r'\([^()]+\)')
                self.assertNotRegex(translated, r'F0 method|Pitch extractor|Extra conversion size|Chunk size|Crossfade length')
            past = tr(PARAMETER_TOOLTIPS['追加推論時間'])
            self.assertNotIn('追加推論時間(', past)
        set_language('ko_KR')
        self.assertIn('検索特徴率(검색 특징 비율)', tr(PARAMETER_ALIASES['Index使用率']))
        self.assertIn('サンプル長(샘플 길이)', tr(PARAMETER_ALIASES['サンプリング長さ']))

    def test_new_tooltips_remain_bounded_in_all_languages(self):
        font = QFont('Pretendard')
        font.setPixelSize(14)
        for language in SUPPORTED_LANGUAGES:
            set_language(language)
            for source in PARAMETER_ALIASES.values():
                for line in wrapped_text_lines(tr(source), font, 320):
                    self.assertLessEqual(QFontMetricsF(font).horizontalAdvance(line), 321)

    def test_all_localized_aliases_use_generic_client_wording(self):
        from fade_modes import INTEGRATED_HINT
        for language in SUPPORTED_LANGUAGES:
            set_language(language)
            for tip in (INTEGRATED_HINT, PARAMETER_TOOLTIPS['追加推論時間']):
                self.assertNotIn('RVC', tr(tip), language)
            for source in PARAMETER_ALIASES.values():
                text = tr(source)
                self.assertIn('RVC', text, language)
                self.assertNotRegex(text, r'Retrieval-based-Voice-Conversion-WebUI|WebUI|RVC本家|RVC 본가|RVC 本家|original RVC|일본어 (?:Web)?UI|日本語(?:Web)?UI|Japanese (?:Web)?UI|日文(?:介面|界面| WebUI)')
        set_language('ko_KR')
        pitch = tr(PARAMETER_ALIASES['ピッチ'])
        self.assertIn('타 RVC 클라이언트에서는', pitch)
        self.assertIn('혹은', pitch)
        self.assertIn('표기되는 경우가 있습니다', pitch)

    def test_display_change_keeps_model_values_and_internal_keys_unchanged(self):
        fixture = fixtures.ModelSettingsUiTests()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        window = fixture.window
        before = deepcopy(snapshot(window._collect_runtime_state()))
        controller = window.backend_controller
        controller.reset_mock()
        for index, language in enumerate(SUPPORTED_LANGUAGES):
            window.on_language_changed(index, persist=False)
            self.assertEqual(snapshot(window._collect_runtime_state()), before)
            row = next(row for row in window._model_slider_rows() if row.title == 'サンプリング長さ')
            self.assertEqual(row.title_label.text(), 'サンプリング長' if language == 'ja_JP' else tr(row.title))
        controller.start.assert_not_called()
        controller.update.assert_not_called()


if __name__ == '__main__':
    unittest.main()
