import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from tools import audio_elevation as elevation


class ApprovalRelayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.relay = self.root / 'relay'
        self.relay.mkdir()
        self.wrapper = elevation.ElevatedNames(object(), self.root)

    def respond(self, result):
        def work():
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                requests = list(self.relay.glob('audio-admin-*.json'))
                if requests:
                    request = requests[0]
                    # A relay request is never observed partially written.
                    self.assertEqual(json.loads(request.read_text()), [{'id':'fixture'}])
                    response = request.with_suffix('.result.json')
                    pending = response.with_suffix('.pending')
                    pending.write_text(json.dumps(result))
                    pending.replace(response)
                    return
                time.sleep(.01)
        thread = threading.Thread(target=work)
        thread.start()
        self.addCleanup(thread.join, 6)

    def test_approved_relay_never_requests_elevation_again(self):
        self.respond({'status':'ok'})
        with patch.dict(os.environ, {'BLACKWHALE_SETUP_APPROVAL_DIR':str(self.relay)}), patch.object(elevation,'run_elevated') as prompt:
            self.wrapper.set_display_names([{'id':'fixture'}])
            prompt.assert_not_called()
        self.assertEqual(list(self.relay.iterdir()), [])

    def test_relay_error_is_preserved_without_new_prompt(self):
        self.respond({'status':'error','error':'fixture failure'})
        with patch.dict(os.environ, {'BLACKWHALE_SETUP_APPROVAL_DIR':str(self.relay)}), patch.object(elevation,'run_elevated') as prompt:
            with self.assertRaisesRegex(RuntimeError,'fixture failure'):
                self.wrapper.set_display_names([{'id':'fixture'}])
            prompt.assert_not_called()
        reports = list((self.root/'logs').glob('audio-failure-*.json'))
        self.assertEqual(len(reports), 1)
        self.assertIn('fixture failure', reports[0].read_text())

    def test_relay_timeout_does_not_fall_back_to_uac(self):
        with patch.dict(os.environ, {'BLACKWHALE_SETUP_APPROVAL_DIR':str(self.relay)}), patch.object(elevation,'run_elevated') as prompt, patch.object(elevation.time,'monotonic',side_effect=[0,91]):
            with self.assertRaisesRegex(RuntimeError,'90 seconds'):
                self.wrapper.set_display_names([{'id':'fixture'}])
            prompt.assert_not_called()

    def test_missing_result_includes_exit_code(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(elevation,'run_elevated',return_value=17):
            with self.assertRaisesRegex(RuntimeError,'exit code 17'):
                self.wrapper.set_display_names([{'id':'fixture'}])

    def test_import_error_is_written_to_result(self):
        request = self.root/'audio-admin-fixture.json'
        request.write_text('[]')
        import builtins
        original = builtins.__import__
        def missing(name, *args, **kwargs):
            if name == 'windows_audio_endpoints':
                raise ModuleNotFoundError('fixture missing dependency')
            return original(name, *args, **kwargs)
        with patch.object(elevation.sys,'argv',['worker',str(request)]), patch.object(builtins,'__import__',side_effect=missing):
            self.assertEqual(elevation.main(), 1)
        result = json.loads(request.with_suffix('.result.json').read_text())
        self.assertIn('fixture missing dependency', result['error'])
        self.assertIn('ModuleNotFoundError', result['traceback'])
