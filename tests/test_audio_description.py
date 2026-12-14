"""Regression coverage for Windows-composed endpoint names and rejected writes."""
import ctypes
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import nullcontext
from unittest.mock import patch

from tools import audio_elevation as elevation, cable_setup as cable
from tools import windows_audio_endpoints as native
from test_distribution import FakeApi, endpoints


class DerivedApi(FakeApi):
    def set_display_name(self, identifier, name, description=None):
        super().set_display_name(identifier, name, description)
        if not self.ignore:
            item = next(e for e in self.endpoints if e['id'] == identifier)
            item['name'] = item['description'] + ' (VB-Audio Virtual Cable)'


class DescriptionTests(unittest.TestCase):
    def test_old_long_alias_history_migrates_original_route_to_short_alias(self):
        api=DerivedApi()
        history=cable.alias_plan(api.enumerate_endpoints())
        for item in history:
            role=item['new_name'].split(' ',1)[1]
            item['new_name']='Blackwhale RVCv2 Client '+role
            api.set_display_name(item['id'],item['new_name'])
        self.state.write_text(json.dumps(dict(audio_host='Windows WASAPI',audio_output=endpoints()[0]['name'])))
        inventory=lambda:[dict(e,host='Windows WASAPI',index=i) for i,e in enumerate(api.enumerate_endpoints())]
        cable.apply_aliases(api,self.state,self.journal,inventory,history)
        self.assertEqual(json.loads(self.state.read_text())['audio_output'],'Blackwhale Output (VB-Audio Virtual Cable)')

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.state = self.root / 'ui_state.json'
        self.journal = self.root / 'cable-names-test.json'
        self.api = DerivedApi()
        self.plan = cable.alias_plan(self.api.enumerate_endpoints())

    def inventory(self):
        return [dict(e, host='Windows WASAPI', index=i)
                for i, e in enumerate(self.api.enumerate_endpoints())]

    def test_derived_names_migrate_routes_and_repeat_without_writes(self):
        self.state.write_text(json.dumps(dict(audio_host='Windows WASAPI',
            audio_output=endpoints()[0]['name'], pitch=11)))
        cable.apply_aliases(self.api, self.state, self.journal, self.inventory)
        saved = json.loads(self.state.read_text())
        self.assertEqual(saved['audio_output'], 'Blackwhale' + ' Output (VB-Audio Virtual Cable)')
        self.assertEqual(saved['pitch'], 11)
        self.api.calls.clear()
        result = cable.apply_aliases(self.api, self.state, self.journal, self.inventory)
        self.assertEqual(result['status'], 'already_configured')
        self.assertFalse(self.api.calls)

    def test_worker_accepts_derived_names(self):
        elevation.rename_transaction(self.api, [dict(e, new_description=e['new_name']) for e in self.plan])
        self.assertEqual(self.api.endpoints[0]['description'], 'Blackwhale' + ' Output')

    def test_rejected_first_write_is_not_repeated_for_rollback(self):
        self.api.fail_once = 'render'
        with self.assertRaisesRegex(RuntimeError, '^injected endpoint failure$'):
            elevation.rename_transaction(self.api, [dict(e, new_description=e['new_name']) for e in self.plan])
        self.assertEqual(len(self.api.calls), 1)
        self.assertEqual(self.api.endpoints, endpoints())

    def test_partial_failure_restores_only_changed_endpoint(self):
        self.api.fail_once = 'capture'
        with self.assertRaises(RuntimeError):
            elevation.rename_transaction(self.api, [dict(e, new_description=e['new_name']) for e in self.plan])
        self.assertEqual([c[0] for c in self.api.calls], ['render', 'capture', 'render'])
        self.assertEqual(self.api.endpoints, endpoints())

    def test_unconfirmed_write_fails_without_false_rollback_write(self):
        self.api.ignore = True
        with self.assertRaisesRegex(RuntimeError, 'did not confirm'):
            elevation.rename_transaction(self.api, [dict(e, new_description=e['new_name']) for e in self.plan])
        self.assertEqual(len(self.api.calls), 3)

    def test_parent_records_denied_batch_as_unchanged_not_rollback_failed(self):
        api = self.api
        class DeniedBatch(elevation.ElevatedNames):
            def set_display_names(self, items):
                api.fail_once = 'render'
                elevation.rename_transaction(api, items)
        with self.assertRaises(RuntimeError):
            cable.apply_aliases(DeniedBatch(api, self.root), self.state, self.journal, self.inventory)
        self.assertEqual(json.loads(self.journal.read_text())['status'], 'rolled_back')
        self.assertEqual(len(api.calls), 1)

    def test_derived_names_in_interrupted_journal_can_be_recovered(self):
        self.journal.write_text(json.dumps(dict(status='prepared', endpoints=self.plan,
            ui_state_sha256=None, ui_state_original=None)))
        self.api.set_display_name('render', self.plan[0]['new_name'])
        self.api.calls.clear()
        cable.recover_interrupted_aliases(self.api, self.state, self.root)
        self.assertEqual(len(self.api.calls), 1)
        self.assertEqual(self.api.endpoints, endpoints())
        self.assertEqual(json.loads(self.journal.read_text())['status'], 'rolled_back')

    def test_route_failure_restores_original_descriptions_and_settings(self):
        self.state.write_text(json.dumps(dict(audio_host='Windows WASAPI', audio_output=endpoints()[0]['name'])))
        before = self.state.read_bytes()
        with self.assertRaises(ValueError):
            cable.apply_aliases(self.api, self.state, self.journal, lambda: [])
        self.assertEqual(self.api.endpoints, endpoints())
        self.assertEqual(self.state.read_bytes(), before)

    def test_concurrent_edit_is_not_overwritten_during_rollback(self):
        self.api.endpoints[0]['description'] = 'User changed this'
        self.api.endpoints[0]['name'] = 'User changed this (VB-Audio Virtual Cable)'
        self.assertTrue(cable.restore_names(self.api, self.plan))
        self.assertFalse(self.api.calls)
        self.assertEqual(self.api.endpoints[0]['description'], 'User changed this')

    def test_native_writer_only_writes_property_two(self):
        calls = []
        def write(policy, identifier, fx, key, value):
            prop = ctypes.cast(key, ctypes.POINTER(native.PROPERTYKEY)).contents
            variant = ctypes.cast(value, ctypes.POINTER(native.PROPVARIANT)).contents
            calls.append((identifier, prop.pid, ctypes.wstring_at(variant.value[0])))
            return 0
        with patch.object(native, 'com_initialized', return_value=nullcontext()), \
                patch.object(native, 'create', return_value=1), \
                patch.object(native, 'method', return_value=write), patch.object(native, 'release'):
            native.set_display_name('endpoint', 'ignored composed name', 'Description')
        self.assertEqual(calls, [('endpoint', 2, 'Description')])

    def test_rollback_failure_does_not_prevent_other_changed_devices_restoring(self):
        for item in self.plan:
            self.api.set_display_name(item['id'], item['new_name'])
        self.api.calls.clear()
        self.api.fail_once = 'sixteen'
        self.assertTrue(cable.restore_names(self.api, self.plan))
        self.assertEqual([item[0] for item in self.api.calls], ['sixteen', 'capture', 'render'])
        self.assertEqual(self.api.endpoints[:2], endpoints()[:2])

    def test_native_failure_identifies_property_and_endpoint(self):
        with patch.object(native, 'com_initialized', return_value=nullcontext()), \
                patch.object(native, 'create', return_value=1), \
                patch.object(native, 'method', return_value=lambda *args: -2147024891), \
                patch.object(native, 'release'):
            with self.assertRaisesRegex(OSError, 'endpoint=fixture; property=2; administrator='):
                native.set_display_name('fixture', 'Description')
