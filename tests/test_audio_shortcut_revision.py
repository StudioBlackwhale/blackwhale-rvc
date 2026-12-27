import json
from copy import deepcopy
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from PySide6.QtGui import QKeySequence
from PySide6.QtCore import QPoint
import test_program_settings as settings_tests
from program_settings import ProgramSettingsDialog
from ui_i18n import SUPPORTED_LANGUAGES, set_language
import main_window


class AudioShortcutRevisionTests(unittest.TestCase):
    setUp = settings_tests.ProgramSettingsTests.setUp
    def dialog(self):
        dialog=ProgramSettingsDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_all_models_editable_and_cancel_keeps_original(self):
        before=deepcopy(self.window.presets)
        dialog=self.dialog()
        self.assertEqual(set(dialog.model_shortcut_editors),{p['id'] for p in before})
        self.assertEqual(dialog.model_shortcut_table.rowCount(),len(before))
        dialog.model_shortcut_editors['a'].setKeySequence(QKeySequence('Ctrl+Alt+8'))
        dialog._discard()
        self.assertEqual(self.window.presets,before)

    def test_model_and_global_shortcuts_saved_together(self):
        dialog=self.dialog()
        dialog.model_shortcut_editors['a'].setKeySequence(QKeySequence('Ctrl+Alt+8'))
        dialog.shortcut_editors['output'].setKeySequence(QKeySequence('Ctrl+Alt+9'))
        dialog.auto_device_rate_check.setChecked(False)
        dialog.accept()
        self.assertEqual(self.window.presets[0]['hotkey'],'Ctrl+Alt+8')
        self.assertFalse(self.window.program_preferences['auto_device_sample_rate'])
        self.assertEqual(self.window.hotkeys.bindings['a'][1],'Ctrl+Alt+8')
        self.assertEqual(json.loads(main_window.PRESETS_PATH.read_text())[0]['hotkey'],'Ctrl+Alt+8')
        self.assertEqual(json.loads(main_window.UI_STATE_PATH.read_text())['program']['shortcuts']['output'],'Ctrl+Alt+9')

    def test_model_global_conflict_does_not_commit_either_file(self):
        before=deepcopy(self.window.presets)
        dialog=self.dialog()
        dialog.model_shortcut_editors['a'].setKeySequence(QKeySequence('Ctrl+Alt+8'))
        dialog.shortcut_editors['output'].setKeySequence(QKeySequence('Ctrl+Alt+8'))
        dialog.accept()
        self.assertEqual(self.window.presets,before)
        self.assertTrue(dialog.error_label.text())
        self.assertNotEqual(dialog.result(),1)

    def test_second_file_write_failure_rolls_back_models_and_keys(self):
        before=deepcopy(self.window.presets)
        disk=main_window.PRESETS_PATH.read_bytes()
        old_bindings=deepcopy(self.window.hotkeys.bindings)
        writer=main_window._atomic_write_json
        def fail(path,value):
            if path==main_window.UI_STATE_PATH: raise OSError('test write failure')
            writer(path,value)
        dialog=self.dialog()
        dialog.model_shortcut_editors['a'].setKeySequence(QKeySequence('Ctrl+Alt+8'))
        with patch.object(main_window,'_atomic_write_json',side_effect=fail):
            dialog.accept()
        self.assertEqual(self.window.presets,before)
        self.assertEqual(main_window.PRESETS_PATH.read_bytes(),disk)
        self.assertEqual(self.window.hotkeys.bindings,old_bindings)

    def test_warning_sync_changes_ui_without_restart(self):
        set_language('ko_KR')
        backend=self.window.backend_controller
        backend.engine.sample_rate_fallback=(40000,48000)
        backend.reset_mock()
        self.window._apply_sample_rate_fallback()
        self.assertTrue(self.window.sample_device_rate_radio.isChecked())
        self.assertFalse(self.window.sample_rate_warning.isHidden())
        self.assertIn('48000',self.window.sample_rate_warning.toolTip())
        self.assertIn('자동 전환했습니다',self.window.sample_rate_warning.toolTip())
        self.assertEqual(self.window._collect_runtime_state()['sample_rate_mode'],'device')
        backend.update.assert_not_called()
        backend.start.assert_not_called()

    def test_audio_page_layout_and_translations(self):
        output=Path(os.environ['TEMP']).parent/'audio-shortcut-preview'
        output.mkdir(exist_ok=True)
        dialog=self.dialog()
        dialog.tabs.setCurrentIndex(1)
        dialog.show()
        for language in SUPPORTED_LANGUAGES:
            dialog.language_combo.setCurrentIndex(SUPPORTED_LANGUAGES.index(language))
            self.fixture.app.processEvents()
            page=dialog.tabs.widget(1)
            for control in (dialog.auto_device_rate_check,dialog.auto_device_rate_hint,
                            dialog.low_latency_monitor_hint):
                top=control.mapTo(page,QPoint(0,0)).y()
                self.assertGreaterEqual(top,0)
                self.assertLessEqual(top+control.height(),page.height())
            self.assertIn('WASAPI', dialog.auto_device_rate_hint.text())
            self.assertEqual(dialog.auto_device_rate_check.toolTip(), dialog.auto_device_rate_hint.text())
            if language=='ko_KR':
                self.assertIn('입력·출력·모니터',dialog.auto_device_rate_hint.text())
                self.assertIn('두 기능 모두 해제',dialog.auto_device_rate_hint.text())
                self.assertIn('출력 품질에는 영향을 주지 않습니다',dialog.low_latency_monitor_hint.text())
            dialog.grab().save(str(output/(language+'-audio.png')))
        dialog.tabs.setCurrentIndex(3)
        dialog.language_combo.setCurrentIndex(SUPPORTED_LANGUAGES.index('ko_KR'))
        scroll=dialog.tabs.widget(3)
        scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())
        self.fixture.app.processEvents()
        for edit in dialog.model_shortcut_editors.values():
            self.assertTrue(edit.parentWidget().rect().contains(edit.geometry()),
                            'Model shortcut field must not be clipped by table item padding')
        dialog.grab().save(str(output/'shortcuts.png'))
        dialog._discard()
