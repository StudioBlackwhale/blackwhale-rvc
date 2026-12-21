import unittest

import test_model_settings as fixtures
from fade_modes import INTEGRATED_HINT, MODE_KEY
from model_management import SnapshotEditor
from realtime_timing import FADE_KEY, LOOKAHEAD_KEY
from ui_i18n import SUPPORTED_LANGUAGES, set_language, tr


class FadeBetaUiTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.w = self.fixture.window

    def test_unchecked_factory_is_integrated_and_checked_means_separate(self):
        c = self.w.fade_controls
        self.assertFalse(c.toggle.isChecked())
        self.assertTrue(c.integrated)
        before = c.parameters()
        c.toggle.setChecked(True)
        self.assertFalse(c.integrated)
        self.assertFalse(c.future.isHidden())
        self.assertEqual(c.fade.maximum, .15)
        self.assertEqual(c.parameters(), before)
        self.assertFalse(c.memory()['integrated'])
        c.toggle.setChecked(False)
        self.assertTrue(c.integrated)
        self.assertTrue(c.future.isHidden())
        self.assertEqual(c.fade.maximum, .5)
        self.assertEqual(c.parameters(), before)

    def test_existing_saved_mode_and_timing_restore_without_inverting_audio(self):
        c = self.w.fade_controls
        c.load({'parameters': {FADE_KEY: .12, LOOKAHEAD_KEY: .18}})
        self.assertTrue(c.toggle.isChecked())
        self.assertFalse(c.integrated)
        self.assertEqual(c.parameters(), {FADE_KEY: .12, LOOKAHEAD_KEY: .18})
        saved = dict(parameters=c.parameters(), **{MODE_KEY: c.memory()})
        c.toggle.setChecked(False)
        c.load(saved)
        self.assertTrue(c.toggle.isChecked())
        self.assertEqual(c.parameters(), saved['parameters'])

    def test_new_label_and_warning_in_main_and_editor_for_every_language(self):
        warning = {'ja_JP': '既定の設定', 'ko_KR': '기본 설정을 유지', 'en_US': 'default settings',
                   'zh_CN': '默认设置', 'zh_TW': '預設設定',
                   'es_ES': 'ajustes predeterminados', 'pt_BR': 'configurações padrão',
                   'ru_RU': 'настройки по умолчанию', 'fr_FR': 'réglages par défaut',
                   'de_DE': 'Standardeinstellungen'}
        for index, language in enumerate(SUPPORTED_LANGUAGES):
            self.w.on_language_changed(index, persist=False)
            editor = SnapshotEditor(self.w.presets[0], 'settings', self.w)
            self.addCleanup(editor.deleteLater)
            for c in (self.w.fade_controls, editor.pages['settings'].fade_controls):
                self.assertEqual(c.toggle.text(), tr('フェード分離(BETA)'))
                c.toggle.setChecked(False)
                self.assertIn(warning[language], c.toggle.toolTip())
                self.assertEqual(c.toggle.toolTip(), tr(INTEGRATED_HINT))
                c.toggle.setChecked(True)
                tip = c.fade.toolTip()
                comma = language in ('es_ES', 'pt_BR', 'ru_RU', 'fr_FR', 'de_DE')
                self.assertIn('0,04' if comma else '0.04', tip)
                self.assertNotIn('フェードイン/フェードアウト長', tip)
                if language == 'ko_KR':
                    self.assertIn('0.04초 이상', tip)
                    self.assertIn('소리가 겹쳐', tip)
                    self.assertIn('충분한 검증', tip)
                c.toggle.setChecked(False)
