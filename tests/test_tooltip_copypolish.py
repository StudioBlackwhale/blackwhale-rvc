import unittest

from main_window import PARAMETER_TOOLTIPS
from fade_modes import INTEGRATED_HINT, SEPARATE_HINT
from ui_i18n import SUPPORTED_LANGUAGES, set_language, tr


class TooltipCopyPolishTests(unittest.TestCase):
    def tearDown(self):
        set_language('ja_JP')

    def test_korean_wording_and_paragraph_order(self):
        set_language('ko_KR')
        tip = tr(PARAMETER_TOOLTIPS['サンプリング長さ'])
        self.assertEqual(tip.split('\n'), [
            '한 번에 처리하는 오디오 길이(초)입니다. 길수록 처리에 여유가 생기지만 지연이 늘어납니다.',
            '모델을 우클릭하고 ‘샘플링 길이 추천’을 선택하면 적정값을 측정할 수 있습니다.',
        ])
        self.assertIn('기본 설정을 유지', tr(INTEGRATED_HINT))
        self.assertIn('0.04초', tr(INTEGRATED_HINT))
        self.assertIn('0.15초', tr(SEPARATE_HINT))
        self.assertIn('소리 겹침과 지연', tr(SEPARATE_HINT))

    def test_sampling_advice_names_actual_menu_action_in_all_languages(self):
        for language in SUPPORTED_LANGUAGES:
            with self.subTest(language=language):
                set_language(language)
                description, action = tr(PARAMETER_TOOLTIPS['サンプリング長さ']).split('\n')
                self.assertTrue(description.strip())
                self.assertIn(tr('サンプリング長さの推奨'), action)
                self.assertNotIn('Chunk(', action)
