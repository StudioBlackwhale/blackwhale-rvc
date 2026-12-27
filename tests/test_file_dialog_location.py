"""The file picker address field supports normal Windows clipboard navigation."""
from pathlib import Path
import tempfile
import time
import unittest

from PySide6.QtCore import QCoreApplication, QDir, QEvent, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QFileDialog, QLineEdit

from dialog_policy import install_dialog_policy


class FileDialogLocationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        install_dialog_policy()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.child = self.root / '한글 폴더'
        self.child.mkdir()
        self.dialog = QFileDialog()
        self.dialog.setOption(QFileDialog.DontUseNativeDialog)
        self.dialog.setDirectory(str(self.root))
        self.dialog.show()
        self.dialog.activateWindow()
        self.app.processEvents()
        self.addCleanup(self.close_dialog)
        self.combo = self.dialog.findChild(QComboBox, 'lookInCombo')
        self.edit = self.combo.findChild(QLineEdit, 'locationEdit')
        self.filename = self.dialog.findChild(QLineEdit, 'fileNameEdit')

    def close_dialog(self):
        self.dialog.close()
        self.dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def paste_location(self, text, shortcut=Qt.Key_L):
        self.filename.setFocus()
        modifier = Qt.AltModifier if shortcut == Qt.Key_D else Qt.ControlModifier
        QTest.keyClick(self.filename, shortcut, modifier)
        self.assertTrue(self.edit.hasFocus())
        self.assertEqual(self.edit.selectedText(), self.edit.text())
        self.app.clipboard().setText(text)
        QTest.keyClick(self.app.focusWidget(), Qt.Key_V, Qt.ControlModifier)
        self.assertEqual(self.edit.text(), text)
        QTest.keyClick(self.app.focusWidget(), Qt.Key_Return)
        self.app.processEvents()
        self.assertTrue(self.dialog.isVisible())

    def test_add_model_fields_accept_typed_and_quoted_paths(self):
        from widgets import ModelPresetDialog
        form = ModelPresetDialog('add')
        self.addCleanup(form.deleteLater)
        for key, suffix in [('model_path', '.pth'), ('index_path', '.index'), ('icon_path', '.png')]:
            row = form.edits[key]
            path = self.child / ('모델 01' + suffix)
            path.touch()
            QTest.keyClicks(row.display, 'test' + suffix)
            self.assertEqual(form.data()[key], 'test' + suffix)
            row.display.selectAll()
            self.app.clipboard().setText('"' + str(path) + '"')
            QTest.keyClick(row.display, Qt.Key_V, Qt.ControlModifier)
            self.assertEqual(form.data()[key], str(path))

    def test_model_picker_opens_ready_for_paste_and_returns_file(self):
        import gc
        from widgets import ModelPresetDialog
        form = ModelPresetDialog('add')
        self.addCleanup(form.deleteLater)
        form.show()
        self.app.processEvents()
        for key, suffix in [('model_path', '.pth'), ('index_path', '.index'), ('icon_path', '.png')]:
            path = self.child / ('파일 02' + suffix)
            path.touch()
            observed = []
            # Window activation can lag behind QFileDialog.show(). Wait for the application's
            # own initial focus without setting it from the test or sending a shortcut.
            timer = QTimer(form)
            deadline = time.monotonic() + 2.0

            def browse():
                dialog = self.app.activeModalWidget()
                if dialog is None:
                    return
                combo = dialog.findChild(QComboBox, 'lookInCombo')
                edit = combo.findChild(QLineEdit, 'locationEdit') if combo else None
                ready = edit is not None and edit.hasFocus() and edit.selectedText() == edit.text()
                if not ready and time.monotonic() < deadline:
                    return
                timer.stop()
                try:
                    observed.append(ready)
                    observed.append(combo is not None and combo.childAt(3, 3) is edit)
                    if not ready:
                        return
                    self.app.clipboard().setText('"' + str(path) + '"')
                    QTest.keyClick(self.app.focusWidget(), Qt.Key_V, Qt.ControlModifier)
                    QTest.keyClick(self.app.focusWidget(), Qt.Key_Return)
                    if [Path(p) for p in dialog.selectedFiles()] == [path]:
                        dialog.accept()
                finally:
                    if dialog.isVisible():
                        dialog.reject()

            timer.timeout.connect(browse)
            timer.start(10)
            try:
                form.edits[key].choose_button.click()
            finally:
                timer.stop()
                timer.deleteLater()
            self.assertEqual(observed, [True, True], key)
            self.assertEqual(Path(form.data()[key]), path)
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            gc.collect()

    def test_add_model_rejects_a_missing_path_and_accepts_no_index(self):
        from unittest.mock import patch
        from widgets import ModelPresetDialog
        form = ModelPresetDialog('add')
        self.addCleanup(form.deleteLater)
        form.edits['name'].setText('model')
        path = self.child / 'test.pth'
        form.edits['model_path'].set_path(str(path))
        with patch('widgets.AppMessageDialog') as warning:
            form.accept()
            warning.return_value.exec.assert_called_once()
            self.assertFalse(form.result())
        path.touch()
        form.accept()
        self.assertTrue(form.result())

    def test_copy_current_path_then_paste_quoted_directory(self):
        self.filename.setFocus()
        QTest.mouseClick(self.edit, Qt.LeftButton)
        QTest.keyClick(self.edit, Qt.Key_C, Qt.ControlModifier)
        self.assertEqual(self.app.clipboard().text(), str(self.root))
        self.paste_location('"' + str(self.child) + '"')
        self.assertEqual(Path(self.dialog.directory().path()), self.child)
        self.assertEqual(self.edit.text(), QDir.toNativeSeparators(str(self.child)))
        self.assertEqual(self.edit.toolTip(), self.edit.text())
        self.paste_location('..', Qt.Key_D)
        self.assertEqual(Path(self.dialog.directory().path()), self.root)

    def test_file_path_selects_file_without_accepting_dialog(self):
        path = self.child / '音声 01.wav'
        path.touch()
        self.dialog.setFileMode(QFileDialog.ExistingFiles)
        self.paste_location(str(path))
        self.assertEqual(Path(self.dialog.directory().path()), self.child)
        self.assertEqual([Path(item) for item in self.dialog.selectedFiles()], [path])
        self.dialog.accept()
        self.assertEqual(self.dialog.result(), QFileDialog.Accepted)

    def test_bad_path_remains_editable_in_directory_dialog(self):
        self.dialog.setFileMode(QFileDialog.Directory)
        self.paste_location(str(self.child / 'missing'))
        self.assertEqual(Path(self.dialog.directory().path()), self.root)
        self.assertTrue(self.edit.hasSelectedText())
        self.assertTrue(self.edit.toolTip())
        self.assertNotEqual(self.edit.toolTip(), self.edit.text())
        self.paste_location(str(self.child))
        self.assertEqual(self.edit.toolTip(), self.edit.text())
        self.assertEqual(Path(self.dialog.directory().path()), self.child)

    def test_existing_history_arrow_and_back_still_update_address(self):
        self.paste_location(str(self.child))
        arrow = self.combo.rect().center()
        arrow.setX(self.combo.width() - 5)
        self.assertFalse(self.edit.geometry().contains(arrow))
        QTest.mouseClick(self.combo, Qt.LeftButton, pos=arrow)
        self.assertTrue(self.combo.view().isVisible())
        self.combo.hidePopup()
        back = self.dialog._file_dialog_style.buttons['backButton']
        QTest.mouseClick(back, Qt.LeftButton)
        self.app.processEvents()
        self.assertEqual(Path(self.dialog.directory().path()), self.root)
        self.assertEqual(self.edit.text(), str(self.root))

    def test_save_path_sets_filename_without_writing_file(self):
        self.dialog.setAcceptMode(QFileDialog.AcceptSave)
        path = self.child / 'new.json'
        self.paste_location(str(path))
        self.assertEqual([Path(item) for item in self.dialog.selectedFiles()], [path])
        self.assertFalse(path.exists())
