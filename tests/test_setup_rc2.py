import copy
import py_compile
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from tools import audio_elevation as elevation, cable_setup as cable, clean_uninstall as cleanup
from test_distribution import FakeApi, endpoints, inventory


class SetupRepairTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name);self.api=FakeApi()
        self.state=self.root/'ui_state.json'
        self.journal=self.root/'cable-names-old.json'
        self.history=cable.alias_plan(endpoints())
        self.journal.write_text(json.dumps(dict(status='rollback_failed',endpoints=self.history,
            ui_state_sha256=None,ui_state_original=None)))
        self.state.write_text(json.dumps(dict(audio_host='Windows WASAPI', audio_output=endpoints()[0]['name'],pitch=11)))

    def test_original_names_and_settings_created_after_failure_can_retry(self):
        history,pending=cable.reconcile_old_journals(self.api,self.root)
        self.assertEqual(len(pending),1)
        cable.apply_aliases(self.api,self.state,self.root/'new.json',inventory,history)
        result=json.loads(self.state.read_text())
        self.assertEqual(result['pitch'],11)
        self.assertEqual(result['audio_output'],'Blackwhale'+' Output')

    def test_already_named_device_migrates_only_route_without_uac(self):
        for e in self.history:self.api.set_display_name(e['id'],e['new_name'])
        self.api.calls.clear()
        history,_=cable.reconcile_old_journals(self.api,self.root)
        cable.apply_aliases(self.api,self.state,self.root/'new.json',inventory,history)
        self.assertFalse(self.api.calls)
        self.assertEqual(json.loads(self.state.read_text())['pitch'],11)
        self.assertEqual(json.loads(self.state.read_text())['audio_output'],'Blackwhale'+' Output')

    def test_mixed_old_and_new_names_can_finish(self):
        self.api.set_display_name('render','Blackwhale'+' Output')
        history,_=cable.reconcile_old_journals(self.api,self.root)
        cable.apply_aliases(self.api,self.state,self.root/'new.json',inventory,history)
        self.assertEqual(json.loads(self.state.read_text())['audio_output'],'Blackwhale'+' Output')

    def test_repeated_failed_journals_do_not_make_route_ambiguous(self):
        (self.root/'cable-names-second.json').write_bytes(self.journal.read_bytes())
        for e in self.history:self.api.set_display_name(e['id'],e['new_name'])
        history,pending=cable.reconcile_old_journals(self.api,self.root)
        self.assertEqual(len(pending),2)
        cable.apply_aliases(self.api,self.state,self.root/'new.json',inventory,history)
        self.assertEqual(json.loads(self.state.read_text())['audio_output'],'Blackwhale'+' Output')

    def test_user_renamed_device_is_not_overwritten(self):
        self.api.set_display_name('render','Custom user name')
        self.api.calls.clear()
        before=self.state.read_bytes()
        with self.assertRaises(RuntimeError):cable.reconcile_old_journals(self.api,self.root)
        self.assertFalse(self.api.calls);self.assertEqual(before,self.state.read_bytes())

    def test_failed_repair_leaves_old_journal_available(self):
        before=self.journal.read_bytes()
        history,_=cable.reconcile_old_journals(self.api,self.root)
        self.api.fail_once='render'
        with self.assertRaises(OSError):cable.apply_aliases(self.api,self.state,self.root/'new.json',inventory,history)
        self.assertEqual(before,self.journal.read_bytes())

    def test_elevated_worker_rejects_other_devices_before_any_mutation(self):
        items=[dict(e,new_name='Name',new_description='Name') for e in endpoints()]
        with self.assertRaises(ValueError):elevation.rename_transaction(self.api,items)
        self.assertFalse(self.api.calls)

    def test_elevated_worker_rolls_back_partial_failure(self):
        before=self.api.enumerate_endpoints()
        self.api.fail_once='capture'
        with self.assertRaises(RuntimeError):
            elevation.rename_transaction(self.api,[dict(e,new_description=e['new_name']) for e in self.history])
        self.assertEqual(before,self.api.enumerate_endpoints())

    def test_elevated_worker_checks_names_after_approval(self):
        self.api.set_display_name('render','Changed');self.api.calls.clear()
        with self.assertRaises(ValueError):
            elevation.rename_transaction(self.api,[dict(e,new_description=e['new_name']) for e in self.history])
        self.assertFalse(self.api.calls)

    def test_uac_cancel_preserves_settings_and_no_device_writes(self):
        before=self.state.read_bytes()
        wrapper=elevation.ElevatedNames(self.api,self.root)
        with patch.object(elevation,'run_elevated',side_effect=PermissionError('UAC cancelled')):
            with self.assertRaises(PermissionError):
                cable.apply_aliases(wrapper,self.state,self.root/'new.json',inventory)
        self.assertEqual(before,self.state.read_bytes())
        self.assertFalse(self.api.calls)
        self.assertEqual(list((self.root/'logs').iterdir()),[])

    def test_concurrent_name_edit_during_elevation_is_not_rolled_back_by_parent(self):
        class ConcurrentApi(elevation.ElevatedNames):
            def set_display_names(inner, items):
                self.api.set_display_name('render','User changed while UAC open')
                raise RuntimeError('Audio device names changed before approval')
        with self.assertRaises(RuntimeError):
            cable.apply_aliases(ConcurrentApi(self.api,self.root),self.state,self.root/'new.json',inventory)
        self.assertEqual(self.api.enumerate_endpoints()[0]['name'],'User changed while UAC open')
        self.assertEqual(len(self.api.calls),1)


class CleanUninstallTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name);self.root=self.base/'install';self.data=self.base/'NewRVCv2 Realtime Client'
        for p in (self.root/'tools',self.root/'configs/inuse',self.data/'logs',self.data/'backups'):
            p.mkdir(parents=True,exist_ok=True)
        for p in (self.root/'tools/clean_uninstall.py',self.root/'.env',self.root/'configs/inuse/config.json',
            self.data/'ui_state.json',self.data/'logs/realtime_backend.log',self.data/'backups/cable-names-20261217-101010-01234567.json'):
            p.write_text('fixture')
        py_compile.compile(str(self.root/'tools/clean_uninstall.py'), doraise=True)

    def test_clean_removes_state_logs_configs_and_cache(self):
        cleanup.clean(self.root,self.data)
        self.assertFalse(self.data.exists())
        self.assertFalse((self.root/'.env').exists())
        self.assertFalse((self.root/'configs/inuse/config.json').exists())
        self.assertFalse((self.root/'tools/__pycache__').exists())

    def test_clean_removes_rotated_logs_numba_cache_and_audio_marker(self):
        (self.data/'cache/numba/pkg').mkdir(parents=True)
        files = [
            *(f'logs/realtime_backend.log.{i}' for i in range(1, 4)),
            *(f'logs/startup_diagnostics.log.{i}' for i in range(1, 3)),
            'audio-setup-pending', 'cache/numba/pkg/f.nbi', 'cache/numba/pkg/f.nbc',
        ]
        for name in files:
            (self.data / name).write_text('x')
        cleanup.clean(self.root,self.data)
        self.assertFalse(self.data.exists())

    def test_clean_preserves_unrelated_cache_files_and_unowned_paths(self):
        keep = [
            'cache/voice.pth', 'cache/other/f.nbi', 'cache/f.nbc', 'cache/other.bin',
            'cache/numba/pkg/metadata.json', 'cache/numba/pkg/notes.txt',
            'cache/numba/pkg/f.nbc.bak', 'cache/numba/pkg/voice.wav',
            'logs/other.log.1', 'logs/startup_diagnostics.log.3', 'realtime_backend.log.1',
            'backups/audio-setup-pending', 'user/logs/realtime_backend.log.1', 'user/notes.json',
        ]
        for name in keep:
            path = self.data / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'keep')
        generated = self.data / 'cache/numba/pkg/f.nbc'
        generated.write_bytes(b'cache')
        cleanup.clean(self.root, self.data)
        self.assertFalse(generated.exists())
        for name in keep:
            with self.subTest(name=name):
                self.assertEqual((self.data / name).read_bytes(), b'keep')

    def test_clean_does_not_follow_reparse_points_in_cache_or_logs(self):
        linked_cache = self.data / 'cache'
        cache_file = linked_cache / 'numba/pkg/f.nbc'
        cache_file.parent.mkdir(parents=True)
        linked_log = self.data / 'logs/realtime_backend.log.1'
        linked_log.write_bytes(b'keep')
        cache_file.write_bytes(b'keep')
        original = cleanup.linked
        with patch.object(cleanup, 'linked',
                          side_effect=lambda p: p in (linked_cache, linked_log) or original(p)):
            cleanup.clean(self.root, self.data)
        self.assertEqual(cache_file.read_bytes(), b'keep')
        self.assertEqual(linked_log.read_bytes(), b'keep')

    def test_models_recordings_and_unknown_user_files_survive(self):
        for name in ('model.pth','model.index','record.wav','custom.bin'):(self.data/name).write_bytes(b'keep')
        (self.root/'model.pth').write_bytes(b'keep')
        cleanup.clean(self.root,self.data)
        for name in ('model.pth','model.index','record.wav','custom.bin'):self.assertEqual((self.data/name).read_bytes(),b'keep')
        self.assertEqual((self.root/'model.pth').read_bytes(),b'keep')

    def test_wrong_data_directory_is_rejected_without_deletion(self):
        with self.assertRaises(ValueError):cleanup.clean(self.root,self.base)
        self.assertTrue((self.data/'ui_state.json').exists())

    def test_no_install_signature_is_rejected(self):
        (self.root/'tools/clean_uninstall.py').unlink()
        with self.assertRaises(ValueError):cleanup.clean(self.root,self.data)
        self.assertTrue((self.data/'ui_state.json').exists())

    def test_linked_data_directory_is_rejected_before_deletion(self):
        original=cleanup.linked
        with patch.object(cleanup,'linked',side_effect=lambda p: p==self.data or original(p)):
            with self.assertRaises(ValueError):cleanup.clean(self.root,self.data)
        self.assertTrue((self.data/'ui_state.json').exists())

    def test_running_other_installation_preserves_data(self):
        from PySide6.QtCore import QLockFile
        lock=QLockFile(str(self.data/'NewRVCv2-0123456789abcdef01234567.lock'))
        self.assertTrue(lock.tryLock(0))
        try:
            with self.assertRaises(RuntimeError):cleanup.clean(self.root,self.data)
            self.assertTrue((self.data/'ui_state.json').exists())
        finally:lock.unlock()
