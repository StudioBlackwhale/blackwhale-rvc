"""Noise help names the other two independent stages, never itself."""
import unittest

import test_model_settings as fixtures
from model_management import SnapshotEditor
from ui_i18n import SUPPORTED_LANGUAGES, set_language


class NoiseHelpTests(unittest.TestCase):
    def test_main_and_editor_name_other_noise_features_in_all_languages(self):
        expected = {
            'ko_KR': ('AI 입력 노이즈 제거·출력 노이즈 제거와는 별도의 기능입니다.',
                      '노이즈 게이트·AI 입력 노이즈 제거와는 별도의 기능입니다.'),
            'ja_JP': ('AI入力ノイズ除去・出力ノイズ除去とは別の機能です。',
                      'ノイズゲート・AI入力ノイズ除去とは別の機能です。'),
            'en_US': ('Independent of AI input noise reduction and output noise reduction.',
                      'Independent of the noise gate and AI input noise reduction.'),
            'zh_CN': ('与AI输入降噪和输出降噪相互独立。', '与噪声门和AI输入降噪相互独立。'),
            'zh_TW': ('與AI輸入降噪和輸出降噪相互獨立。', '與噪音閘和AI輸入降噪相互獨立。'),
        }
        fixture = fixtures.ModelSettingsUiTests()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        w = fixture.window
        editor = SnapshotEditor(w.presets[0], 'settings', w)
        self.addCleanup(editor.deleteLater)
        page = editor.pages['settings']
        backend = w.backend_controller
        backend.reset_mock()
        before = w._slider_values()
        for index, locale in enumerate(SUPPORTED_LANGUAGES):
            w.on_language_changed(index, persist=False)
            gate, output = expected[locale]
            self.assertEqual(w.noise_gate_row.toolTip().split('\n')[-1], gate)
            self.assertEqual(w.output_noise_check.toolTip().split('\n')[-1], output)
            self.assertEqual(page.rows['ノイズゲート'].toolTip(), w.noise_gate_row.toolTip())
            self.assertEqual(page.flags['output_noise_cancel'].toolTip(), w.output_noise_check.toolTip())
            self.assertEqual(w._slider_values(), before)
        backend.update.assert_not_called()
        backend.start.assert_not_called()
