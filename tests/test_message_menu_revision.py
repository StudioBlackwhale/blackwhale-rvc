import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from PySide6.QtGui import QFontMetricsF
from PySide6.QtWidgets import QLabel, QPushButton
import test_model_settings as fixtures
from ui_i18n import LOCALE_ROOT, SUPPORTED_LANGUAGES, set_language, tr, wrapped_text_lines, retranslate_tree
from widgets import AppMessageDialog


PASSTHROUGH = '変換されていない実際の声がそのまま出力されます。パススルーをオンにしますか？'


class MessageMenuTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.w, self.app = self.fixture.window, self.fixture.app
        self.folder = Path(os.environ['RVC_TEST_PREVIEW_DIR'])
        self.folder.mkdir(parents=True, exist_ok=True)

    def test_menu_groups_labels_and_callbacks_target_clicked_model(self):
        set_language('ko_KR')
        names = ('on_export_settings_clicked', 'on_import_settings_clicked', 'open_hotkey_dialog',
                 'open_block_recommendation', 'open_edit_model_dialog', 'duplicate_model', 'hide_model',
                 'delete_selected_preset')
        mocks = []
        for name in names:
            replacement = patch.object(self.w, name)
            mocks.append(replacement.start())
            self.addCleanup(replacement.stop)
        menu = self.w.create_model_menu('b')
        self.addCleanup(menu.deleteLater)
        expected = ['설정 내보내기', '설정 불러오기', None, '전환 단축키 설정', '샘플링 길이 추천', None,
                    '편집', '복제', '숨기기', '삭제']
        self.assertEqual([None if a.isSeparator() else a.text() for a in menu.actions()], expected)
        for action, callback in zip((a for a in menu.actions() if not a.isSeparator()), mocks):
            action.trigger()
            callback.assert_called_once_with('b')
        self.assertEqual(self.w.selected_preset_id, 'a')
        menu.grab().save(str(self.folder / 'model-menu.png'))

    def test_file_parameter_labels_keep_internal_keys_and_values(self):
        self.w.on_language_changed(1, persist=False)
        self.w.enter_file_mode()
        for key, expected in (('子音・息の保護', '발음 보호'), ('音高の平滑化', '피치 평활화')):
            row = self.w._file_row(key)
            self.assertIsNotNone(row)
            self.assertIn(expected, [label.text() for label in row.findChildren(QLabel)])

    def test_dialog_wrapping_and_height_in_all_languages(self):
        for language in SUPPORTED_LANGUAGES:
            set_language(language)
            for long in (False, True):
                source = PASSTHROUGH if not long else (PASSTHROUGH + '\n') * 6 + 'S:/' + 'recording_' * 18
                dialog = AppMessageDialog('パススルー', source, self.w, confirm=True)
                self.addCleanup(dialog.deleteLater)
                dialog.show()
                self.app.processEvents()
                body = dialog.findChild(QLabel, 'MessageBody')
                self.assertFalse(body.wordWrap())
                self.assertGreaterEqual(body.height(), body.sizeHint().height())
                for line in body.text().splitlines():
                    self.assertLessEqual(QFontMetricsF(body.font()).horizontalAdvance(line), body.width() + 1)
                buttons = dialog.findChildren(QPushButton)
                self.assertLess(body.geometry().bottom(), min(b.y() for b in buttons))
                if language == 'ko_KR' and not long:
                    self.assertEqual(body.text(), tr(PASSTHROUGH))
                    dialog.grab().save(str(self.folder / 'passthrough.png'))
                if long:
                    self.assertGreater(dialog.height(), 230)
                retranslate_tree(dialog)
                self.assertEqual(body.text(), '\n'.join(wrapped_text_lines(tr(source), body.font(), 364)))
                dialog.hide()

    def test_korean_catalog_paragraphs_preserve_words(self):
        catalog = json.loads((LOCALE_ROOT / 'ko_KR.json').read_text(encoding='utf-8'))['desktop']
        font = self.w.font()
        metrics = QFontMetricsF(font)
        for source, text in catalog.items():
            if len(text) < 35 or '<' in text:
                continue
            for paragraph in text.split('\n'):
                if not paragraph or any(metrics.horizontalAdvance(word) > 364 for word in paragraph.split()):
                    continue
                with self.subTest(source=source):
                    lines = wrapped_text_lines(paragraph, font, 364)
                    self.assertEqual(' '.join(lines), ' '.join(paragraph.split()))

    def test_confirmation_buttons_and_escape_keep_semantics(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        dialog = AppMessageDialog('パススルー', PASSTHROUGH, self.w, confirm=True)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.app.processEvents()
        QTest.keyClick(dialog, Qt.Key_Escape)
        self.assertEqual(dialog.result(), 0)
        dialog.show()
        next(b for b in dialog.findChildren(QPushButton) if b.text() == 'OK').click()
        self.assertEqual(dialog.result(), 1)
