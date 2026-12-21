import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from tools import audio_elevation as elevation, cable_setup as cable
from test_distribution import FakeApi


class ApprovalRelayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.relay = self.root / 'relay'
        self.relay.mkdir()
        self.api = FakeApi()
        self.wrapper = elevation.ElevatedNames(self.api, self.root)
        self.batch = [dict(e, new_description=e['new_name']) for e in cable.alias_plan(self.api.enumerate_endpoints())]

    def respond(self, result):
        def work():
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                requests = list(self.relay.glob('audio-admin-*.json'))
                if requests:
                    request = requests[0]
                    # A relay request is never observed partially written.
                    self.assertEqual(json.loads(request.read_text()), self.batch)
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
        with patch.dict(os.environ, {'BLACKWHALE_SETUP_APPROVAL_DIR':str(self.relay)}):
            self.wrapper.set_display_names(self.batch)
        self.assertEqual(list(self.relay.iterdir()), [])

    def test_relay_error_is_preserved_without_new_prompt(self):
        self.respond({'status':'error','error':'fixture failure'})
        with patch.dict(os.environ, {'BLACKWHALE_SETUP_APPROVAL_DIR':str(self.relay)}):
            with self.assertRaisesRegex(RuntimeError,'fixture failure'):
                self.wrapper.set_display_names(self.batch)
        reports = list((self.root/'logs').glob('audio-failure-*.json'))
        self.assertEqual(len(reports), 1)
        self.assertIn('fixture failure', reports[0].read_text())

    def test_relay_timeout_does_not_fall_back_to_uac(self):
        with patch.dict(os.environ, {'BLACKWHALE_SETUP_APPROVAL_DIR':str(self.relay)}), patch.object(elevation.time,'monotonic',side_effect=[0,91]):
            with self.assertRaisesRegex(RuntimeError,'90 seconds'):
                self.wrapper.set_display_names(self.batch)

    def test_no_broker_fails_before_settings_or_device_changes(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(PermissionError):
            self.wrapper.set_display_names(self.batch)
        self.assertEqual(self.api.calls, [])
        self.assertFalse((self.root / 'logs').exists())

    def test_unapproved_name_is_never_forwarded(self):
        self.batch[0].update(new_name='other', new_description='other')
        with patch.dict(os.environ, {elevation.BROKER:str(self.relay)}), self.assertRaises(ValueError):
            self.wrapper.set_display_names(self.batch)
        self.assertEqual(list(self.relay.iterdir()), [])

    def test_original_name_must_match_last_verified_transaction(self):
        before = self.api.enumerate_endpoints()
        self.respond({'status':'ok'})
        with patch.dict(os.environ, {elevation.BROKER:str(self.relay)}):
            self.wrapper.set_display_names(self.batch)
        for change in self.batch:
            self.api.set_display_name(change['id'], change['new_name'])
        restored = [dict(self.api.enumerate_endpoints()[0], new_name=before[0]['name'],
                         new_description=before[0]['description'])]
        self.wrapper._validate(restored)
        restored[0]['new_name'] = 'different'
        with self.assertRaises(ValueError):
            self.wrapper._validate(restored)
