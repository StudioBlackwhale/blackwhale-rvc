import unittest
import time
from unittest.mock import patch
from types import SimpleNamespace
import test_model_settings as fixtures
from PySide6.QtCore import Qt, QRect, QPoint
from PySide6.QtGui import QFocusEvent, QColor
from PySide6.QtTest import QTest
from program_settings import ProgramSettingsDialog
from theme_manager import set_dark, LIGHT, DARK
from ui_i18n import set_language
from qt_settle import settle_deferred_deletes


class SettingsPolishTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language,'ja_JP')
        self.addCleanup(set_dark,False)
        self.window,self.app=self.fixture.window,self.fixture.app
        self.window.show();self.app.processEvents()
        settle_deferred_deletes()  # Timed checks below must not absorb earlier tests' cleanup.

    def dialog(self):
        d=ProgramSettingsDialog(self.window)
        self.addCleanup(d.deleteLater)
        self.addCleanup(d.hide)
        d.show();self.app.processEvents()
        return d

    def test_mouse_does_not_keep_keyboard_focus_marker(self):
        item=self.window.save_settings_button
        self.app.sendEvent(item,QFocusEvent(QFocusEvent.FocusIn,Qt.TabFocusReason))
        self.assertTrue(item.property('keyboardFocus'))
        QTest.mouseClick(item,Qt.LeftButton)
        self.assertFalse(item.property('keyboardFocus'))
        # A large UI suite can have pending deferred deletions before timer
        # delivery. Test eventual release here; minimum duration has its own test.
        deadline=time.monotonic()+1.0
        while item._press_feedback.held and time.monotonic()<deadline:
            QTest.qWait(10)
        self.assertFalse(item._press_feedback.held)
        self.assertFalse(item.property('keyboardFocus'))
        self.app.sendEvent(item,QFocusEvent(QFocusEvent.FocusIn,Qt.BacktabFocusReason))
        self.assertTrue(item.property('keyboardFocus'))

    def test_tooltip_has_no_hotkey_content_after_refresh_and_language_change(self):
        self.window.presets[0]['hotkey']='Ctrl+F1'
        for lang in range(5):
            self.window.on_language_changed(lang,persist=False)
            self.window._update_hotkey_status()
            from ui_i18n import tr
            self.assertEqual(self.window.program_settings_button.toolTip(), tr('詳細設定'))
            self.assertNotIn('Ctrl+F1', self.window.program_settings_button.toolTip())

    def test_only_settings_window_disables_native_transitions(self):
        d=self.dialog()
        self.assertTrue(d.property('disableWindowTransitions'))
        self.assertFalse(bool(self.window.property('disableWindowTransitions')))

    def test_footer_spacing_and_height_all_languages(self):
        screen=SimpleNamespace(availableGeometry=lambda:QRect(0,0,1920,1080))
        with patch.object(self.window,'screen',return_value=screen):
            self.window._apply_initial_window_size()
        d=self.dialog()
        for lang in range(5):
            d.language_combo.setCurrentIndex(lang)
            for tab in range(d.tabs.count()):
                d.tabs.setCurrentIndex(tab)
                self.app.processEvents();self.app.processEvents()
                row=d.layout().itemAt(d.layout().count()-1).layout()
                save=row.itemAt(row.count()-1).widget()
                cancel=row.itemAt(row.count()-2).widget()
                self.assertEqual(save.height(),40)
                self.assertEqual(save.y()-d.tabs.y()-d.tabs.height(),15)
                self.assertEqual(d.height()-save.y()-save.height(),15)
                self.assertEqual(d.error_label.height(),40)
                self.assertEqual(d.error_label.y(),save.y())
                self.assertLess(d.error_label.geometry().right(),cancel.x())
                self.assertLess(d.height(),self.window.height())
        self.assertEqual(d.height(),695)

    def test_long_error_is_readable_without_moving_buttons(self):
        d=self.dialog()
        error='설정 저장 실패: '+('긴 오류 세부사항 abcde '*100)
        before=d.size()
        with patch.object(self.window,'apply_program_preferences',side_effect=OSError(error)):
            d.accept()
        self.app.processEvents()
        self.assertTrue(d.isVisible())
        self.assertEqual(d.size(),before)
        self.assertEqual(d.error_label.toolTip(),error)
        self.assertEqual(d.error_label.accessibleName(),error)
        self.assertIn('…',d.error_label.text())
        self.assertLessEqual(d.error_label.fontMetrics().horizontalAdvance(d.error_label.text()),d.error_label.width())

    def test_light_darker_dark_brighter_without_changing_primary_text(self):
        for key,old_light,old_dark in (('TEXT_SECONDARY','#5E6B7E','#BDC9DA'),('TEXT_MUTED','#8190A5','#96A7BE')):
            self.assertLess(QColor(LIGHT[key]).lightnessF(),QColor(old_light).lightnessF())
            self.assertGreater(QColor(DARK[key]).lightnessF(),QColor(old_dark).lightnessF())
        self.assertEqual(LIGHT['TEXT'],'#202C3E')
        self.assertEqual(DARK['TEXT'],'#E7EDF7')
