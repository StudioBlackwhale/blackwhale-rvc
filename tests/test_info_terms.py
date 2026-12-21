"""The About tab shows the shared terms/notice as unformatted, untranslated text."""
from pathlib import Path
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QTextBrowser
import test_model_settings as fixtures
import program_settings
from program_settings import ProgramSettingsDialog
from ui_i18n import SUPPORTED_LANGUAGES, set_language


class InfoTermsTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.window = self.fixture.window

    def dialog(self):
        dialog = ProgramSettingsDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_terms_and_notices_are_present_in_both_distribution_locations(self):
        root = Path(program_settings.__file__).resolve().parents[1]
        text = (root / 'packaging/COPYRIGHT-NOTICE.txt').read_text(encoding='utf-8-sig')
        self.assertEqual(text, (root / 'COPYRIGHT-NOTICE.txt').read_text(encoding='utf-8-sig'))
        license_text = (root / 'LICENSE').read_text(encoding='utf-8').strip()
        self.assertTrue(license_text.startswith('MIT License\n\nCopyright (c) 2026 Studio Blackwhale\n'))
        self.assertIn('sublicense, and/or sell', license_text)
        self.assertIn('THE SOFTWARE IS PROVIDED "AS IS"', license_text)
        studio, separator, third_party = text.partition('저작권 및 라이선스 안내')
        self.assertTrue(separator)
        self.assertIn(license_text, studio)
        self.assertIn('로고·캐릭터·아이콘·일러스트', studio)
        self.assertNotIn('재배포하거나 판매하여서는 아니 된다', studio)
        self.assertNotIn('All rights reserved.', studio)
        self.assertIn('つくよみちゃん公式RVCモデル', third_party)
        for required in ('이용약관', '제1조', '제7조', '저작권 및 라이선스 안내',
                         'Copyright (c) 2023 liujing04', 'SIL OPEN FONT LICENSE',
                         'LICENSE AGREEMENT FOR END-USER'):
            self.assertIn(required, text)
        self.assertNotIn('정사각형으로 잘라', text)
        self.assertNotIn('Package author metadata', text)

    def test_body_matches_the_file_and_has_one_uniform_text_format(self):
        dialog = self.dialog()
        self.assertIn('MIT-licensed code', dialog.brand_copyright.text())
        browser = dialog.licenses_browser
        self.assertIsInstance(browser, QTextBrowser)
        self.assertTrue(browser.isReadOnly())
        self.assertFalse(browser.openExternalLinks())
        self.assertEqual(browser.toPlainText(), dialog._license_texts)
        document = browser.document()
        block = document.begin()
        sizes, weights = set(), set()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                if fragment.isValid():
                    fmt = fragment.charFormat()
                    sizes.add(fmt.fontPointSize())
                    weights.add(fmt.fontWeight())
                it += 1
            block = block.next()
        self.assertEqual(len(sizes), 1)
        self.assertEqual(len(weights), 1)

    def test_heading_translates_in_all_languages_but_original_body_does_not(self):
        expected = (
            '利用規約・著作権およびライセンス',
            '이용약관·저작권 및 라이선스',
            'Terms of Use, Copyright and Licenses',
            '使用条款、版权与许可证',
            '使用條款、著作權與授權條款',
            'Condiciones de uso, derechos de autor y licencias',
            'Termos de uso, direitos autorais e licenças',
            'Условия использования, авторские права и лицензии',
            'Conditions d’utilisation, droits d’auteur et licences',
            'Nutzungsbedingungen, Urheberrecht und Lizenzen',
        )
        dialog = self.dialog()
        original = dialog.licenses_browser.toPlainText()
        controller = self.window.backend_controller
        controller.reset_mock()
        for index, language in enumerate(SUPPORTED_LANGUAGES):
            set_language(language)
            dialog._retranslate_settings()
            self.assertEqual(dialog.licenses_heading.text(), expected[index])
            self.assertEqual(dialog.licenses_browser.toPlainText(), original)
        controller.start.assert_not_called()
        controller.update.assert_not_called()

    def test_installed_layout_reads_the_root_notice_when_packaging_is_absent(self):
        root = self.fixture.root / 'installation'
        (root / 'rvc_ui_layout_prototype').mkdir(parents=True)
        notice = root / 'COPYRIGHT-NOTICE.txt'
        notice.write_text('이용약관\n\nMIT License\n<plain text>', encoding='utf-8')
        with patch.object(program_settings, '__file__', str(root / 'rvc_ui_layout_prototype/program_settings.py')):
            dialog = self.dialog()
        self.assertEqual(dialog.licenses_browser.toPlainText(), notice.read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
