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
        self.assertEqual(tip.split('\n\n')[0].split('\n'), [
            '한 번에 처리하는 오디오 길이(초)입니다.',
            '늘리면 추론에 여유가 생기지만 지연도 증가합니다.',
            '사용자의 컴퓨터 성능에 따라 조정하는 것이 좋습니다.',
        ])
        self.assertTrue(tr(INTEGRATED_HINT).endswith('일반적인 사용에서는 기본 설정을 유지하는 것을 권장합니다.'))
        self.assertIn('현재 상태에서의', tr(INTEGRATED_HINT))
        self.assertIn('현재 상태에서의', tr(SEPARATE_HINT))
        self.assertNotIn('특별한 목적', tr(INTEGRATED_HINT))

    def test_sampling_advice_is_present_in_all_languages(self):
        terms = {'ja_JP': 'コンピューターの性能', 'ko_KR': '컴퓨터 성능',
                 'en_US': 'computer\'s performance', 'zh_CN': '计算机性能', 'zh_TW': '電腦效能',
                 'es_ES': 'rendimiento de tu equipo', 'pt_BR': 'desempenho do computador',
                 'ru_RU': 'мощности компьютера', 'fr_FR': 'performances de votre ordinateur',
                 'de_DE': 'Leistung Ihres PCs'}
        for language in SUPPORTED_LANGUAGES:
            set_language(language)
            self.assertIn(terms[language], tr(PARAMETER_TOOLTIPS['サンプリング長さ']))
