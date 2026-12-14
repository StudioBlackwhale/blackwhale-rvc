import ctypes
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

import test_model_settings as fixtures
from PySide6.QtCore import QLockFile, QObject, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtWidgets import QApplication, QSystemTrayIcon
import desktop_integration as desktop
import windows_identity as identity
from ui_i18n import set_language

ROOT = Path(__file__).resolve().parents[1]


class StatusEvents(QObject):
    changed = Signal(str, str, bool)


class TrayTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.window = self.fixture.window
        self.window.tray_notice_seen = True  # Established-user lifecycle tests.
        self.app = self.fixture.app
        old_quit = self.app.quitOnLastWindowClosed()
        self.addCleanup(self.app.setQuitOnLastWindowClosed, old_quit)
        self.addCleanup(set_language, "ja_JP")
        self.window.setWindowIcon(QIcon(str(ROOT / "rvc_ui_layout_prototype" / "app_icon.ico")))
        factory = patch.object(desktop, "QSystemTrayIcon")
        self.tray_class = factory.start()
        self.addCleanup(factory.stop)
        self.tray_class.Trigger = QSystemTrayIcon.Trigger
        self.tray_class.DoubleClick = QSystemTrayIcon.DoubleClick
        self.tray_class.isSystemTrayAvailable.return_value = True
        self.tray = self.tray_class.return_value
        self.tray.icon.return_value = self.window.windowIcon()
        self.tray.isVisible.return_value = True
        self.status_events = StatusEvents(self.window)
        self.status_events.changed.connect(self.window._on_processing_status_changed)
        self.window.backend_controller.processing_status_changed = self.status_events.changed
        self.controller = desktop.TrayController(self.window)
        self.addCleanup(self.controller.shutdown)
        self.window.show()
        self.app.processEvents()
        self.backend = self.window.backend_controller
        self.backend.reset_mock()

    def test_close_hides_without_audio_or_settings_changes(self):
        before = self.window._collect_runtime_state()
        with patch.object(self.window, "_save_ui_state") as save:
            self.assertFalse(self.window.close())
            self.assertFalse(self.window.isVisible())
            self.assertEqual(self.window._collect_runtime_state(), before)
            self.backend.shutdown.assert_not_called()
            self.backend.stop.assert_not_called()
            self.backend.start.assert_not_called()
            save.assert_not_called()

    def test_development_restart_below_exit_in_both_menus(self):
        from types import SimpleNamespace
        from PySide6.QtCore import QPoint
        from mini_mode import MiniWindow
        from widgets import RoundedMenu
        import rvc_ui_layout_prototype.app_environment as environment
        self.window.removeEventFilter(self.controller)
        with patch.object(environment, 'PROFILE', SimpleNamespace(development=True)):
            dev = desktop.TrayController(self.window)
        self.addCleanup(dev.shutdown)
        set_language('ko_KR')
        dev.retranslate()
        actions = dev.menu.actions()
        self.assertIs(actions[actions.index(dev.quit_action) + 1], dev.restart_action)
        self.assertEqual(dev.restart_action.text(), '재시작')
        with patch.object(self.app, 'activeModalWidget', return_value=object()):
            dev._sync_controls()
            self.assertFalse(dev.restart_action.isEnabled())
        # No audio transition or tray opening after the modal closes: the mini
        # menu itself must restore the shared action from its stale disabled state.
        self.assertFalse(dev.restart_action.isEnabled())
        mini = MiniWindow(self.window)
        self.addCleanup(mini.hide)
        collected = []
        def capture(menu, *args):
            collected.extend(menu.actions())
        with patch.object(RoundedMenu, 'exec', capture):
            mini.contextMenuEvent(SimpleNamespace(globalPos=lambda: QPoint()))
        self.assertIs(collected[-1], dev.restart_action)
        self.assertEqual(collected[-2].text(), '완전 종료')
        self.assertTrue(dev.restart_action.isEnabled())
        with patch.object(self.app, 'activeModalWidget', return_value=object()), patch.object(RoundedMenu, 'exec', capture):
            mini.contextMenuEvent(SimpleNamespace(globalPos=lambda: QPoint()))
            self.assertFalse(dev.restart_action.isEnabled())
        with patch.object(RoundedMenu, 'exec', capture):
            mini.contextMenuEvent(SimpleNamespace(globalPos=lambda: QPoint()))
        self.assertTrue(dev.restart_action.isEnabled())
        with patch.object(self.app, 'quit'):
            dev.restart_action.trigger()
        self.assertTrue(dev.restart_requested)
        self.backend.shutdown.assert_called_once()

    def test_release_has_no_restart_action(self):
        from types import SimpleNamespace
        import rvc_ui_layout_prototype.app_environment as environment
        with patch.object(environment, 'PROFILE', SimpleNamespace(development=False)):
            release = desktop.TrayController(self.window)
        self.addCleanup(release.shutdown)
        self.assertIsNone(release.restart_action)
        with patch.object(release, 'quit') as quit:
            release.restart()
            quit.assert_not_called()

    def test_first_tray_close_shows_notice_only_once_and_persists(self):
        self.window.tray_notice_seen = False
        with patch('widgets.AppMessageDialog.exec', return_value=1) as notice:
            self.window.close()
            self.assertTrue(self.window.tray_notice_seen)
            self.controller.restore()
            self.window.close()
            notice.assert_called_once()
        import json
        self.assertTrue(json.loads(fixtures.main_window.UI_STATE_PATH.read_text())['tray_notice_seen'])

    def test_repeated_hide_restore_preserves_running_conversion(self):
        self.window.is_converting = True
        self.backend.is_running = True
        for _ in range(4):
            self.window.close()
            self.controller.restore()
            self.assertTrue(self.window.isVisible())
            self.assertTrue(self.window.is_converting)
        self.backend.shutdown.assert_not_called()
        self.backend.stop.assert_not_called()
        self.backend.start.assert_not_called()

    def test_restore_unminimizes_and_preserves_maximized_state(self):
        self.window.setWindowState(Qt.WindowMaximized | Qt.WindowMinimized)
        self.controller.restore()
        self.assertFalse(self.window.windowState() & Qt.WindowMinimized)
        self.assertTrue(self.window.windowState() & Qt.WindowMaximized)

    def test_tray_click_restores_but_context_click_does_not(self):
        with patch.object(self.controller, "restore") as restore:
            self.controller._activated(QSystemTrayIcon.Context)
            restore.assert_not_called()
            self.controller._activated(QSystemTrayIcon.Trigger)
            self.controller._activated(QSystemTrayIcon.DoubleClick)
            self.assertEqual(restore.call_count, 2)

    def test_menu_open_restores_window(self):
        self.window.close()
        self.controller.show_action.trigger()
        self.assertTrue(self.window.isVisible())

    def test_full_exit_uses_original_shutdown_once(self):
        with patch.object(self.app, "quit") as quit_app, patch.object(self.window.hotkeys, "close") as hotkeys:
            self.controller.quit_action.trigger()
            self.backend.shutdown.assert_called_once()
            hotkeys.assert_called_once()
            quit_app.assert_called_once()
            self.controller.shutdown()
            self.backend.shutdown.assert_called_once()
        self.assertFalse(self.window.isVisible())

    def test_quit_while_hidden_still_shuts_down(self):
        self.window.close()
        with patch.object(self.app, "quit"):
            self.controller.quit()
        self.backend.shutdown.assert_called_once()

    def test_no_tray_falls_back_to_normal_close(self):
        self.tray_class.isSystemTrayAvailable.return_value = False
        self.assertTrue(self.window.close())
        self.backend.shutdown.assert_called_once()
        self.assertTrue(self.app.quitOnLastWindowClosed())

    def test_missing_icon_cannot_hide_an_unreachable_app(self):
        self.tray.icon.return_value = QIcon()
        self.assertTrue(self.window.close())
        self.backend.shutdown.assert_called_once()

    def test_system_session_shutdown_is_not_intercepted(self):
        with patch.object(self.app, "isSavingSession", return_value=True):
            self.assertTrue(self.window.close())
        self.backend.shutdown.assert_called_once()

    def test_menu_language_tracks_current_ui_language(self):
        for language, show, quit_text in (("ko_KR", "창 열기", "완전 종료"),
                                         ("ja_JP", "ウィンドウを表示", "完全に終了")):
            set_language(language)
            self.controller.menu.aboutToShow.emit()
            self.assertEqual(self.controller.show_action.text(), show)
            self.assertEqual(self.controller.quit_action.text(), quit_text)

    def test_menu_uses_shared_white_navy_palette(self):
        css = self.controller.menu.styleSheet()
        from design_tokens import BORDER_2
        for color in (desktop.WHITE, desktop.PRIMARY_LIGHT, desktop.TEXT, BORDER_2):
            self.assertIn(color, css)
        self.assertIn("QMenu::item:selected", css)
        self.assertIn("QMenu::indicator", css)

    def test_native_checkmark_distinguishes_on_off_even_when_hovered(self):
        self.window.footer_mode_switch.set_mode("raw")
        menu = self.controller.menu
        menu.ensurePolished()
        menu.adjustSize()
        menu.show()
        self.addCleanup(menu.hide)
        for selected in (None, self.controller.output_action, self.controller.monitor_action):
            menu.setActiveAction(selected)
            self.app.processEvents()
            pixels = menu.grab().toImage()
            for action in (self.controller.output_action, self.controller.monitor_action):
                rect = menu.actionGeometry(action)
                background = desktop.PRIMARY_LIGHT if action is selected else desktop.WHITE
                ink = [(x, y) for x in range(rect.left() + 8, rect.left() + 29)
                       for y in range(rect.center().y() - 8, rect.center().y() + 9)
                       if pixels.pixelColor(x, y).name().upper() != background]
                if action.isChecked():
                    self.assertTrue(ink, "ON must contain a visible checkmark")
                    self.assertLess(len(ink), 100, "Use a checkmark, not a filled square")
                    self.assertGreaterEqual(min(x for x, y in ink) - rect.left(), 10)
                    self.assertGreaterEqual(min(y for x, y in ink) - rect.top(), 8)
                else:
                    self.assertEqual(ink, [], "OFF must not show a checkmark, including on hover")

    def test_menu_rows_have_inset_padding(self):
        menu = self.controller.menu
        menu.ensurePolished()
        menu.adjustSize()
        menu.show()
        self.addCleanup(menu.hide)
        self.app.processEvents()
        for action in (self.controller.output_action, self.controller.monitor_action):
            rect = menu.actionGeometry(action)
            self.assertGreaterEqual(rect.left(), 8)
            self.assertGreaterEqual(menu.width() - rect.right() - 1, 8)
            self.assertGreaterEqual(rect.height(), 32)

    def test_menu_width_follows_text_in_both_languages(self):
        menu = self.controller.menu
        self.window.footer_mode_switch.set_mode("both")
        for language in (0, 1):
            self.window.language_combo.setCurrentIndex(language)
            self.controller.retranslate()
            menu.ensurePolished()
            menu.adjustSize()
            menu.show()
            self.app.processEvents()
            widths = [menu.fontMetrics().horizontalAdvance(action.text())
                      for action in menu.actions() if not action.isSeparator()]
            self.assertLessEqual(menu.width(), max(widths) + 104)
            for action in menu.actions():
                if not action.isSeparator():
                    # Compact menu: 10/12px text padding + 26px icon/check column.
                    available = menu.actionGeometry(action).width() - 48
                    self.assertGreaterEqual(available, menu.fontMetrics().horizontalAdvance(action.text()))
            menu.hide()


    def test_menu_refresh_is_read_only_and_translated(self):
        before = self.window._collect_runtime_state()
        with patch.object(self.window, "_save_ui_state") as save:
            for language, start, output, monitor in (
                    ("ko_KR", "변환 시작", "출력  ON", "모니터  OFF"),
                    ("ja_JP", "変換開始", "出力  ON", "モニタ  OFF")):
                set_language(language)
                self.controller.menu.aboutToShow.emit()
                self.assertEqual(self.controller.convert_action.text(), start)
                self.assertEqual(self.controller.output_action.text(), output)
                self.assertEqual(self.controller.monitor_action.text(), monitor)
            save.assert_not_called()
        self.backend.update.assert_not_called()
        self.backend.start.assert_not_called()
        self.backend.stop.assert_not_called()
        self.assertEqual(self.window._collect_runtime_state(), before)

    def test_conversion_command_uses_existing_handlers_while_hidden(self):
        self.window.close()
        set_language("ko_KR")
        with patch.object(self.window, "on_start_clicked") as start, patch.object(self.window, "on_stop_clicked") as stop:
            self.controller.convert_action.trigger()
            start.assert_called_once()
            stop.assert_not_called()
            self.assertEqual(self.controller.convert_action.text(), "변환 시작")
            self.status_events.changed.emit("starting", "", True)
            self.controller.convert_action.trigger()
            stop.assert_called_once()
        self.assertFalse(self.window.isVisible())

    def test_conversion_labels_follow_real_status_and_recovery(self):
        set_language("ko_KR")
        for state, can_stop in (("loading", False), ("loading", True),
                                ("starting", True), ("running", True),
                                ("stalled", True), ("error", False), ("idle", False)):
            with self.subTest(state=state, can_stop=can_stop):
                self.status_events.changed.emit(state, "test reason", can_stop)
                self.assertEqual(self.controller.convert_action.text(),
                                 "변환 중지" if can_stop else "변환 시작")
                self.assertEqual(self.controller.status_action.text(), self.window.footer_status_label.text())
                self.assertEqual(self.controller.status_action.toolTip(), "test reason")
                self.assertFalse(self.controller.status_action.isEnabled())
        self.backend.update.assert_not_called()
        self.backend.start.assert_not_called()
        self.backend.stop.assert_not_called()

    def test_routes_toggle_independently_without_start_stop_or_model_changes(self):
        self.backend.is_running = True
        self.window.close()
        before = fixtures.snapshot(self.window._collect_runtime_state())
        for _ in range(3):
            for action, mode in ((self.controller.monitor_action, "both"),
                                 (self.controller.output_action, "monitor"),
                                 (self.controller.monitor_action, "off"),
                                 (self.controller.output_action, "raw")):
                self.backend.reset_mock()
                action.trigger()
                self.assertEqual(self.window.output_mode, mode)
                self.assertEqual(self.window.footer_mode_switch.currentMode(), mode)
                self.assertEqual(self.controller.output_action.isChecked(), mode in ("raw", "both"))
                self.assertEqual(self.controller.monitor_action.isChecked(), mode in ("monitor", "both"))
                self.backend.update.assert_called_once()
                self.backend.start.assert_not_called()
                self.backend.stop.assert_not_called()
                self.assertEqual(fixtures.snapshot(self.window._collect_runtime_state()), before)
        self.assertFalse(self.window.isVisible())

    def test_main_window_route_changes_update_menu_immediately(self):
        for mode in ("both", "off", "monitor", "raw"):
            self.window.footer_mode_switch.set_mode(mode)
            self.assertEqual(self.controller.output_action.isChecked(), mode in ("both", "raw"))
            self.assertEqual(self.controller.monitor_action.isChecked(), mode in ("both", "monitor"))

    def test_modal_dialog_blocks_controls_without_dispatch(self):
        with patch.object(self.app, "activeModalWidget", return_value=self.window):
            self.controller._convert()
            self.controller.output_action.trigger()
            self.controller.monitor_action.trigger()
            for action in (self.controller.convert_action, self.controller.output_action, self.controller.monitor_action):
                self.assertFalse(action.isEnabled())
        self.backend.update.assert_not_called()
        self.backend.start.assert_not_called()
        self.backend.stop.assert_not_called()
        self.assertEqual(self.window.output_mode, "raw")
        self.controller.menu.aboutToShow.emit()
        self.assertTrue(self.controller.convert_action.isEnabled())

    def test_disabled_controls_cannot_be_activated_from_tray(self):
        self.window.footer_action_button.setEnabled(False)
        self.window.footer_mode_switch.output_button.setEnabled(False)
        self.controller.menu.aboutToShow.emit()
        self.controller.convert_action.trigger()
        self.controller.output_action.trigger()
        self.assertFalse(self.controller.convert_action.isEnabled())
        self.assertFalse(self.controller.output_action.isEnabled())
        self.assertEqual(self.window.output_mode, "raw")
        self.backend.start.assert_not_called()
        self.backend.update.assert_not_called()


class SingleInstanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.instances = []
        self.addCleanup(self.close_instances)

    def close_instances(self):
        for instance in self.instances:
            instance.close()
            instance.deleteLater()
        self.app.processEvents()

    def instance(self, project=None):
        instance = desktop.SingleInstance(project or self.root, self.root)
        self.instances.append(instance)
        return instance

    def test_second_launch_activates_first_and_cannot_own_lock(self):
        first = self.instance()
        called = []
        first.restore_requested.connect(lambda: called.append(True))
        self.assertTrue(first.acquire())
        # Exercise a real second process and keep the owner's event loop responsive.
        code = ("import sys; sys.path.insert(0, %r); "
                "from PySide6.QtCore import QCoreApplication; "
                "from desktop_integration import SingleInstance; "
                "app=QCoreApplication([]); instance=SingleInstance(%r, %r); "
                "owned=instance.acquire(); instance.close(); sys.exit(5 if owned else 0)") % (
                    str(ROOT / "rvc_ui_layout_prototype"), str(self.root), str(self.root))
        child = subprocess.Popen([sys.executable, "-B", "-c", code], stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            deadline = time.monotonic() + 15
            while child.poll() is None and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
            out, err = child.communicate(timeout=1)
            self.assertEqual(child.returncode, 0, (out, err))
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate()
        for _ in range(5):
            self.app.processEvents()
        self.assertEqual(called, [True])
        self.assertTrue(first.server.isListening())

    def test_shutdown_releases_lock_for_next_launch(self):
        first = self.instance()
        self.assertTrue(first.acquire())
        first.close()
        self.assertTrue(self.instance().acquire())

    def test_different_installations_do_not_collide(self):
        first = self.instance(self.root / "one")
        second = self.instance(self.root / "two")
        self.assertNotEqual(first.name, second.name)
        self.assertTrue(first.acquire())
        self.assertTrue(second.acquire())

    def test_no_server_does_not_launch_duplicate_or_steal_live_lock(self):
        instance = self.instance()
        lock = QLockFile(str(self.root / (instance.name + ".lock")))
        self.assertTrue(lock.tryLock(0))
        try:
            with self.assertRaises(RuntimeError):
                instance.acquire()
            self.assertFalse(instance.server.isListening())
            self.assertTrue(lock.isLocked())
        finally:
            lock.unlock()

    def test_failed_listen_releases_ownership(self):
        instance = self.instance()
        with patch.object(instance.server, "listen", return_value=False):
            with self.assertRaises(RuntimeError):
                instance.acquire()
        self.assertTrue(self.instance().acquire())

    def test_unknown_ipc_request_does_not_execute_or_restore(self):
        instance = self.instance()
        self.assertTrue(instance.acquire())
        called = []
        instance.restore_requested.connect(lambda: called.append(True))
        socket = QLocalSocket()
        socket.connectToServer(instance.name)
        self.assertTrue(socket.waitForConnected(500))
        socket.write(b"quit\n")
        socket.flush()
        for _ in range(5):
            self.app.processEvents()
        self.assertEqual(called, [])
        socket.abort()

    def test_crashed_process_lock_recovers_without_file_deletion(self):
        instance = self.instance()
        code = "import os; from PySide6.QtCore import QLockFile; lock=QLockFile(%r); assert lock.tryLock(0); os._exit(0)" % str(self.root / (instance.name + ".lock"))
        result = subprocess.run([sys.executable, "-B", "-c", code], timeout=20,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual(result.returncode, 0)
        self.assertTrue(instance.acquire())


class WindowIdentityTests(unittest.TestCase):
    def test_relaunch_uses_original_launcher_and_custom_icon(self):
        values = dict(identity.window_properties(ROOT))
        self.assertEqual(values[5], identity.APP_USER_MODEL_ID)
        expected = 'BlackwhaleRVC.exe' if (ROOT/'BlackwhaleRVC.exe').is_file() else 'start.exe'
        self.assertIn(expected, values[2])
        self.assertNotIn("python", values[2].lower())
        self.assertEqual(values[4], "Blackwhale RVCv2 Client")
        self.assertEqual(values[3], str(ROOT / "rvc_ui_layout_prototype" / identity.TASKBAR_ICON_NAME) + ",0")
        self.assertEqual(identity.window_properties(ROOT)[-1][0], 5)

    def test_taskbar_icon_is_bundled_outlined_variant(self):
        directory = ROOT / "rvc_ui_layout_prototype"
        self.assertFalse(QIcon(str(directory / identity.TASKBAR_ICON_NAME)).isNull())
        self.assertNotEqual((directory / identity.TASKBAR_ICON_NAME).read_bytes(),
                         (directory / "app_icon.ico").read_bytes())

    def test_older_install_without_versioned_icon_uses_original_icon(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            values = dict(identity.window_properties(root))
            self.assertEqual(values[3], str(root / "rvc_ui_layout_prototype" / "app_icon.ico") + ",0")
            self.assertEqual(values[5], identity.APP_USER_MODEL_ID)

    def test_paths_with_spaces_are_quoted(self):
        values = dict(identity.window_properties(ROOT / "folder with spaces"))
        self.assertTrue(values[2].startswith('"'))
        self.assertTrue(values[2].endswith('"'))

    @unittest.skipUnless(sys.platform == "win32", "Windows property store")
    def test_native_window_properties_round_trip(self):
        # Qt offscreen IDs are synthetic; use a hidden native test window.
        user32 = ctypes.windll.user32
        create = user32.CreateWindowExW
        create.argtypes = [ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_wchar_p,
                           ctypes.c_uint32, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                           ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                           ctypes.c_void_p, ctypes.c_void_p]
        create.restype = ctypes.c_void_p
        user32.DestroyWindow.argtypes = [ctypes.c_void_p]
        hwnd = create(0, "STATIC", "RVC identity test", 0, 0, 0, 1, 1, None, None, None, None)
        self.assertTrue(hwnd)
        self.addCleanup(user32.DestroyWindow, hwnd)
        identity.set_window_identity(hwnd, ROOT)
        iid = identity.GUID.parse("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")
        store = ctypes.c_void_p()
        identity._check(ctypes.windll.shell32.SHGetPropertyStoreForWindow(
            hwnd, ctypes.byref(iid), ctypes.byref(store)))
        table = ctypes.cast(store, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        get_value = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p,
                                      ctypes.POINTER(identity.PROPERTYKEY), ctypes.POINTER(identity.PROPVARIANT))(table[5])
        release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])
        try:
            for pid, expected in identity.window_properties(ROOT):
                key = identity.PROPERTYKEY(identity.GUID.parse("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), pid)
                value = identity.PROPVARIANT()
                identity._check(get_value(store, ctypes.byref(key), ctypes.byref(value)))
                try:
                    self.assertEqual(value.vt, 31)
                    self.assertEqual(ctypes.wstring_at(value.data[0]), expected)
                finally:
                    ctypes.windll.ole32.PropVariantClear(ctypes.byref(value))
        finally:
            release(store)

    def test_second_launch_does_not_construct_window_or_load_model(self):
        spec = importlib.util.spec_from_file_location("second_launch_app", ROOT / "rvc_ui_layout_prototype" / "app.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with patch.object(module, "QApplication"), patch.object(module, "SingleInstance") as single, patch.object(module, "MainWindow") as window:
            single.return_value.acquire.return_value = False
            self.assertEqual(module.main(), 0)
            window.assert_not_called()
            single.return_value.close.assert_called_once()
