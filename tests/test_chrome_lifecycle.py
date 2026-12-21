"""Exercise shutdown and caption events without real key or window registration."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'rvc_ui_layout_prototype')]

from PySide6.QtWidgets import QApplication
import global_hotkeys
import window_chrome


class ChromeLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_close_after_app_shutdown_unregisters_hotkeys_once(self):
        for app in (None, self.app):
            with self.subTest(app_exists=app is not None):
                api = Mock()
                # Avoid installing an event filter in the actual Qt dispatcher.
                with patch.object(global_hotkeys, 'QApplication') as qt:
                    manager = global_hotkeys.GlobalHotkeys(api=api)
                    manager.assign('a', 'Ctrl+Alt+1')
                    identifier = manager.bindings['a'][0]
                    qt.instance.return_value = app
                    qt.closingDown.return_value = True
                    manager.close()
                    manager.close()
                api.unregister.assert_called_once_with(identifier)
                self.assertFalse(manager.dispatch(identifier))
                self.assertFalse(manager.bindings)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows caption messages')
    def test_native_events_reuse_win32_prototypes_and_keep_restore_bounds(self):
        api = window_chrome._user32
        self.assertEqual(api.TrackMouseEvent.argtypes, [ctypes.POINTER(window_chrome._TrackMouse)])
        self.assertEqual(api.TrackMouseEvent.restype, wintypes.BOOL)
        self.assertEqual(api.GetMonitorInfoW.argtypes[1], ctypes.POINTER(window_chrome._MonitorInfo))

        mouse = wintypes.MSG(hWnd=123, message=0x00A0, wParam=9)
        rect = wintypes.RECT(-8, -8, 1928, 1088)
        resize = wintypes.MSG(hWnd=123, message=0x0083, wParam=1, lParam=ctypes.addressof(rect))
        window = SimpleNamespace(_custom_chrome=True, title_bar=Mock(), nativePointerLeftClient=Mock())

        def monitor_info(handle, pointer):
            self.assertEqual(handle, 321)
            info = pointer._obj
            self.assertIs(type(info), window_chrome._MonitorInfo)
            self.assertEqual(info.cbSize, ctypes.sizeof(info))
            info.rcWork = wintypes.RECT(0, 0, 1920, 1080)
            return True

        def send(message):
            result = window_chrome.ChromeWindow.nativeEvent(window, b'windows_generic_MSG', ctypes.addressof(message))
            self.assertEqual(result, (True, 0))

        with patch.object(window_chrome, '_user32') as user:
            user.IsZoomed.return_value = True
            user.MonitorFromWindow.return_value = 321
            user.GetMonitorInfoW.side_effect = monitor_info
            for _ in range(2):
                send(mouse)
                tracking = user.TrackMouseEvent.call_args.args[0]._obj
                self.assertIs(type(tracking), window_chrome._TrackMouse)
                self.assertEqual(tracking.hwndTrack, 123)
                self.assertEqual(tracking.cbSize, ctypes.sizeof(tracking))
                self.assertEqual(tracking.dwFlags, 0x12)
            send(resize)
            self.assertEqual((rect.left, rect.top, rect.right, rect.bottom), (0, 0, 1920, 1080))
            rect.left, rect.top, rect.right, rect.bottom = 80, 60, 880, 860
            send(resize)
            self.assertEqual((rect.left, rect.top, rect.right, rect.bottom), (80, 60, 880, 860))
