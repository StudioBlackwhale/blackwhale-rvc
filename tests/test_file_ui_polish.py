"""File UI presentation checks; no worker threads, audio devices or user settings."""
import os
from pathlib import Path
import unittest
from unittest.mock import PropertyMock, patch

import test_model_settings as fixtures
from PySide6.QtCore import QDir, QStandardPaths, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QListView, QToolButton
import file_dialog_style
import theme_manager
from ui_i18n import SUPPORTED_LANGUAGES, set_language, tr


class FileUiPolishTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.window = self.fixture.window
        self.window.enter_file_mode()
        set_language('ko_KR')

    def dialog(self):
        d=QFileDialog(self.window)
        d.setOption(QFileDialog.DontUseNativeDialog)
        d.setDirectory(str(self.fixture.root))
        file_dialog_style.prepare_file_dialog(d)
        self.addCleanup(d.close)
        return d

    def test_picker_labels_follow_language_and_file_mode(self):
        d = self.dialog()
        self.addCleanup(set_language, 'ja_JP')
        for language in SUPPORTED_LANGUAGES:
            set_language(language)
            for mode, accept, expected in ((QFileDialog.ExistingFile, QFileDialog.AcceptOpen, '開く'),
                                           (QFileDialog.AnyFile, QFileDialog.AcceptSave, '保存'),
                                           (QFileDialog.Directory, QFileDialog.AcceptOpen, '選択')):
                with self.subTest(language=language, mode=mode):
                    d.setAcceptMode(accept)
                    d.setFileMode(mode)
                    d.retranslate()
                    name = 'フォルダー：' if mode == QFileDialog.Directory else 'ファイル名：'
                    for role, source in ((QFileDialog.LookIn, '場所：'), (QFileDialog.FileName, name),
                                         (QFileDialog.FileType, 'ファイルの種類：'),
                                         (QFileDialog.Accept, expected), (QFileDialog.Reject, 'キャンセル')):
                        text = d.labelText(role)
                        self.assertEqual(text, tr(source))
                        self.assertNotRegex(text, r'[&()]')
                        if language != 'en_US':
                            self.assertNotIn(text, ('Look in:', 'File name:', 'Files of type:', 'Directory:'))

    def test_actions_have_the_same_menu_geometry(self):
        for b in (self.window.file_add_button,self.window.file_remove_button,
                  self.window.file_clear_button,self.window.file_export_button):
            self.assertTrue(b.property('menuAction'))
            self.assertEqual(b.height(),self.window.import_model_button.height())
        self.assertIn('QPushButton[menuAction="true"]',self.window.styleSheet())

    def test_progress_tracks_partial_work_without_busy_animation(self):
        w=self.window
        w._file_results=dict(done=1,failed=1,total=4)
        w._file_current=3
        with patch.object(type(w.file_conversion),'is_running',new_callable=PropertyMock,return_value=True):
            w._render_file_status()
            self.assertEqual((w.file_progress_bar.maximum(),w.file_progress_bar.value()),(100,50))
            w._on_conversion_progress(63)
            self.assertEqual(w.file_progress_bar.value(),63)
            self.assertIn("63%",w.file_progress_label.text())
            w._conversion_percent=0
            w._file_current=1
            w._file_results=dict(done=0,failed=0,total=1)
            w._render_file_status()
            self.assertEqual((w.file_progress_bar.minimum(),w.file_progress_bar.maximum()),(0,100))
            w._on_conversion_progress(21)
            self.assertEqual(w.file_progress_bar.value(),21)
        w._file_results=dict(done=1,failed=0,total=1)
        w._file_last='finished'
        w._render_file_status()
        self.assertEqual((w.file_progress_bar.maximum(),w.file_progress_bar.value()),(100,100))
        self.assertIn('14px',w.file_progress_label.styleSheet())
        self.assertLess(w.file_progress_label.geometry().bottom(),w.file_progress_bar.y())
        w.leave_file_mode()
        self.assertTrue(w.file_progress_bar.isHidden())

    def test_sidebar_contains_known_folders_drives_and_localized_pc(self):
        d=self.dialog()
        paths={os.path.normcase(url.toLocalFile()) for url in d.sidebarUrls()}
        for location,_ in file_dialog_style.PLACES:
            path=QStandardPaths.writableLocation(location)
            if path and os.path.isdir(path):
                self.assertIn(os.path.normcase(path),paths)
        for drive in QDir.drives():
            self.assertIn(os.path.normcase(drive.absoluteFilePath()),paths)
        sidebar=d.findChild(QListView,'sidebar')
        self.assertEqual(sidebar.model().index(0,0).data(),'내 PC')
        self.assertNotEqual(d.findChild(QToolButton,'backButton').toolTip(),'Back')

    def test_navigation_layout_and_selection_are_correct_and_idempotent(self):
        d=self.dialog()
        file_dialog_style.prepare_file_dialog(d)
        layout=d.findChild(QHBoxLayout,'hboxLayout')
        self.assertEqual([layout.itemAt(i).widget().objectName() for i in range(4)],
                         ['backButton','forwardButton','lookInCombo','toParentButton'])
        grid=d.findChild(QToolButton,'listModeButton')
        details=d.findChild(QToolButton,'detailModeButton')
        grid.click()
        self.assertEqual(d.viewMode(),QFileDialog.List)
        self.assertTrue(grid.isChecked()); self.assertFalse(details.isChecked())
        details.click()
        self.assertEqual(d.viewMode(),QFileDialog.Detail)
        self.assertTrue(details.isChecked()); self.assertFalse(grid.isChecked())

    def test_icons_change_with_theme_and_language_changes_refresh_sidebar(self):
        d=self.dialog()
        button=d.findChild(QToolButton,'newFolderButton')
        theme_manager.set_dark(False)
        light=button.icon().pixmap(20,20,QIcon.Normal,QIcon.Off).toImage()
        theme_manager.set_dark(True)
        dark=button.icon().pixmap(20,20,QIcon.Normal,QIcon.Off).toImage()
        self.assertNotEqual(light,dark)
        set_language('en_US'); d.retranslate()
        self.assertEqual(d.findChild(QListView,'sidebar').model().index(0,0).data(),'This PC')
        set_language('ko_KR'); d.retranslate()
        self.assertEqual(d.findChild(QListView,'sidebar').model().index(0,0).data(),'내 PC')


if __name__=='__main__':
    unittest.main()
