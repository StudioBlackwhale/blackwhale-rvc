import ctypes
import unittest
from unittest.mock import Mock, patch
from tools import audio_elevation as elevation


class ElevationTransportTests(unittest.TestCase):
    def test_wide_character_request_and_process_handle_lifetime(self):
        shell, kernel = Mock(), Mock()
        def launch(info):
            value=info._obj
            self.assertEqual(value.cbSize,112 if ctypes.sizeof(ctypes.c_void_p)==8 else 60)
            self.assertEqual(value.lpVerb,'runas')
            self.assertEqual(value.lpFile,'C:\\사용자 폴더\\BlackwhaleRVC.exe')
            self.assertIn('audio-admin-한글.json',value.lpParameters)
            value.hProcess=123
            return 1
        def status(handle,code):
            code._obj.value=0
            return 1
        shell.ShellExecuteExW.side_effect=launch
        kernel.GetExitCodeProcess.side_effect=status
        with patch.object(elevation.c,'WinDLL',side_effect=[shell,kernel]):
            self.assertEqual(elevation.run_elevated('C:\\사용자 폴더\\BlackwhaleRVC.exe',
                ['-B','C:\\도구\\audio_elevation.py','C:\\사용자 폴더\\audio-admin-한글.json']),0)
        kernel.WaitForSingleObject.assert_called_once_with(123,0xffffffff)
        kernel.CloseHandle.assert_called_once_with(123)

    def test_cancel_does_not_wait_for_a_missing_child(self):
        shell=Mock();shell.ShellExecuteExW.return_value=0
        with patch.object(elevation.c,'WinDLL',return_value=shell) as dll, patch.object(elevation.c,'get_last_error',return_value=1223):
            with self.assertRaises(PermissionError):elevation.run_elevated('C:\\App.exe',[])
        self.assertEqual(dll.call_count,1)

    def test_failed_child_exit_is_returned_and_handle_closed(self):
        shell,kernel=Mock(),Mock()
        def launch(info):info._obj.hProcess=456;return 1
        def status(handle,code):code._obj.value=1;return 1
        shell.ShellExecuteExW.side_effect=launch
        kernel.GetExitCodeProcess.side_effect=status
        with patch.object(elevation.c,'WinDLL',side_effect=[shell,kernel]):
            self.assertEqual(elevation.run_elevated('C:\\App.exe',[]),1)
        kernel.CloseHandle.assert_called_once_with(456)
