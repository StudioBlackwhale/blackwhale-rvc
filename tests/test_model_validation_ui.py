"""Preset file validation and localized recommendation dialog regressions."""
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from block_recommend_dialog import BlockRecommendDialog
from error_text import GPU_OUT_OF_MEMORY
from ui_i18n import SUPPORTED_LANGUAGES, set_language, tr
from widgets import ModelPresetDialog


class ModelValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(QCoreApplication.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(set_language, 'ja_JP')
        self.root = Path(temp.name)
        self.model = self.root / '예시.PTH'
        self.index = self.root / '예시.INDEX'
        self.other = self.root / 'not-a-model.txt'
        for file in (self.model, self.index, self.other):
            file.touch()
        self.preset = dict(name='Example', model_path=str(self.model), index_path=str(self.index))

    def form(self, mode):
        dialog = ModelPresetDialog(mode, dict(self.preset) if mode == 'edit' else None)
        self.addCleanup(dialog.deleteLater)
        dialog.edits['name'].setText('Renamed')
        return dialog

    def assert_rejected(self, form):
        with patch('widgets.AppMessageDialog') as warning:
            form.accept()
            warning.return_value.exec.assert_called_once()
        self.assertFalse(form.result())

    def test_model_is_required_on_add_and_edit(self):
        for mode in ('add', 'edit'):
            with self.subTest(mode=mode):
                form = self.form(mode)
                form.edits['model_path'].set_path('')
                self.assert_rejected(form)
                form.edits['model_path'].set_path(str(self.model))
                form.accept()
                self.assertTrue(form.result())

    def test_file_dialog_filter_alone_is_not_validation(self):
        for mode in ('add', 'edit'):
            form = self.form(mode)
            form.edits['model_path'].set_path(str(self.model))
            for key, suffix in [('model_path', '.pth'), ('index_path', '.index'), ('icon_path', '.png')]:
                field = form.edits[key]
                original = field.value()
                for value in (self.other, self.root / ('missing' + suffix)):
                    with self.subTest(mode=mode, key=key, value=value):
                        field.set_path(str(value))
                        self.assert_rejected(form)
                field.set_path(original)

    def test_unlink_only_edits_the_draft_and_keeps_replace_available(self):
        for mode in ('add', 'edit'):
            with self.subTest(mode=mode):
                form = self.form(mode)
                form.edits['model_path'].set_path(str(self.model))
                picker = form.edits['index_path']
                picker.set_path(str(self.index))
                self.assertTrue(picker.unlink_button.isEnabled())
                picker.unlink_button.click()
                self.assertFalse(picker.unlink_button.isEnabled())
                self.assertTrue(picker.choose_button.isEnabled())
                self.assertEqual(form.data()['index_path'], '')
                self.assertTrue(self.index.is_file())
                self.assertEqual(form.preset.get('index_path', ''), str(self.index) if mode == 'edit' else '')
                form.accept()
                self.assertTrue(form.result())

    def test_offline_rename_preserves_paths_but_replacement_checks_both(self):
        self.model.unlink()
        self.index.unlink()
        rename = self.form('edit')
        rename.accept()
        self.assertTrue(rename.result())
        self.assertEqual(rename.data()['model_path'], self.preset['model_path'])
        replacement = self.root / 'new.pth'
        replacement.touch()
        edit = self.form('edit')
        edit.edits['model_path'].set_path(str(replacement))
        self.assert_rejected(edit)
        edit.edits['index_path'].unlink_button.click()
        edit.accept()
        self.assertTrue(edit.result())

    def test_block_dialog_preserves_filename_ends_and_filters_raw_failures(self):
        filename = 'Sample_' + 'A' * 120 + '_v2.pth'
        for locale in SUPPORTED_LANGUAGES:
            with self.subTest(locale=locale):
                set_language(locale)
                dialog = BlockRecommendDialog(filename, SimpleNamespace(block_time=0.5), None)
                try:
                    dialog.show()
                    self.app.processEvents()
                    label = dialog.model_label
                    self.assertIn('Sample_', label.text())
                    self.assertIn('_v2.pth', label.text())
                    self.assertIn('…', label.text())
                    self.assertLessEqual(label.fontMetrics().horizontalAdvance(
                        label.text().partition(' / ')[0]), label.width())
                    self.assertEqual(label.toolTip(), filename)
                    self.assertEqual(label.accessibleName(), filename)
                    dialog._on_failed(r'could not load C:\테스트\private.pth')
                    self.assertEqual(dialog.body.text(), tr('測定できませんでした。詳細はログを確認してください。'))
                    dialog._on_failed(GPU_OUT_OF_MEMORY)
                    self.assertIn(tr(GPU_OUT_OF_MEMORY), dialog.body.text())
                finally:
                    dialog.hide()
                    dialog.deleteLater()


if __name__ == '__main__':
    unittest.main()
