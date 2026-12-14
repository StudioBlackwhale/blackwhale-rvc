import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt, QPoint, QTimer, QEvent, QPointF
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
import test_model_settings as fixtures
import main_window
from program_settings import ProgramSettingsDialog, preferences
from theme_manager import set_dark
from ui_i18n import set_language, tr, SUPPORTED_LANGUAGES
from desktop_integration import TrayController


class MiniModeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.window = self.fixture.window
        self.app = self.fixture.app
        self.addCleanup(set_language, 'ja_JP')
        self.addCleanup(set_dark, False)

    def mini(self):
        self.window.enter_mini_mode()
        self.app.processEvents()
        mini = self.window._mini_window
        self.addCleanup(mini.hide)
        return mini

    def test_enter_return_keeps_audio_and_main_geometry(self):
        # The window schedules its startup preload 100 ms after construction. Whether
        # that lands before or after reset_mock() is a race unrelated to mini mode,
        # so switch it off with the same guard a live settings restore uses.
        self.window._skip_startup_actions = True
        self.window.show()
        self.app.processEvents()
        geometry = self.window.geometry()
        backend = self.window.backend_controller
        backend.reset_mock()
        mini = self.mini()
        self.assertFalse(self.window.isVisible())
        self.assertTrue(mini.isVisible())
        self.assertTrue(mini.timer.isActive())
        self.window.leave_mini_mode()
        self.assertTrue(self.window.isVisible())
        self.assertFalse(mini.isVisible())
        self.assertFalse(mini.timer.isActive())
        self.assertEqual(self.window.geometry(), geometry)
        for name in ('start','stop','shutdown','update','preload'):
            getattr(backend, name).assert_not_called()

    def test_buttons_use_original_actions(self):
        mini = self.mini()
        with patch.object(self.window, 'on_start_clicked') as start:
            # Original footer is wired to its own callback at construction.
            with patch.object(self.window.footer_action_button, 'click') as click:
                mini.buttons['convert'].click()
                click.assert_called_once()
        for key in ('output', 'monitor'):
            original = getattr(self.window.footer_mode_switch, key + '_button')
            before = original.isChecked()
            mini.buttons[key].click()
            self.assertNotEqual(original.isChecked(), before)
            self.assertEqual(mini.buttons[key].isChecked(), original.isChecked())

    def test_passthrough_confirmation_and_cancel_are_preserved(self):
        mini = self.mini()
        self.window.program_preferences['confirm_passthrough'] = True
        with patch('main_window.AppMessageDialog') as dialog:
            dialog.return_value.exec.return_value = False
            mini.buttons['passthrough'].click()
            self.assertFalse(self.window.passthrough_button.isChecked())
            self.assertFalse(mini.buttons['passthrough'].isChecked())
            self.assertIs(dialog.call_args.args[2], mini)
            dialog.return_value.exec.return_value = True
            mini.buttons['passthrough'].click()
            self.assertTrue(self.window.passthrough_button.isChecked())
            self.assertTrue(mini.buttons['passthrough'].isChecked())
        self.window._on_processing_status_changed('running', '', True)
        mini.sync()
        self.assertEqual(mini.status.toolTip(), tr('原音送出中'))

    def test_status_model_and_latency_follow_main_not_backend_calls(self):
        mini = self.mini()
        self.window._on_processing_status_changed('running', '', True)
        self.window._set_output_delay(123)
        backend = self.window.backend_controller
        backend.reset_mock()
        for _ in range(20):
            mini.sync()
        self.assertIn('123', mini.latency_button.text())
        self.assertTrue(mini.buttons['convert'].isChecked())
        backend.update.assert_not_called()
        self.window._on_processing_status_changed('error', 'fixture error', False)
        mini.sync()
        self.assertTrue(mini.latency_button.isEnabled())
        self.assertEqual(mini.latency_button.text(), tr('エラー詳細'))

    def test_position_clamped_and_persisted_without_auto_mini_start(self):
        self.window.ui_state['mini_window'] = {'position':[999999, -999999], 'always_on_top':False}
        mini = self.mini()
        self.assertFalse(mini.pinned)
        self.assertTrue(any(screen.availableGeometry().intersects(mini.geometry()) for screen in self.app.screens()))
        mini.remember()
        saved = json.loads(main_window.UI_STATE_PATH.read_text())
        self.assertEqual(saved['mini_window']['position'], [mini.x(), mini.y()])
        self.assertNotIn('mini_mode', saved)

    def test_modal_guard_and_close_return(self):
        mini = self.mini()
        with patch.object(QApplication, 'activeModalWidget', return_value=object()):
            with patch.object(self.window.passthrough_button, 'click') as click:
                mini.dispatch('passthrough')
                click.assert_not_called()
            self.window.leave_mini_mode()
            self.assertTrue(mini.isVisible())
        mini.close()
        self.assertTrue(self.window.isVisible())
        self.assertFalse(mini.isVisible())

    def test_tray_restore_and_shutdown_do_not_leave_orphan_window(self):
        tray = TrayController(self.window)
        self.addCleanup(tray.tray.hide)
        self.addCleanup(tray.deleteLater)
        mini = self.mini()
        tray.restore()
        self.assertFalse(mini.isVisible())
        self.assertTrue(self.window.isVisible())
        self.window.enter_mini_mode()
        tray.shutdown()
        self.assertFalse(mini.isVisible())
        self.window.backend_controller.shutdown.assert_called()

    def test_title_button_client_hit_test_and_shortcut(self):
        self.window.show()
        self.app.processEvents()
        button = self.window.title_bar.mini_button
        point = button.mapTo(self.window, button.rect().center())
        self.assertEqual(self.window.caption_hit_test(point), 1)
        button.click()
        mini = self.window._mini_window
        self.addCleanup(mini.hide)
        self.assertTrue(mini.isVisible())
        self.window._on_program_shortcut('mini')
        self.assertTrue(self.window.isVisible())
        self.assertIn('mini', preferences({'shortcuts':{'mini':'Ctrl+F12'}})['shortcuts'])

    def test_model_click_width_tracks_actual_short_and_long_names(self):
        mini = self.mini()
        for name in ('A', '테스트', 'Very long model name ' * 20, 'B'):
            self.window.presets[0]['name'] = name
            mini.sync()
            self.app.processEvents()
            mini.sync()
            self.assertLessEqual(mini.model.width(), mini.details.width())
            self.assertLessEqual(mini.model.width(), mini.model.fontMetrics().horizontalAdvance(mini.model.text()) + 4)
        self.assertLess(mini.model.width(), mini.details.width() // 2)

    def test_empty_space_beside_model_drags_instead_of_opening_menu(self):
        mini = self.mini()
        mini.sync()
        point = QPoint(mini.model.width() + 12, 6)
        self.assertLess(point.x(), mini.details.width())
        before = mini.pos()
        with patch.object(mini, 'choose_model') as menu:
            QTest.mousePress(mini.details, Qt.LeftButton, pos=point)
            self.assertIsNotNone(mini._drag_offset)
            delta = QPoint(15, 12)
            global_point = mini.details.mapToGlobal(point) + delta
            event = QMouseEvent(QEvent.MouseMove, QPointF(point + delta), QPointF(global_point),
                                Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
            QApplication.sendEvent(mini.details, event)
            self.assertEqual(mini.pos(), before + delta)
            QTest.mouseRelease(mini.details, Qt.LeftButton, pos=point)
            menu.assert_not_called()

    def test_model_menu_second_activation_closes_and_next_activation_opens(self):
        mini = self.mini()
        observed = []
        def toggle():
            observed.append(mini._model_menu.isVisible())
            mini.choose_model()
        for _ in range(2):
            QTimer.singleShot(0, toggle)
            mini.choose_model()
            self.assertIsNone(mini._model_menu)
        self.assertEqual(observed, [True, True])

    def test_popup_outside_press_suppresses_replayed_open_click(self):
        mini = self.mini()
        suppressed = []
        def outside_click():
            menu = mini._model_menu
            point = menu.mapFromGlobal(mini.model.mapToGlobal(mini.model.rect().center()))
            self.assertFalse(menu.rect().contains(point))
            QTest.mousePress(menu, Qt.LeftButton, pos=point)
            suppressed.append(menu.testAttribute(Qt.WA_NoMouseReplay))
            QTest.mouseRelease(menu, Qt.LeftButton, pos=point)
        QTimer.singleShot(0, outside_click)
        mini.choose_model()
        self.assertEqual(suppressed, [True])
        self.assertIsNone(mini._model_menu)

    def test_avatar_release_without_matching_press_does_not_reopen_menu(self):
        mini = self.mini()
        with patch.object(mini, 'choose_model') as menu:
            QTest.mouseRelease(mini.avatar, Qt.LeftButton)
            menu.assert_not_called()
            QTest.mouseClick(mini.avatar, Qt.LeftButton)
            menu.assert_called_once()

    def test_language_theme_and_previews(self):
        mini = self.mini()
        output = Path(os.environ['TEMP']).parent / 'mini-preview'
        output.mkdir(exist_ok=True)
        for dark in (False, True):
            set_dark(dark)
            for index, lang in enumerate(SUPPORTED_LANGUAGES):
                self.window.on_language_changed(index, persist=False)
                mini.sync()
                self.app.processEvents()
                for button in mini.buttons.values():
                    self.assertGreaterEqual(button.width(), button.fontMetrics().horizontalAdvance(button.text()) + 10)
                self.assertEqual(mini.avatar.mapTo(mini, QPoint()).y(), 24)
                self.assertAlmostEqual(mini.logo.geometry().center().x(), mini.width()/2, delta=1)
                self.assertAlmostEqual(mini.volume_button.geometry().center().x(), mini.width()/2, delta=1)
                mini.grab().save(str(output / ('mini-%s-%s.png' % (lang, dark))))

    def test_volume_popup_does_not_resize_or_persist_hover(self):
        mini = self.mini()
        geometry = mini.geometry()
        before = dict(self.window.ui_state.get('mini_window', {}))
        mini.volume_button.click()
        self.assertTrue(mini.volume_button.panel.isVisible())
        self.assertTrue(mini.volume_button.panel.isWindow())
        self.assertEqual(mini.geometry(), geometry)
        mini.volume_button.click()
        self.assertEqual(mini.geometry(), geometry)
        self.assertEqual(self.window.ui_state.get('mini_window', {}), before)

    def test_settings_open_on_mini_and_return_without_showing_main(self):
        mini = self.mini()
        from program_settings import ProgramSettingsDialog
        for finish in ('reject', 'accept', 'close'):
            observations = []
            def create(window, parent=None):
                dialog = ProgramSettingsDialog(window, parent=parent)
                def inspect_and_close():
                    observations.append((dialog.parentWidget() is mini,
                                         dialog.window is self.window,
                                         self.window.isVisible(), mini.isVisible(),
                                         QApplication.activeModalWidget() is dialog))
                    getattr(dialog, finish)()
                    # Safety close in case acceptance fails; assertions run outside the event callback.
                    if dialog.isVisible():
                        from PySide6.QtWidgets import QDialog
                        QDialog.reject(dialog)
                QTimer.singleShot(0, inspect_and_close)
                return dialog
            with patch('program_actions.ProgramSettingsDialog', side_effect=create), \
                    patch.object(self.window, 'show', wraps=self.window.show) as main_show, \
                    patch.object(self.window.hotkeys, 'suspend', wraps=self.window.hotkeys.suspend) as suspend, \
                    patch.object(self.window.hotkeys, 'resume', wraps=self.window.hotkeys.resume) as resume:
                mini.open_settings()
                main_show.assert_not_called()
                self.assertTrue(suspend.called)
                self.assertTrue(resume.called)
            self.assertEqual(observations, [(True, True, False, True, True)])
            self.assertTrue(self.window._mini_mode)
            self.assertTrue(mini.isVisible())
            self.assertFalse(self.window.isVisible())

    def test_settings_constructor_failure_restores_hotkeys_and_mini(self):
        mini = self.mini()
        with patch('program_actions.ProgramSettingsDialog', side_effect=RuntimeError('fixture')), \
                patch.object(self.window.hotkeys, 'resume') as resume:
            with self.assertRaises(RuntimeError):
                mini.open_settings()
            resume.assert_called_once()
        self.assertTrue(mini.isVisible())
        self.assertFalse(self.window.isVisible())

    def test_settings_modal_guard_and_normal_main_parent(self):
        mini = self.mini()
        with patch.object(QApplication, 'activeModalWidget', return_value=object()), \
                patch('program_actions.ProgramSettingsDialog') as constructor:
            mini.open_settings()
            constructor.assert_not_called()
        self.window.leave_mini_mode()
        with patch('program_actions.ProgramSettingsDialog') as constructor:
            self.window.open_program_settings()
            constructor.assert_called_once_with(self.window)

    def test_route_button_hover_does_not_open_volume_or_toggle(self):
        from PySide6.QtGui import QEnterEvent
        mini = self.mini()
        for key in ('output', 'monitor'):
            button = mini.buttons[key]
            before = button.isChecked()
            p = QPointF(button.rect().center())
            self.app.sendEvent(button, QEnterEvent(p, p, p))
            self.assertIsNone(mini.volume_button.panel)
            self.assertEqual(button.isChecked(), before)

    def test_old_volume_expansion_flag_does_not_open_obsolete_panel(self):
        self.window.ui_state['mini_window'] = {'volume_expanded': True}
        mini = self.mini()
        self.assertFalse(hasattr(mini, 'volume_panel'))
        self.assertIsNone(mini.volume_button.panel)
        self.assertEqual(mini.height(), mini.COLLAPSED_HEIGHT)

    def test_latency_is_two_lines_with_fixed_geometry(self):
        mini = self.mini()
        geometry = mini.latency_button.geometry()
        for ms in (-1, 0, 9, 99, 999, 9999, 99999):
            self.window._set_output_delay(ms)
            mini.sync()
            self.app.processEvents()
            self.assertEqual(mini.latency_button.text(), self.window.footer_delay_label.text())
            self.assertEqual(len(mini.latency_button.text().splitlines()), 2)
            self.assertEqual(mini.latency_button.geometry(), geometry)
            for line in mini.latency_button.text().splitlines():
                self.assertLessEqual(mini.latency_button.fontMetrics().horizontalAdvance(line), mini.latency_button.width() - 8)
        self.assertTrue(mini.latency_button.testAttribute(Qt.WA_TransparentForMouseEvents))

    def test_dialog_preparation_does_not_promote_avatar_to_native(self):
        from mini_mode import MiniWindow
        from widgets import AppMessageDialog
        from window_presentation import prepare_window
        mini = MiniWindow(self.window)
        self.addCleanup(mini.deleteLater)
        prepare_window(mini)
        self.assertFalse(mini.avatar.testAttribute(Qt.WA_NativeWindow))
        for dialog in (ProgramSettingsDialog(self.window, parent=mini),
                       AppMessageDialog('パススルー', 'test', mini, confirm=True)):
            self.addCleanup(dialog.deleteLater)
            prepare_window(dialog)
            self.assertFalse(mini.avatar.testAttribute(Qt.WA_NativeWindow))
            self.assertFalse(mini.model.testAttribute(Qt.WA_NativeWindow))
        self.assertTrue(QApplication.testAttribute(Qt.AA_DontCreateNativeWidgetSiblings))






    def test_latency_is_drag_surface_and_error_remains_clickable(self):
        mini = self.mini()
        self.assertTrue(mini.latency_button.testAttribute(Qt.WA_TransparentForMouseEvents))
        point = mini.latency_button.mapTo(mini, mini.latency_button.rect().center())
        target = mini.childAt(point)
        self.assertIsNot(target, mini.latency_button)
        before = mini.pos()
        QTest.mousePress(mini, Qt.LeftButton, pos=point)
        delta = QPoint(12, 8)
        event = QMouseEvent(QEvent.MouseMove, QPointF(point + delta),
                            QPointF(mini.mapToGlobal(point) + delta),
                            Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(mini, event)
        self.assertEqual(mini.pos(), before + delta)
        QTest.mouseRelease(mini, Qt.LeftButton, pos=point)
        self.window._processing_reason = 'test error'
        mini.sync()
        self.assertFalse(mini.latency_button.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertTrue(mini.latency_button.isEnabled())

    def test_central_logo_is_a_drag_surface(self):
        mini = self.mini()
        self.assertTrue(mini.logo.testAttribute(Qt.WA_TransparentForMouseEvents))
        point = mini.logo.mapTo(mini, mini.logo.rect().center())
        self.assertIsNot(mini.childAt(point), mini.logo)
        before = mini.pos()
        QTest.mousePress(mini, Qt.LeftButton, pos=point)
        delta = QPoint(12, 8)
        event = QMouseEvent(QEvent.MouseMove, QPointF(point + delta),
                           QPointF(mini.mapToGlobal(point) + delta),
                           Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
        QApplication.sendEvent(mini, event)
        self.assertEqual(mini.pos(), before + delta)
        QTest.mouseRelease(mini, Qt.LeftButton, pos=point)

    def test_logo_fits_at_fractional_and_high_dpi(self):
        from mini_mode import MiniWindow
        mini = self.mini()
        for dark in (False, True):
            set_dark(dark)
            for scale in (1.0, 1.25, 1.5, 1.75, 2.0, 3.0):
                with patch.object(MiniWindow, 'devicePixelRatioF', return_value=scale):
                    mini.sync()
                    pix = mini.logo.pixmap()
                    self.assertFalse(pix.isNull())
                    # Shared caption renderer uses the 36px canvas with safe
                    # transparent inset already baked into its source image.
                    self.assertGreater(pix.devicePixelRatio(), 0)
                    self.assertLessEqual(pix.deviceIndependentSize().width(), 36)
                    self.assertLessEqual(pix.deviceIndependentSize().height(), 36)
                    self.assertEqual(mini.logo.width(), 36)
                    self.assertLessEqual(pix.deviceIndependentSize().width(), mini.logo.width())

    def test_footer_blank_double_click_enters_mini_without_audio_restart(self):
        self.window.show()
        self.app.processEvents()
        frame = self.window.footer_frame
        point = QPoint(4, 4)
        self.assertIsNone(frame.childAt(point))
        QTest.mouseClick(frame, Qt.LeftButton, pos=point)
        self.assertFalse(getattr(self.window, '_mini_mode', False))
        QTest.mouseDClick(frame, Qt.RightButton, pos=point)
        self.assertFalse(getattr(self.window, '_mini_mode', False))
        backend = self.window.backend_controller
        backend.reset_mock()
        QTest.mouseDClick(frame, Qt.LeftButton, pos=point)
        mini = self.window._mini_window
        self.addCleanup(mini.hide)
        self.assertTrue(self.window._mini_mode)
        self.assertTrue(mini.isVisible())
        self.assertFalse(self.window.isVisible())
        for name in ('start', 'stop', 'shutdown', 'preload', 'update'):
            getattr(backend, name).assert_not_called()

    def test_footer_double_click_excludes_content_and_respects_modal(self):
        self.window.show()
        self.app.processEvents()
        frame = self.window.footer_frame
        with patch.object(self.window, 'enter_mini_mode') as enter:
            for target in (self.window.footer_avatar,
                           self.window.footer_action_button, self.window.footer_mode_switch.output_button):
                point = target.mapTo(frame, target.rect().center())
                event = QMouseEvent(QEvent.MouseButtonDblClick, QPointF(point),
                                   QPointF(frame.mapToGlobal(point)), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
                self.window.eventFilter(frame, event)
            enter.assert_not_called()
            # A genuine gap inside a container still counts as blank space.
            group = self.window.footer_control_group
            point = QPoint(self.window.footer_action_button.width() + 8, group.height() // 2)
            self.assertIsNone(group.childAt(point))
            QTest.mouseDClick(group, Qt.LeftButton, pos=point)
            enter.assert_called_once()
        with patch.object(QApplication, 'activeModalWidget', return_value=object()):
            QTest.mouseDClick(frame, Qt.LeftButton, pos=QPoint(4, 4))
        self.assertFalse(getattr(self.window, '_mini_mode', False))

    def test_footer_text_double_click_enters_mini_but_single_click_does_not(self):
        self.window.show()
        self.app.processEvents()
        with patch.object(self.window, 'enter_mini_mode') as enter:
            for target in (self.window.footer_model_label, self.window.footer_status_label,
                           self.window.footer_inference_label, self.window.footer_io_delay_label,
                           self.window.footer_delay_label):
                enter.reset_mock()
                QTest.mouseClick(target, Qt.LeftButton)
                enter.assert_not_called()
                QTest.mouseDClick(target, Qt.LeftButton)
                enter.assert_called_once()
