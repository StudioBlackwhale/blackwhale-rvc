import json
import os
import re
from pathlib import Path
import string
import unittest
from unittest.mock import patch
from PySide6.QtGui import QFont, QFontDatabase, QRawFont
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QLabel
import test_model_settings as fixtures
import main_window, ui_i18n
from program_settings import ProgramSettingsDialog
from typography import configure_platform, tune_font


class CjkTypographyTests(unittest.TestCase):
    def setUp(self):
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(ui_i18n.set_language, 'ja_JP')
        self.window, self.app = self.fixture.window, self.fixture.app

    def test_catalogs_complete_and_placeholders_match(self):
        root = ui_i18n.LOCALE_ROOT
        reference = json.loads((root/'ko_KR.json').read_text(encoding='utf-8'))['desktop']
        fields = lambda t: sorted(n for _,n,_,_ in string.Formatter().parse(t) if n is not None)
        for locale in ui_i18n.SUPPORTED_LANGUAGES:
            if locale == 'ja_JP':  # The source language uses literal keys and selected help overrides.
                continue
            data = json.loads((root/(locale+'.json')).read_text(encoding='utf-8'))['desktop']
            self.assertEqual(set(reference), set(data))
            for key,value in data.items():
                self.assertTrue(value)
                self.assertEqual(fields(key),fields(value),key)
                self.assertEqual(key.endswith(': '),value.endswith(': '),key)

    def test_bundled_fonts_cover_entire_chinese_catalog(self):
        for locale,family in [('zh_CN','Source Han Sans CN'),('zh_TW','Source Han Sans TW')]:
            ui_i18n.set_language(locale)
            self.assertEqual(ui_i18n.font_family(),family)
            font=QFont(family); font.setPixelSize(13)
            raw=QRawFont.fromFont(font)
            self.assertEqual(raw.familyName(),family)
            data=json.loads((ui_i18n.LOCALE_ROOT/(locale+'.json')).read_text(encoding='utf-8'))['desktop']
            japanese=QFont(ui_i18n.FONT_FAMILY_JA); japanese.setPixelSize(13)
            japanese_raw=QRawFont.fromFont(japanese)
            for value in data.values():
                # Traditional Chinese tooltips set quoted Japanese terms in the Japanese font.
                quoted=''.join(ui_i18n.japanese_term_quotes(value)) if locale=='zh_TW' else ''
                rest=ui_i18n.JAPANESE_TERM_QUOTE.sub('', value) if locale=='zh_TW' else value
                for char in set(rest):
                    if ord(char) >= 0x2e80:
                        self.assertTrue(raw.supportsCharacter(ord(char)),(locale,char))
                for char in set(quoted):
                    if ord(char) >= 0x2e80:
                        self.assertTrue(japanese_raw.supportsCharacter(ord(char)),(locale,'quoted',char))

    def test_traditional_chinese_tooltips_set_japanese_terms_in_japanese_font(self):
        ui_i18n.set_language('zh_TW')
        font=QFont(ui_i18n.font_family()); font.setPixelSize(12)
        opening='<span style="font-family:\'%s\'">' % ui_i18n.FONT_FAMILY_JA
        data=json.loads((ui_i18n.LOCALE_ROOT/'zh_TW.json').read_text(encoding='utf-8'))['desktop']
        quoted=[value for value in data.values() if ui_i18n.japanese_term_quotes(value)]
        self.assertTrue(quoted)
        for value in quoted:
            html=ui_i18n.wrapped_tooltip(value, font, 160)  # narrow: quotes get split over lines
            spans=re.findall(re.escape(opening) + '(.*?)</span>', html)
            # Exactly the Japanese-term quotes are in the Japanese font, even when split.
            # (A space the wrapper broke the line at is not part of either line.)
            self.assertEqual(''.join(spans).replace(' ', ''),
                             ''.join(ui_i18n.japanese_term_quotes(value)).replace(' ', ''), value)
        plain=ui_i18n.wrapped_tooltip('其他「一般」與「{name}」', font)
        self.assertNotIn('<span', plain)  # Chinese UI names keep the Traditional Chinese font
        ui_i18n.set_language('zh_CN')
        self.assertNotIn('<span', ui_i18n.wrapped_tooltip(data and next(iter(quoted)), font))

    def test_preview_switches_all_languages_without_touching_audio_or_disk(self):
        self.window.on_language_changed(1)
        before=main_window.UI_STATE_PATH.read_bytes()
        dialog=ProgramSettingsDialog(self.window); self.addCleanup(dialog.deleteLater)
        controller=self.window.backend_controller; controller.reset_mock()
        self.assertEqual(ui_i18n.SUPPORTED_LANGUAGES, (
            'ja_JP', 'ko_KR', 'en_US', 'zh_CN', 'zh_TW', 'es_ES', 'pt_BR', 'ru_RU', 'fr_FR', 'de_DE',
        ))
        for i,locale in enumerate(ui_i18n.SUPPORTED_LANGUAGES):
            dialog.language_combo.setCurrentIndex(i)
            self.app.processEvents()
            self.assertEqual(ui_i18n.language,locale)
            self.assertEqual(dialog.language_combo.count(), len(ui_i18n.SUPPORTED_LANGUAGES))
            self.assertEqual(self.window.save_settings_button.font().family(),ui_i18n.font_family())
            self.assertEqual(self.app.font().hintingPreference(),QFont.PreferVerticalHinting)
        self.assertEqual(main_window.UI_STATE_PATH.read_bytes(),before)
        controller.start.assert_not_called(); controller.update.assert_not_called()
        with patch.object(dialog,'_ask_save_changes',return_value=2):
            dialog.reject()
        self.assertEqual(ui_i18n.language,'ko_KR')

    def test_save_and_restart_selection_in_every_language(self):
        for index, locale in enumerate(ui_i18n.SUPPORTED_LANGUAGES):
            dialog=ProgramSettingsDialog(self.window); self.addCleanup(dialog.deleteLater)
            dialog.language_combo.setCurrentIndex(index)
            dialog.accept()
            saved=json.loads(main_window.UI_STATE_PATH.read_text(encoding='utf-8'))
            self.assertEqual(saved['language'], locale)
            self.assertEqual(ui_i18n.set_language(saved['language']),saved['language'])

    def test_font_tuning_keeps_size_weight(self):
        font=QFont('Pretendard'); font.setPixelSize(14); font.setWeight(QFont.Medium)
        tune_font(font)
        self.assertEqual(font.pixelSize(),14); self.assertEqual(font.weight(),QFont.Medium)
        self.assertEqual(font.hintingPreference(),QFont.PreferVerticalHinting)

    def test_platform_is_app_local_and_respects_overrides(self):
        with patch.dict(os.environ,{},clear=True), patch('typography.sys.platform','win32'):
            configure_platform()
            self.assertEqual(os.environ['QT_QPA_PLATFORM'],'windows:fontengine=freetype')
        with patch.dict(os.environ,{'QT_QPA_PLATFORM':'offscreen'},clear=True):
            configure_platform()
            self.assertEqual(os.environ['QT_QPA_PLATFORM'],'offscreen')

    def test_font_license_texts_available_in_info(self):
        dialog=ProgramSettingsDialog(self.window); self.addCleanup(dialog.deleteLater)
        text=dialog.licenses_browser.toPlainText()
        for name in ('Pretendard', 'Pretendard JP', 'Source Han Sans CN', 'Source Han Sans TW'):
            self.assertIn(name,text)
        self.assertIn('SIL OPEN FONT LICENSE',text)

    def test_shortcut_placeholder_and_inner_field_fit(self):
        from PySide6.QtWidgets import QLineEdit
        dialog=ProgramSettingsDialog(self.window); self.addCleanup(dialog.deleteLater)
        dialog.tabs.setCurrentIndex(3); dialog.show()
        placeholders = {
            'ja_JP': 'キーを入力', 'ko_KR': '단축키 입력', 'en_US': 'Press shortcut',
            'zh_CN': '按下快捷键', 'zh_TW': '按下快捷鍵', 'es_ES': 'Pulsa el atajo',
            'pt_BR': 'Pressione o atalho', 'ru_RU': 'Нажмите клавиши',
            'fr_FR': 'Tapez le raccourci', 'de_DE': 'Tastenkürzel drücken',
        }
        for index, locale in enumerate(ui_i18n.SUPPORTED_LANGUAGES):
            expected = placeholders[locale]
            dialog.language_combo.setCurrentIndex(index); self.app.processEvents()
            for editor in dialog.shortcut_editors.values():
                inner=editor.findChild(QLineEdit)
                self.assertEqual(inner.placeholderText(),expected)
                self.assertLessEqual(inner.geometry().bottom(),editor.height())
        dialog._discard()

    def test_language_names_have_explicit_bundled_fonts(self):
        dialog=ProgramSettingsDialog(self.window); self.addCleanup(dialog.deleteLater)
        for combo in (self.window.language_combo,dialog.language_combo):
            for index,family in enumerate(ui_i18n.LANGUAGE_FONTS):
                font=combo.itemData(index,Qt.FontRole)
                self.assertEqual(font.family(),family)
                self.assertEqual(font.pixelSize(),13)
                raw=QRawFont.fromFont(font)
                for char in ui_i18n.LANGUAGE_NAMES[index]:
                    self.assertTrue(raw.supportsCharacter(ord(char)),(family,char))
