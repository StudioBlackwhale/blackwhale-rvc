import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import cable_setup as cable
import distribution_setup
import windows_identity


def endpoints():
    return [dict(id='render', direction='render', state=1, adapter=cable.CABLE_ADAPTER,
                 name='CABLE Input (VB-Audio Virtual Cable)', description='CABLE Input', form_factor=1),
            dict(id='capture', direction='capture', state=1, adapter=cable.CABLE_ADAPTER,
                 name='CABLE Output (VB-Audio Virtual Cable)', description='CABLE Output', form_factor=2),
            dict(id='sixteen', direction='render', state=1, adapter=cable.CABLE_ADAPTER,
                 name='CABLE In 16ch (VB-Audio Virtual Cable)', description='CABLE In 16ch', form_factor=2),
            dict(id='headphones', direction='render', state=1, adapter='Other vendor',
                 name='My headphones', description='Headphones', form_factor=1)]


class FakeApi:
    def __init__(self):
        self.endpoints = endpoints()
        self.calls = []
        self.fail_once = None
        self.ignore = False

    def enumerate_endpoints(self):
        return copy.deepcopy(self.endpoints)

    def set_display_name(self, identifier, name, description=None):
        self.calls.append((identifier, name))
        if identifier == self.fail_once:
            self.fail_once = None
            raise OSError('injected endpoint failure')
        if self.ignore:
            return
        device = next(item for item in self.endpoints if item['id'] == identifier)
        device['name'] = name
        device['description'] = name if description is None else description


def inventory():
    return [dict(name=cable.ALIAS_PREFIX + ' Output', direction='render', host='Windows WASAPI', index=18),
            dict(name=cable.ALIAS_PREFIX + ' Mic', direction='capture', host='Windows WASAPI', index=19),
            dict(name=cable.ALIAS_PREFIX + ' Output', direction='render', host='MME', index=3)]


class CableDecisionTests(unittest.TestCase):
    def test_absent_driver_is_installable(self):
        self.assertEqual(cable.installation_action([], False), 'install')

    def test_existing_driver_is_not_installed_again(self):
        self.assertEqual(cable.installation_action(endpoints(), False), 'reuse')

    def test_service_without_endpoint_is_reused_not_reinstalled(self):
        self.assertEqual(cable.installation_action([], True), 'reuse')
        with self.assertRaisesRegex(ValueError, 'Reboot'):
            cable.alias_plan([])

    def test_disabled_endpoint_still_means_installed(self):
        devices = endpoints()
        for item in devices:
            item['state'] = 2
        self.assertEqual(cable.installation_action(devices, False), 'reuse')

    def test_similar_named_device_and_other_cable_are_not_renamed(self):
        devices = [dict(endpoints()[0], adapter='VB-Audio Cable A'),
                   dict(endpoints()[1], adapter='My CABLE Output')]
        self.assertEqual(cable.installation_action(devices, False), 'install')
        with self.assertRaises(ValueError):
            cable.alias_plan(devices)

    def test_plan_includes_three_roles_but_not_physical_devices(self):
        plan = cable.alias_plan(endpoints())
        self.assertEqual([item['new_name'] for item in plan],
                         [cable.ALIAS_PREFIX + ' Output', cable.ALIAS_PREFIX + ' Mic', cable.ALIAS_PREFIX + ' 16ch'])
        self.assertTrue(all(len(item['new_name']) <= 31 for item in plan))

    def test_duplicate_role_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Multiple'):
            cable.alias_plan(endpoints() + [dict(endpoints()[0], id='duplicate')])

    def test_unknown_form_factor_is_rejected(self):
        devices = endpoints()
        devices[0]['form_factor'] = 999
        with self.assertRaisesRegex(ValueError, 'Unrecognized'):
            cable.alias_plan(devices)

    def test_partial_install_is_not_renamed(self):
        with self.assertRaisesRegex(ValueError, 'Reboot'):
            cable.alias_plan(endpoints()[1:])


class AliasTransactionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.state_path = self.root / 'ui_state.json'
        self.journal = self.root / 'journal.json'
        self.api = FakeApi()
        self.state = {'audio_host': 'Windows WASAPI', 'audio_output': endpoints()[0]['name'],
                      'audio_output_index': 2, 'audio_input': 'Actual microphone', 'audio_input_index': 1,
                      'audio_monitor': 'Headphones', 'audio_monitor_host': 'MME', 'audio_monitor_index': 3,
                      'preset_id': 'private-model-id', 'pitch': 7, 'block_time': 0.5,
                      'monitor_enabled': False, 'monitor_volume': 0.17, 'unknown_future_field': {'keep': True}}
        self.before = json.dumps(self.state, ensure_ascii=False).encode('utf-8')
        self.state_path.write_bytes(self.before)

    def apply(self, inventory_fn=inventory):
        return cable.apply_aliases(self.api, self.state_path, self.journal, inventory_fn)

    def test_only_matching_route_changes_all_model_and_other_settings_preserved(self):
        self.apply()
        saved = json.loads(self.state_path.read_text())
        expected = dict(self.state, audio_output=cable.ALIAS_PREFIX + ' Output', audio_output_index=18)
        self.assertEqual(saved, expected)
        self.assertEqual(self.api.endpoints[-1], endpoints()[-1])
        self.assertEqual(json.loads(self.journal.read_text())['ui_state_original'], self.before.decode())

    def test_missing_state_does_not_overwrite_or_export_personal_defaults(self):
        self.state_path.unlink()
        self.apply()
        self.assertFalse(self.state_path.exists())

    def test_corrupt_settings_prevent_any_alias_change(self):
        self.state_path.write_bytes(b'{broken')
        with self.assertRaises(ValueError):
            self.apply()
        self.assertEqual(self.api.calls, [])
        self.assertEqual(self.state_path.read_bytes(), b'{broken')

    def test_non_object_settings_prevent_any_alias_change(self):
        self.state_path.write_bytes(b'[]')
        with self.assertRaises(ValueError):
            self.apply()
        self.assertEqual(self.api.calls, [])

    def test_failed_endpoint_change_rolls_back_all_attempted_names(self):
        self.api.fail_once = 'capture'
        with self.assertRaises(OSError):
            self.apply()
        self.assertEqual(self.api.endpoints, endpoints())
        self.assertEqual(self.state_path.read_bytes(), self.before)

    def test_success_hresult_without_name_readback_is_not_success(self):
        self.api.ignore = True
        with self.assertRaisesRegex(RuntimeError, 'did not confirm'):
            self.apply()
        self.assertEqual(self.state_path.read_bytes(), self.before)

    def test_settings_write_failure_rolls_back_names_and_preserves_bytes(self):
        real_write = cable.atomic_json
        def write(path, value):
            if Path(path) == self.state_path:
                raise OSError('read only')
            real_write(path, value)
        with patch.object(cable, 'atomic_json', side_effect=write), self.assertRaises(OSError):
            self.apply()
        self.assertEqual(self.api.endpoints, endpoints())
        self.assertEqual(self.state_path.read_bytes(), self.before)

    def test_journal_failure_prevents_endpoint_changes(self):
        with patch.object(cable, 'atomic_json', side_effect=OSError('disk full')), self.assertRaises(OSError):
            self.apply()
        self.assertEqual(self.api.calls, [])

    def test_concurrent_settings_change_is_not_overwritten(self):
        def changed():
            self.state_path.write_bytes(b'{"user_edit":1}')
            return inventory()
        with self.assertRaisesRegex(RuntimeError, 'changed during'):
            self.apply(changed)
        self.assertEqual(self.state_path.read_bytes(), b'{"user_edit":1}')
        self.assertEqual(self.api.endpoints, endpoints())

    def test_missing_new_device_on_saved_host_rolls_back(self):
        with self.assertRaisesRegex(ValueError, 'saved audio host'):
            self.apply(lambda: [])
        self.assertEqual(self.api.endpoints, endpoints())

    def test_second_configuration_is_idempotent(self):
        self.apply()
        before = self.state_path.read_bytes()
        self.api.calls.clear()
        self.assertEqual(self.apply()['status'], 'already_configured')
        self.assertEqual(self.api.calls, [])
        self.assertEqual(before, self.state_path.read_bytes())

    def pending_journal(self, status='prepared', after=None):
        path = self.root / 'cable-names-interrupted.json'
        cable.atomic_json(path, dict(status=status, endpoints=cable.alias_plan(endpoints()),
                          ui_state_sha256=cable.state_digest(self.before),
                          ui_state_after_sha256=cable.state_digest(after)))
        return path

    def test_interrupted_partial_alias_is_restored_before_retry(self):
        path = self.pending_journal()
        self.api.set_display_name('render', cable.ALIAS_PREFIX + ' Output')
        cable.recover_interrupted_aliases(self.api, self.state_path, self.root)
        self.assertEqual(self.api.endpoints, endpoints())
        self.assertEqual(self.state_path.read_bytes(), self.before)
        self.assertEqual(json.loads(path.read_text())['status'], 'rolled_back')

    def test_crash_after_settings_commit_is_recognized_without_rollback(self):
        self.apply()
        after = self.state_path.read_bytes()
        path = self.pending_journal('commit_ready', after)
        self.api.calls.clear()
        cable.recover_interrupted_aliases(self.api, self.state_path, self.root)
        self.assertEqual(self.api.calls, [])
        self.assertEqual(self.state_path.read_bytes(), after)
        self.assertEqual(json.loads(path.read_text())['status'], 'committed')

    def test_recovery_never_overwrites_later_user_changes(self):
        self.pending_journal()
        changed = b'{"user_edit": 2}'
        self.state_path.write_bytes(changed)
        with self.assertRaisesRegex(RuntimeError, 'Settings changed'):
            cable.recover_interrupted_aliases(self.api, self.state_path, self.root)
        self.assertEqual(self.api.calls, [])
        self.assertEqual(self.state_path.read_bytes(), changed)

    def test_recovery_does_not_rename_replaced_or_user_renamed_device(self):
        self.pending_journal()
        self.api.endpoints[0]['name'] = 'User custom name'
        with self.assertRaisesRegex(RuntimeError, 'audio device changed'):
            cable.recover_interrupted_aliases(self.api, self.state_path, self.root)
        self.assertEqual(self.api.calls, [])

    def test_unverified_rollback_is_reported(self):
        self.pending_journal()
        self.api.set_display_name('render', cable.ALIAS_PREFIX + ' Output')
        self.api.ignore = True
        with self.assertRaisesRegex(RuntimeError, 'recovery needs attention'):
            cable.recover_interrupted_aliases(self.api, self.state_path, self.root)

    def test_failed_completion_journal_does_not_undo_committed_settings(self):
        write = cable.atomic_json
        def fail_final(path, value):
            if Path(path) == self.journal and value.get('status') == 'committed':
                raise OSError('injected final journal failure')
            write(path, value)
        with patch.object(cable, 'atomic_json', side_effect=fail_final):
            self.apply()
        self.assertEqual(json.loads(self.state_path.read_text())['audio_output'], cable.ALIAS_PREFIX + ' Output')
        self.assertEqual(json.loads(self.journal.read_text())['status'], 'commit_ready')

    def test_ks_saved_pin_name_is_not_changed(self):
        saved = dict(self.state, audio_host='Windows WDM-KS')
        self.state_path.write_text(json.dumps(saved))
        before = self.state_path.read_bytes()
        self.apply()
        self.assertEqual(self.state_path.read_bytes(), before)

    def test_mme_short_name_migrates_on_same_host(self):
        saved = dict(self.state, audio_host='MME', audio_output=endpoints()[0]['name'][:31])
        result = cable.migrate_routes(saved, cable.alias_plan(endpoints()), inventory())
        self.assertEqual(result['audio_output'], cable.ALIAS_PREFIX + ' Output')
        self.assertEqual(result['audio_output_index'], 3)

    def test_unknown_host_and_similar_name_are_untouched(self):
        for saved in (dict(self.state, audio_host='Custom ASIO'), dict(self.state, audio_output='CABLE Input extra')):
            self.assertEqual(cable.migrate_routes(saved, cable.alias_plan(endpoints()), inventory()), saved)


class DistributionBootstrapTests(unittest.TestCase):
    def test_no_pending_marker_has_no_subprocess_or_settings_side_effect(self):
        with tempfile.TemporaryDirectory() as root, patch.object(distribution_setup.subprocess, 'run') as run:
            self.assertIsNone(distribution_setup.finish_pending_audio(root, Path(root) / 'settings'))
            run.assert_not_called()
            self.assertFalse((Path(root) / 'settings').exists())

    def test_failed_completion_does_not_repeat_on_every_launch(self):
        with tempfile.TemporaryDirectory() as root, patch.object(distribution_setup.subprocess, 'run') as run:
            root = Path(root)
            (root / 'audio-setup-pending').write_text('pending')
            run.return_value.returncode = 1
            self.assertIsNotNone(distribution_setup.finish_pending_audio(root, root / 'settings'))
            self.assertFalse((root / 'audio-setup-pending').exists())
            run.reset_mock()
            self.assertIsNone(distribution_setup.finish_pending_audio(root, root / 'settings'))
            run.assert_not_called()

    def test_successful_completion_removes_marker(self):
        with tempfile.TemporaryDirectory() as root, patch.object(distribution_setup.subprocess, 'run') as run:
            root = Path(root)
            (root / 'audio-setup-pending').write_text('pending')
            run.return_value.returncode = 0
            self.assertIsNone(distribution_setup.finish_pending_audio(root, root / 'settings'))
            self.assertFalse((root / 'audio-setup-pending').exists())
            self.assertEqual(run.call_args.args[0][3], 'verify')

    def test_branded_launcher_and_legacy_fallback(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            self.assertIn('start.exe', dict(windows_identity.window_properties(root))[2])
            (root / 'BlackwhaleRVC.exe').touch()
            self.assertIn('BlackwhaleRVC.exe', dict(windows_identity.window_properties(root))[2])
            self.assertEqual(dict(windows_identity.window_properties(root))[4], cable.APP_NAME)
