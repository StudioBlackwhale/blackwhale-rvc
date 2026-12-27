"""Chatterbox guidance and pronunciation options, without using audio hardware."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QDialog

from tts_options import FILENAME, ReadingError, TtsOptions, TtsOptionsDialog, edit_options


class TestTtsOptions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / FILENAME

    def test_defaults_and_corrupt_preferences(self):
        self.assertEqual(TtsOptions.load(self.root), TtsOptions(.5, False))
        self.assertFalse(self.path.exists())
        for value in ('{', 'null', '{"cfg":1.5}', '{"cfg":true}', '{"cfg":NaN}',
                      '{"dictionary":"broken"}', '{"keep_warm":"false"}'):
            self.path.write_text(value, encoding='utf8')
            self.assertEqual(TtsOptions.load(self.root), TtsOptions())
            self.assertEqual(self.path.read_text(encoding='utf8'), value)

    def test_literal_replacement_longest_first_once(self):
        raw = '今日 今日は きょうは\nC++ A.B AXB a+b'
        self.assertEqual(TtsOptions().apply(raw), raw)
        rules = '今日 = きょう\n今日は = きょうは\n\nきょうは = test\nC++ = 씨\n A.B = \\1'
        settings = TtsOptions(dictionary=rules)
        self.assertEqual(settings.apply(raw), 'きょう きょうは test\n씨 \\1 AXB a+b')
        self.assertEqual(TtsOptions(dictionary='a = aa').apply('aa'), 'aaaa')

    def test_validation(self):
        self.assertEqual(TtsOptions(dictionary='  \n').apply('abc'), 'abc')
        for line in ('missing', 'test=', '=reading', 'test=a=b', 'word=other', 'a=\0'):
            with self.subTest(line=line):
                with self.assertRaises(ReadingError) as error:
                    TtsOptions(dictionary='word = reading\n\n'+line)
                self.assertEqual(error.exception.line, 2)

    def test_roundtrip_does_not_store_input(self):
        for cfg in (0., .5, 1.):
            prefs = TtsOptions(cfg, True, '語 = ご')
            prefs.apply('Private speech 語')
            prefs.save(self.root)
            self.assertEqual(TtsOptions.load(self.root), prefs)
        raw = self.path.read_text('utf8')
        self.assertNotIn('Private speech', raw)
        self.assertEqual(set(json.loads(raw)), {'cfg', 'keep_warm', 'dictionary'})

    def test_dialog_validates_and_only_saves_on_apply(self):
        original = TtsOptions(.5, True, 'A = 에이')
        original.save(self.root)
        dlg = TtsOptionsDialog(None, self.root, original)
        self.addCleanup(dlg.deleteLater)
        dlg.cfg.set_value(.75)
        dlg.keep_warm.setChecked(False)
        dlg.editor.setPlainText('오늘 = today\n오늘 = tomorrow')
        dlg.accept()
        self.assertFalse(dlg.error.isHidden())
        self.assertEqual(dlg.editor.textCursor().blockNumber(), 1)
        self.assertEqual(TtsOptions.load(self.root), original)
        dlg.editor.setPlainText('音 = おと')
        self.assertTrue(dlg.error.isHidden())
        with patch.object(TtsOptions, 'save', side_effect=OSError()), patch('tts_options.AppMessageDialog'):
            dlg.accept()
        self.assertEqual(dlg.options, original)
        self.assertEqual(TtsOptions.load(self.root), original)
        dlg.accept()
        self.assertEqual(dlg.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(dlg.options, TtsOptions(.75, False, '音 = おと'))
        self.assertEqual(TtsOptions.load(self.root), dlg.options)

    def test_small_window_can_display_the_error_and_actions_together(self):
        from PySide6.QtWidgets import QPushButton
        with patch('tts_options.dialog_height_limit', return_value=400):
            dlg = TtsOptionsDialog(None, self.root, TtsOptions())
        self.addCleanup(dlg.deleteLater)
        dlg.show()
        dlg.editor.setPlainText('missing equals sign')
        dlg.accept()
        self.app.processEvents()
        self.assertTrue(dlg.error.isVisible())
        self.assertLessEqual(dlg.height(), 400)
        for button in dlg.findChildren(QPushButton):
            if button.isVisible():
                self.assertTrue(dlg.rect().contains(button.mapTo(dlg, button.rect().bottomRight())))
        dlg.reject()

    def test_cancel_has_no_side_effects(self):
        with patch.object(TtsOptionsDialog, 'exec', return_value=0):
            self.assertIsNone(edit_options(None, self.root, TtsOptions()))
        self.assertFalse(self.path.exists())
