import unittest
from unittest.mock import PropertyMock, patch
from PySide6.QtTest import QTest
import test_model_settings as fixtures
import test_desktop_integration as desktop
from qt_settle import settle_deferred_deletes
from theme_manager import current, set_dark
from ui_i18n import set_language


class FooterNotificationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        settle_deferred_deletes()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.window = self.fixture.window
        self.app = self.fixture.app
        self.window.show()
        self.window.resize(1180, 900)
        self.app.processEvents()

    def geometry(self):
        self.app.processEvents()
        return [widget.geometry() for widget in (
            self.window.centralWidget(), self.window.content_scroll,
            self.window.footer_frame, self.window.footer_control_group,
            self.window.footer_left_zone, self.window.footer_status_label)]

    def test_save_message_and_timeout_never_shift_layout(self):
        bar = self.window.statusBar()
        for width in (980, 1180, 1440):
            self.window.resize(width, 900)
            before = self.geometry()
            bar.showMessage('Saved successfully', 80)
            self.assertEqual(before, self.geometry())
            self.assertFalse(self.window.footer_notice_label.isHidden())
            self.assertTrue(bar.isHidden())
            QTest.qWait(120)
            self.assertEqual(bar.currentMessage(), '')
            self.assertTrue(self.window.footer_notice_label.isHidden())
            self.assertEqual(before, self.geometry())

    def test_error_has_priority_and_clearing_restores_pending_notice(self):
        before = self.geometry()
        self.window._on_processing_status_changed('error', 'Traceback\nDevice missing', False)
        self.window.statusBar().showMessage('Settings exported')
        detail = self.window.processing_detail_label
        self.assertFalse(detail.isHidden())
        self.assertTrue(self.window.footer_notice_label.isHidden())
        self.assertNotIn('Traceback', detail.toolTip())
        self.assertTrue(detail.toolTip())
        self.assertEqual(before, self.geometry())
        self.window._on_processing_status_changed('idle', '', False)
        self.assertTrue(detail.isHidden())
        self.assertFalse(self.window.footer_notice_label.isHidden())
        self.window.statusBar().clearMessage()
        self.assertTrue(self.window.footer_notice_label.isHidden())
        self.assertEqual(before, self.geometry())

    def test_notice_sits_below_model_status_and_keeps_full_long_text(self):
        text = '<saved path> ' * 50
        self.window.statusBar().showMessage(text)
        self.app.processEvents()
        notice = self.window.footer_notice_label
        status = self.window.footer_status_label
        self.assertGreater(notice.y(), status.geometry().bottom())
        self.assertEqual(notice.x(), status.x())
        self.assertTrue(notice.parentWidget().rect().contains(notice.geometry()))
        self.assertEqual(notice.toolTip(), text)
        self.assertEqual(notice.accessibleName(), text)
        self.assertTrue(notice.text().endswith('\u2026'))

    def test_file_export_notice_does_not_move_footer(self):
        self.window._on_processing_status_changed('error', 'Device missing', False)
        self.window.statusBar().showMessage('Settings exported')
        self.assertTrue(self.window.enter_file_mode())
        self.assertTrue(self.window.footer_notice_label.isHidden())
        notice = self.window.file_notice_label
        for width in (980, 1180, 1440):
            self.window.resize(width, 900)
            before = self.geometry()
            self.window.statusBar().showMessage('2 files exported', 80)
            self.assertEqual(before, self.geometry())
            self.assertFalse(notice.isHidden())
            self.assertTrue(self.window.file_progress_bar.isHidden())
            bar = self.window.file_progress_bar.geometry()
            self.assertEqual(notice.geometry().center(), bar.center())
            self.assertEqual(notice.width(), bar.width())
            self.assertTrue(notice.parentWidget().rect().contains(notice.geometry()))
            QTest.qWait(120)
            self.assertTrue(notice.isHidden())
            self.assertEqual(before, self.geometry())

    def test_file_notice_replaces_bar_only_after_conversion_and_hides_on_mode_exit(self):
        self.assertTrue(self.window.enter_file_mode())
        self.window._file_results = {'done': 0, 'failed': 0, 'total': 2}
        self.window._file_current = 1
        self.window._file_failure = ''
        before = self.geometry()
        with patch.object(type(self.window.file_conversion), 'is_running', new_callable=PropertyMock, return_value=True):
            self.window._render_file_status()
            self.window.statusBar().showMessage('Saved')
            self.assertFalse(self.window.file_progress_bar.isHidden())
            self.assertTrue(self.window.file_notice_label.isHidden())
            self.assertTrue(self.window.footer_notice_label.isHidden())
            self.assertEqual(before, self.geometry())
        self.window._file_results['done'] = 2
        self.window._on_file_conversion_finished(False)
        self.assertTrue(self.window.file_progress_bar.isHidden())
        self.assertFalse(self.window.file_notice_label.isHidden())
        self.assertEqual(self.window.file_notice_label._full_text, self.window.statusBar().currentMessage())
        self.assertEqual(before, self.geometry())
        self.assertTrue(self.window.leave_file_mode())
        self.assertTrue(self.window.file_notice_label.isHidden())

    def test_notices_never_dispatch_audio_settings(self):
        backend = self.window.backend_controller
        backend.reset_mock()
        before = self.window._collect_runtime_state()
        self.window.statusBar().showMessage('Saved')
        self.window.statusBar().clearMessage()
        self.assertEqual(before, self.window._collect_runtime_state())
        backend.update.assert_not_called()
        backend.start.assert_not_called()
        backend.stop.assert_not_called()


class TrayAlignmentTests(unittest.TestCase):
    setUp = desktop.TrayTests.setUp

    def test_app_icon_has_balanced_space_between_item_edge_and_text(self):
        self.addCleanup(set_dark, False)
        menu = self.controller.menu
        self.addCleanup(menu.hide)
        for dark in (False, True):
            set_dark(dark)
            self.controller.show_action.setText('Alignment')
            menu.show()
            self.app.processEvents()
            image = menu.grab().toImage()
            rect = menu.actionGeometry(self.controller.show_action)
            def ink_between(start, end):
                return [x for x in range(start, end)
                        for y in range(rect.top() + 5, rect.bottom() - 5)
                        if image.pixelColor(x, y).name().upper() != current()['BG'].upper()]
            icon = ink_between(rect.left() + 4, rect.left() + 28)
            text = ink_between(rect.left() + 30, rect.right() - 5)
            self.assertTrue(icon)
            self.assertTrue(text)
            left_gap = min(icon) - rect.left()
            right_gap = min(text) - max(icon) - 1
            self.assertLessEqual(abs(left_gap - right_gap), 3, (left_gap, right_gap))
            menu.hide()

    def test_open_window_and_other_action_text_start_in_same_column(self):
        self.addCleanup(set_dark, False)
        menu = self.controller.menu
        self.addCleanup(menu.hide)
        for dark in (False, True):
            set_dark(dark)
            for language in ('ko_KR', 'en_US', 'ja_JP'):
                set_language(language)
                self.controller.retranslate()
                self.assertFalse(self.controller.show_action.icon().isNull())
                self.assertTrue(self.controller.show_action.isIconVisibleInMenu())
                # Identical glyphs isolate text offsets from font bearings.
                for action in (self.controller.show_action, self.controller.mini_action):
                    action.setText('Alignment')
                menu.show()
                self.app.processEvents()
                image = menu.grab().toImage()
                starts = []
                for action in (self.controller.show_action, self.controller.mini_action):
                    rect = menu.actionGeometry(action)
                    ink = [x for x in range(rect.left() + 30, rect.right() - 5)
                           for y in range(rect.top() + 5, rect.bottom() - 5)
                           if image.pixelColor(x, y).name().upper() != current()['BG'].upper()]
                    self.assertTrue(ink)
                    starts.append(min(ink))
                self.assertEqual(starts[0], starts[1], (language, dark, starts))
                menu.hide()
