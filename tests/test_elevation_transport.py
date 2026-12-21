"""No elevated Python fallback, and release the alias lock on every exit."""
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from tools import audio_elevation as elevation, cable_setup as cable
from tools import windows_audio_endpoints as native


class ElevationTransportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.report = self.root / 'report.json'

    def test_request_file_is_never_executed_as_an_admin_command(self):
        request = self.root / 'audio-admin-한글.json'
        request.write_text('[]')
        with patch.object(sys, 'argv', ['worker', str(request)]), self.assertRaises(SystemExit):
            runpy.run_path(str(elevation.__file__), run_name='__main__')
        self.assertFalse(request.with_suffix('.result.json').exists())
        self.assertFalse(hasattr(native, 'set_display_name'))
        self.assertFalse(hasattr(elevation, 'run_elevated'))

    def invoke(self):
        with patch.object(sys, 'argv', ['setup', 'alias', '--report', str(self.report)]), \
                patch.dict(sys.modules, windows_audio_endpoints=Mock(), audio_elevation=elevation):
            return cable.main()

    def test_standalone_alias_does_not_even_open_the_profile(self):
        with patch.dict(os.environ, {'LOCALAPPDATA':str(self.root)}, clear=True):
            self.assertEqual(self.invoke(), 1)
        self.assertIn('official setup wizard', json.loads(self.report.read_text())['error'])
        self.assertEqual(list(self.root.iterdir()), [self.report])

    def test_failed_setup_releases_single_writer_lock(self):
        lock = Mock()
        with patch.dict(os.environ, {'LOCALAPPDATA':str(self.root), elevation.BROKER:str(self.root)}), \
                patch('PySide6.QtCore.QLockFile', return_value=lock), \
                patch.object(cable, 'ensure_client_closed', side_effect=RuntimeError('fixture')):
            self.assertEqual(self.invoke(), 1)
        lock.unlock.assert_called_once_with()
