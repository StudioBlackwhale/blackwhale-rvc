import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QRawFont
from PySide6.QtTest import QTest
import test_model_settings as fixtures
from ui_i18n import set_language, font_family, tr, retranslate_tree, SUPPORTED_LANGUAGES
from program_settings import ProgramSettingsDialog


class ErrorFontRevisionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.window = self.fixture.window

    def test_shared_family_has_hangul_and_japanese_glyphs(self):
        for lang in ('ko_KR', 'en_US', 'ja_JP'):
            set_language(lang)
            self.assertEqual(font_family(), 'Pretendard JP')
            raw = QRawFont.fromFont(QFont(font_family(), 12))
            self.assertEqual(raw.familyName(), 'Pretendard JP')
            for char in '한국어설정출력更新押選直':
                self.assertTrue(raw.supportsCharacter(ord(char)), char)
        for lang, family in (('zh_CN','Source Han Sans CN'),('zh_TW','Source Han Sans TW')):
            set_language(lang)
            self.assertEqual(font_family(), family)

    def test_footer_translates_complete_error_before_summary(self):
        reason = '出力デバイスが見つかりません: Test device\nオーディオの更新ボタンを押して、デバイスを選び直してください。'
        for lang in SUPPORTED_LANGUAGES:
            self.window.on_language_changed(SUPPORTED_LANGUAGES.index(lang), persist=False)
            self.window._on_processing_status_changed('error', reason, False)
            detail = self.window.processing_detail_label
            self.assertIn(tr(reason).splitlines()[-1], detail._full_text)
            self.assertEqual(detail.toolTip(), tr(reason))
            self.assertIn('Test device', detail.toolTip())
            if lang != 'ja_JP':
                self.assertNotIn('オーディオの更新', detail._full_text)

    def test_inline_error_translates_and_retranslates_without_losing_source(self):
        set_language('ko_KR')
        dialog = ProgramSettingsDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        error = dialog.error_label
        error.resize(20,40)
        error.setText('ホットキーが重複しています。')
        self.assertEqual(error._full_text, '단축키가 중복됩니다.')
        self.assertEqual(error.textFormat(), Qt.PlainText)
        for lang in SUPPORTED_LANGUAGES:
            set_language(lang)
            retranslate_tree(dialog)
            expected = tr('ホットキーが重複しています。')
            self.assertEqual(error._full_text, expected)
            self.assertEqual(error.toolTip(), expected)
            self.assertEqual(error.accessibleName(), expected)

    def test_missing_device_label_is_distinct_from_unselected(self):
        set_language('ko_KR')
        self.assertEqual(tr('未検出: {name}').format(name='Test'), '미검출: Test')
        self.assertEqual(tr('未選択'), '선택 안 됨')

    def test_backend_popup_title_uses_source_not_translated_message(self):
        import main_window
        set_language('ko_KR')
        with patch.object(main_window.MainWindow, 'isVisible', return_value=True), \
             patch.object(main_window, 'QApplication') as app, \
             patch.object(main_window, 'AppMessageDialog') as popup:
            app.instance.return_value.platformName.return_value = 'windows'
            self.window._on_backend_error('モデルを選んでください')
            self.assertEqual(popup.call_args.args[0], 'モデル未選択')
            self.assertEqual(popup.call_args.args[1], tr('モデルを選んでください'))

    def test_extra_right_clicks_do_not_dismiss_easter_egg(self):
        dialog = ProgramSettingsDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        dialog.tabs.setCurrentIndex(5)
        dialog.show()
        self.fixture.app.processEvents()
        for _ in range(6):
            QTest.mouseClick(dialog.studio_logo, Qt.RightButton)
        overlay = dialog.easter_overlay
        self.assertTrue(overlay.isVisible())
        for _ in range(10):
            QTest.mouseClick(overlay, Qt.RightButton)
            self.assertTrue(overlay.isVisible())
        QTest.mouseDClick(overlay, Qt.RightButton)
        QTest.mouseRelease(overlay, Qt.RightButton)
        self.assertTrue(overlay.isVisible())
        QTest.mouseClick(overlay, Qt.LeftButton)
        self.assertFalse(overlay.isVisible())
        self.assertTrue(dialog.isVisible())
        overlay.reveal()
        QTest.keyClick(overlay, Qt.Key_Escape)
        self.assertFalse(overlay.isVisible())
        self.assertTrue(dialog.isVisible())
