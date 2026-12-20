"""Exercise only temporary, synthetic installation trees. No installer is started."""
import hashlib
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / 'packaging' / 'upgrade_migration.py'
spec = importlib.util.spec_from_file_location('upgrade_migration', SOURCE)
upgrade = importlib.util.module_from_spec(spec)
spec.loader.exec_module(upgrade)


def rows(files):
    return [dict(path=rel, size=len(data), sha256=hashlib.sha256(data).hexdigest())
            for rel, data in files.items()]


def write(root, files):
    for name, data in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def snapshot(root):
    return {f.relative_to(root).as_posix(): f.read_bytes() for f in root.rglob('*') if f.is_file()}


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / '한글 경로' / 'Blackwhale RVC'
        self.old_manifest = self.base / '3.1.3.json'
        self.manifest = self.base / '4.0.json'
        self.old = {'BlackwhaleRVC.exe': b'old', 'runtime/python.exe': b'old exe',
                    'runtime/python39.dll': b'old DLL', 'runtime/Lib/pkg.py': b'pkg',
                    'runtime-dml/python.exe': b'dml', 'runtime-dml/python39.dll': b'dml DLL',
                    'assets/hubert/hubert_base.pt': b'old hubert', '.env': b'env',
                    'configs/config.json': b'{}', 'tools/common.py': b'common'}
        self.new = {'BlackwhaleRVC.exe': b'new', 'runtime/python.exe': b'new exe',
                    'runtime/python314.dll': b'new DLL', 'runtime/Lib/pkg.py': b'v4',
                    'assets/hubert/hubert_base/model.safetensors': b'new hubert',
                    '.env': b'defaults', 'configs/config.json': b'{}',
                    'tools/common.py': b'common', 'tools/fresh.py': b'fresh'}
        self.personal = {'.env': b'keep env', 'configs/config.json': b'{"pitch":17}',
                         'configs/inuse/config.json': b'{"preset":"F"}',
                         'assets/voices/m.pth': b'user model', 'assets/voices/m.index': b'user index',
                         'voice.pth': b'top-level voice', 'model.index': b'index',
                         'ui_state.json': b'ui', 'presets.json': b'presets',
                         'unins000.exe': b'Inno', 'user-data-location.txt': b'profile'}
        self.cache = {'runtime/Lib/__pycache__/pkg.cpython-39.opt-1.pyc': b'cached'}
        self.old_manifest.write_text(json.dumps(rows(self.old)), encoding='utf-8-sig')
        self.manifest.write_text(json.dumps(rows(self.new)), encoding='utf8')
        write(self.root, self.old | self.personal | self.cache)
        self.original = snapshot(self.root)
        self.job = self.reopen()

    def reopen(self):
        return upgrade.Migration(self.root, self.old_manifest, self.manifest)

    def overlay(self):
        write(self.root, {k: data for k, data in self.new.items() if k not in self.personal})

    def assert_original(self):
        self.assertEqual(snapshot(self.root), self.original)

    def test_plan_is_read_only_and_calculates_remaining_bytes(self):
        plan = self.job.run('plan')
        self.assertEqual(plan['preserved_files'], 2)
        self.assertEqual(plan['logical_bytes'],
                         sum(len(data) for rel, data in self.new.items() if rel not in self.personal))
        self.assertGreaterEqual(plan['allocated_bytes'], plan['logical_bytes'])
        self.assertGreater(plan['directory_reserve_bytes'], 0)
        self.assertGreater(plan['journal_reserve_bytes'], 0)
        self.assertEqual(plan['required_bytes'], plan['allocated_bytes'] +
                         plan['directory_reserve_bytes'] + plan['journal_reserve_bytes']
                         + plan['settings_reserve_bytes'])
        self.assertFalse(self.job.folder.exists())
        self.assert_original()

    def test_success_keeps_user_files_and_preserves_legacy_copy(self):
        self.job.run('prepare')
        self.assertEqual(snapshot(self.root), self.personal)
        self.assertEqual(snapshot(self.job.previous), {k: v for k, v in self.original.items()
                                                       if k not in self.personal})
        self.assertEqual(json.loads(self.job.fixture.read_text(encoding='utf8')),
                         {n: hashlib.sha256(self.personal[n]).hexdigest()
                          for n in ('.env', 'configs/config.json')})
        self.overlay()
        self.assertEqual(self.reopen().run('commit')['phase'], 'committed')
        self.assertEqual(snapshot(self.root), self.new | self.personal)
        with self.assertRaises(ValueError):
            self.reopen().run('rollback')
        self.assertEqual(snapshot(self.root), self.new | self.personal)

    def test_partial_install_cancel_and_retry(self):
        self.job.run('prepare')
        write(self.root, {'runtime/python.exe': b'new exe', 'tools/fresh.py': b'fresh'})
        with self.assertRaises(ValueError):
            self.reopen().run('commit')
        result = self.reopen().run('rollback')
        self.assertEqual(result['phase'], 'rolled_back')
        self.assert_original()
        self.assertEqual(self.reopen().run('rollback'), result)
        self.assertTrue(any((self.job.folder / 'failed').rglob('fresh.py')))
        self.reopen().run('prepare')
        self.overlay()
        self.reopen().run('commit')
        self.assertEqual(snapshot(self.root), self.new | self.personal)

    def test_post_copy_failure_rolls_back_without_overwriting_later_settings(self):
        self.job.run('prepare')
        self.overlay()
        write(self.root, {'.env': b'changed after extraction', 'late.pth': b'late'})
        with self.assertRaises(ValueError):
            self.reopen().run('commit')
        self.reopen().run('rollback')
        self.assertEqual(snapshot(self.root), self.original | {'.env': b'changed after extraction',
                                                               'late.pth': b'late'})

    def test_user_changes_in_failed_payload_require_review_before_rollback(self):
        self.job.run('prepare')
        self.overlay()
        write(self.root, {'tools/common.py': b'modified'})
        active, backup = snapshot(self.root), snapshot(self.job.previous)
        for mode in ('commit', 'rollback'):
            with self.assertRaises(ValueError):
                self.reopen().run(mode)
            self.assertEqual(snapshot(self.root), active)
            self.assertEqual(snapshot(self.job.previous), backup)

    def test_reject_foreign_or_modified_runtime_and_stale_assets(self):
        for name in ('runtime-dml/stray.exe', 'runtime/Lib/__pycache__/notpkg.cpython-39.pyc',
                     'runtime/Lib/pkg.py', 'assets/hubert/hubert_base.pt', 'runtime/python39.dll'):
            with self.subTest(name=name):
                write(self.root, {name: b'bad'})
                before = snapshot(self.root)
                with self.assertRaises(ValueError):
                    self.job.run('prepare')
                self.assertEqual(before, snapshot(self.root))
                self.assertFalse(self.job.folder.exists())
                if name in self.original:
                    write(self.root, {name: self.original[name]})
                else:
                    (self.root / name).unlink()

    def test_reject_new_path_collision_even_if_identical(self):
        write(self.root, {'tools/fresh.py': b'fresh'})
        with self.assertRaises(FileExistsError):
            self.job.run('prepare')
        self.assertFalse(self.job.folder.exists())

    def test_refuse_insufficient_space(self):
        with patch.object(upgrade.shutil, 'disk_usage', return_value=SimpleNamespace(free=0)):
            with self.assertRaises(OSError):
                self.job.run('prepare')
        self.assert_original()
        self.assertFalse(self.job.folder.exists())

    def test_windows_paths_and_duplicate_manifest_rows_rejected(self):
        for rel in ('../outside', 'runtime/x:stream', r'c:\unsafe', '/absolute', 'runtime/AUX',
                    'tools/bad.', 'tools/foo//x', r'RUNTIME\python.exe', 'personal.index',
                    'runtime-dml/python.exe', 'runtime/python39.dll', 'user/presets.json'):
            with self.subTest(rel=rel):
                self.manifest.write_text(json.dumps(rows(self.new | {rel: b'bad'})), encoding='utf8')
                with self.assertRaises(ValueError):
                    self.reopen()
        self.assert_original()

    def test_existing_non_transaction_directory_never_touched(self):
        write(self.job.folder, {'untouched': b'test'})
        with self.assertRaises(ValueError):
            self.job.run('prepare')
        self.assertEqual(snapshot(self.job.folder), {'untouched': b'test'})
        self.assert_original()

    def test_stop_if_manifest_or_config_record_changes(self):
        self.job.run('prepare')
        self.overlay()
        self.manifest.write_text(json.dumps(rows(self.new), indent=2), encoding='utf8')
        with self.assertRaises(ValueError):
            self.reopen().run('rollback')
        record = self.job.fixture.read_bytes()
        self.job.fixture.write_text('{}', encoding='utf8')
        for action in ('commit', 'rollback'):
            with self.assertRaises(ValueError):
                self.job.run(action)
        self.job.fixture.write_bytes(record)
        self.job.run('rollback')
        self.assert_original()

    def test_cannot_prepare_twice(self):
        self.job.run('prepare')
        backup = snapshot(self.job.previous)
        with self.assertRaises(ValueError):
            self.reopen().run('prepare')
        self.assertEqual(backup, snapshot(self.job.previous))
        self.reopen().run('rollback')
        self.assert_original()

    def test_lock_conflict_restores_already_moved_paths(self):
        move = upgrade._move

        def blocked(src, dest, parent):
            if src == self.root / 'runtime-dml':
                raise PermissionError('file in use')
            move(src, dest, parent)

        with patch.object(upgrade, '_move', blocked):
            with self.assertRaises(PermissionError):
                self.job.run('prepare')
        self.assertEqual(self.job._read()['phase'], 'rolled_back')
        self.assert_original()

    def test_interrupt_after_rename_then_recover_from_disk(self):
        move = upgrade._move

        def crash(src, dest, parent):
            move(src, dest, parent)
            if src == self.root / 'runtime':
                raise SystemExit('simulated process interruption')

        with patch.object(upgrade, '_move', crash):
            with self.assertRaises(SystemExit):
                self.job.run('prepare')
        self.assertEqual(self.job._read()['phase'], 'preparing')
        self.reopen().run('rollback')
        self.assert_original()

    def test_interrupt_restore_then_resume(self):
        self.job.run('prepare')
        self.overlay()
        move = upgrade._move

        def crash(src, dest, parent):
            move(src, dest, parent)
            if src == self.job.previous / 'runtime':
                raise SystemExit('interrupted restore')

        with patch.object(upgrade, '_move', crash):
            with self.assertRaises(SystemExit):
                self.job.run('rollback')
        self.assertEqual(self.job._read()['phase'], 'rolling_back')
        self.reopen().run('rollback')
        self.assert_original()

    def test_manual_recovery_retains_truncated_and_untrusted_payloads(self):
        self.job.run('prepare')
        self.overlay()
        suspect = {'runtime/python314.dll': b'truncated', 'runtime/locked.tmp': b'temp',
                   'runtime/voices/a.pth': b'user model', 'tools/common.py': b'changed',
                   'assets/hubert/hubert_base.pt': b'unexpected', 'BlackwhaleRVC.exe': b'cut'}
        personal = {'.env': b'latest', 'voices/late.index': b'keep me'}
        write(self.root, suspect | personal)
        with self.assertRaises((ValueError, FileExistsError)):
            self.reopen().run('rollback')
        result = self.reopen().run('recover')
        self.assertEqual(result['phase'], 'rolled_back')
        self.assertEqual(snapshot(self.root), self.original | personal)
        review = snapshot(Path(result['review']))
        for name, content in suspect.items():
            self.assertEqual(review[name], content)
        self.assertEqual(self.reopen().run('recover'), result)
        self.assertEqual(snapshot(Path(result['review'])), review)

    def test_manual_recovery_refuses_modified_backup_or_link(self):
        self.job.run('prepare')
        self.overlay()
        write(self.job.previous, {'runtime/python39.dll': b'edited backup'})
        active = snapshot(self.root)
        with self.assertRaises(ValueError):
            self.reopen().run('recover')
        write(self.job.previous, {'runtime/python39.dll': b'old DLL'})
        link = self.base / 'outside-model.pth'
        link.hardlink_to(self.root / 'runtime/python314.dll')
        with self.assertRaises(ValueError):
            self.reopen().run('recover')
        self.assertEqual(snapshot(self.root), active)
        self.assertEqual(link.read_bytes(), b'new DLL')

    def test_manual_recovery_interruption_and_resume(self):
        self.job.run('prepare')
        self.overlay()
        write(self.root, {'runtime/partial.tmp': b'partial'})
        move = upgrade._move

        def crash(src, dest, parent):
            move(src, dest, parent)
            if src == self.root / 'runtime':
                raise SystemExit('interrupted review')

        with patch.object(upgrade, '_move', crash):
            with self.assertRaises(SystemExit):
                self.job.run('recover')
        self.assertEqual(self.job._read()['phase'], 'recovering')
        with self.assertRaises(ValueError):
            self.reopen().run('rollback')
        report = self.reopen().run('recover')
        self.assertEqual((Path(report['review']) / 'runtime/partial.tmp').read_bytes(), b'partial')
        self.assert_original()

    def test_commit_retry_revalidates_completed_payload(self):
        self.job.run('prepare')
        self.overlay()
        first = self.reopen().run('commit')
        self.assertEqual(first, self.reopen().run('commit'))
        write(self.root, {'runtime/python314.dll': b'edited after commit'})
        with self.assertRaises(ValueError):
            self.reopen().run('commit')
        with self.assertRaises(ValueError):
            self.reopen().run('recover')

    def test_disk_budget_includes_rounding_and_journal(self):
        with patch.object(upgrade, '_allocation_unit', return_value=65536):
            plan = self.job.run('plan')
            self.assertEqual(plan['allocated_bytes'], 65536 * (len(self.new) - 2))
            free = plan['required_bytes'] - 1
            with patch.object(upgrade.shutil, 'disk_usage', return_value=SimpleNamespace(free=free)):
                with self.assertRaises(OSError):
                    self.job.run('prepare')
        self.assertFalse(self.job.folder.exists())
        self.assert_original()

    def test_hide_legacy_launcher_first_and_restore_it_last(self):
        sequence = []
        move = upgrade._move

        def track(src, dest, parent):
            if src.parent == self.root or dest.parent == self.root:
                sequence.append((src, dest))
            move(src, dest, parent)

        with patch.object(upgrade, '_move', track):
            self.job.run('prepare')
            self.reopen().run('rollback')
        self.assertEqual(sequence[0][0], self.root / 'BlackwhaleRVC.exe')
        self.assertEqual(sequence[-1][1], self.root / 'BlackwhaleRVC.exe')
        self.assert_original()

    def test_restore_missing_setting_but_preserve_later_edits(self):
        self.job.run('prepare')
        self.overlay()
        (self.root / '.env').unlink()
        write(self.root, {'configs/config.json': b'later user input'})
        self.reopen().run('rollback')
        self.assertEqual(snapshot(self.root), self.original | {'configs/config.json': b'later user input'})
        self.assertEqual((self.job.folder / 'settings' / self.job.attempt /
                          'configs/config.json').read_bytes(), self.personal['configs/config.json'])
        notes = list(self.job.folder.glob('settings-*.json'))
        self.assertEqual(len(notes), 1)
        self.assertEqual(json.loads(notes[0].read_text(encoding='utf8')),
                         {'restored_missing': ['.env'], 'retained_user_changes': ['configs/config.json']})

    def test_never_claim_recovery_with_a_damaged_missing_setting_copy(self):
        self.job.run('prepare')
        (self.root / '.env').unlink()
        (self.job.folder / 'settings' / self.job.attempt / '.env').write_bytes(b'bad')
        for mode in ('rollback', 'recover'):
            with self.assertRaises(ValueError):
                self.reopen().run(mode)
        self.assertEqual(self.job._read()['phase'], 'prepared')
        self.assertFalse((self.root / '.env').exists())

    def _commit(self):
        self.job.run('prepare')
        self.overlay()
        self.reopen().run('commit')

    def test_cleanup_only_after_commit_and_never_targets_rollback(self):
        with self.assertRaises(ValueError):
            self.job.run('cleanup')
        self.job.run('prepare')
        self.overlay()
        before = snapshot(self.job.previous)
        with self.assertRaises(ValueError):
            self.reopen().run('cleanup')
        self.assertEqual(snapshot(self.job.previous), before)
        self.reopen().run('rollback')
        with self.assertRaises(ValueError):
            self.reopen().run('cleanup')
        self.assert_original()

    def test_cleanup_authenticated_programs_old_bytecode_and_no_other_trees(self):
        header = b'a\r\r\n' + b'\x00' * 12
        old_cache = {'runtime/Lib/__pycache__/pkg.cpython-39.opt-1.pyc': header + b'compiled',
                     'tools/__pycache__/common.cpython-39.pyc': header + b'compiled'}
        untouched = {'tools/__pycache__/common.cpython-314.pyc': b'new',
                     'tools/__pycache__/other.cpython-39.pyc': header + b'unknown',
                     'tools/__pycache__/common.cpython-39.opt-2.pyc': b'not python'}
        write(self.root, old_cache | untouched)
        self._commit()
        write(self.job.folder, {'failed/keep.tmp': b'failed', 'review/keep.py': b'review'})
        before = snapshot(self.job.folder / 'settings')
        cleanup = self.reopen().run('cleanup')
        self.assertEqual(cleanup['phase'], 'committed')
        self.assertEqual(cleanup['removed_files'], len(self.old) - 2 + len(old_cache))
        self.assertEqual(cleanup['removed_bytes'],
                         sum(len(b) for n, b in self.old.items() if n not in self.personal)
                         + sum(map(len, old_cache.values())))
        self.assertFalse(self.job.previous.exists())
        self.assertEqual(snapshot(self.root), self.new | self.personal | untouched)
        self.assertEqual(snapshot(self.job.folder / 'settings'), before)
        self.assertEqual(snapshot(self.job.folder / 'failed'), {'keep.tmp': b'failed'})
        self.assertEqual(snapshot(self.job.folder / 'review'), {'keep.py': b'review'})
        # If a user later reuses the path, even identical content is off limits.
        write(self.job.previous, self.old)
        self.assertEqual(self.reopen().run('cleanup')['removed_files'], 0)
        self.assertEqual(snapshot(self.job.previous), self.old)
        with self.assertRaises(ValueError):
            self.reopen().run('rollback')

    def test_cleanup_prunes_only_owned_empty_app_cache_directories(self):
        cache = self.root / 'tools/__pycache__'
        unrelated = self.root / 'other/__pycache__'
        unrelated.mkdir(parents=True)
        write(self.root, {'tools/__pycache__/common.cpython-39.pyc': b'a\r\r\n' + b'\x00' * 18})
        self._commit()
        self.reopen().run('cleanup')
        self.assertFalse(cache.exists())
        self.assertTrue(unrelated.is_dir())
        self.assertTrue((cache.parent / 'common.py').is_file())

    def test_retry_removes_app_cache_folder_left_after_interrupted_cleanup(self):
        name = 'tools/__pycache__/common.cpython-39.pyc'
        write(self.root, {name: b'a\r\r\n' + b'\x00' * 18})
        self._commit()
        (self.root / name).unlink()  # Interruption between unlink and rmdir.
        self.reopen().run('resume')
        self.assertFalse((self.root / name).parent.exists())

    def test_cleanup_keeps_unowned_and_modified_backup_files(self):
        old_cache = {'tools/__pycache__/common.cpython-39.pyc': b'a\r\r\n' + b'\x00' * 18}
        write(self.root, old_cache)
        self._commit()
        retained = {'tools/common.py': b'edited', 'runtime/Lib/pkg.py': b'alt',
                    'runtime/Lib/__pycache__/pkg.cpython-39.pyc': b'a\r\r\n' + b'\x00' * 16,
                    'voice.pth': b'user file', 'runtime/other/model.index': b'user index'}
        write(self.job.previous, retained)
        later = {'tools/__pycache__/common.cpython-39.pyc': b'a\r\r\n' + b'\x01' * 18}
        write(self.root, later)
        report = self.reopen().run('cleanup')
        self.assertGreater(report['retained_entries'], 0)
        self.assertEqual(snapshot(self.job.previous), self.cache | retained)
        self.assertEqual(snapshot(self.root), self.new | self.personal | later)

    def test_check_clean_journal_after_an_uninstall(self):
        self._commit()
        with self.assertRaises(ValueError):
            self.reopen().run('verify-clean')
        self.reopen().run('cleanup')
        self.assertTrue(self.reopen().run('verify-clean')['cleanup_complete'])
        self.root.rename(self.base / 'uninstalled')
        with self.assertRaises((ValueError, FileNotFoundError)):
            self.reopen()
        check = upgrade.Migration(self.root, self.old_manifest, self.manifest, allow_removed=True)
        self.assertTrue(check.run('verify-clean')['cleanup_complete'])
        with self.assertRaises(ValueError):
            check.run('cleanup')
        self.assertFalse(self.root.exists())

    def test_cleanup_rechecks_installed_tree_and_settings(self):
        self._commit()
        before = snapshot(self.job.previous)
        for name, data in (('runtime/python.exe', b'edited'), ('.env', b'edited settings')):
            write(self.root, {name: data})
            with self.assertRaises(ValueError):
                self.reopen().run('cleanup')
            self.assertEqual(snapshot(self.job.previous), before)
            write(self.root, {name: (self.new | self.personal)[name]})

    def test_cleanup_refuses_hardlinked_files_before_deleting_anything(self):
        self._commit()
        before = snapshot(self.job.previous)
        outside = self.base / 'shared'
        outside.hardlink_to(self.job.previous / 'runtime/python.exe')
        with self.assertRaises(ValueError):
            self.reopen().run('cleanup')
        self.assertEqual(snapshot(self.job.previous), before)
        self.assertEqual(outside.read_bytes(), self.old['runtime/python.exe'])

    @unittest.skipUnless(upgrade.os.name == 'nt', 'Windows alternate data streams')
    def test_cleanup_preserves_non_default_streams(self):
        self._commit()
        old = self.job.previous / 'tools/common.py'
        stream = Path(str(old) + ':user-note')
        try:
            stream.write_bytes(b'keep this attachment')
        except OSError:
            self.skipTest('The test filesystem has no writable alternate streams')
        self.assertGreater(self.reopen().run('cleanup')['retained_entries'], 0)
        self.assertEqual(stream.read_bytes(), b'keep this attachment')
        self.assertEqual(old.read_bytes(), b'common')

    def test_cleanup_refuses_changed_cache_inventory(self):
        write(self.root, {'tools/__pycache__/common.cpython-39.pyc': b'a\r\r\n' + b'\x00' * 16})
        self._commit()
        before = snapshot(self.job.previous)
        self.job.cache_record.write_text('{}', encoding='utf8')
        with self.assertRaises(ValueError):
            self.reopen().run('cleanup')
        self.assertEqual(snapshot(self.job.previous), before)

    def test_cleanup_can_resume_interrupted_deletion(self):
        self._commit()
        delete = upgrade._delete_bound

        def interrupt(path, expected, before):
            if path.name == 'python39.dll':
                raise PermissionError('simulated sharing violation')
            return delete(path, expected, before)

        with patch.object(upgrade, '_delete_bound', interrupt):
            with self.assertRaises(PermissionError):
                self.reopen().run('cleanup')
        self.assertEqual(self.job._read()['phase'], 'committed')
        self.assertNotIn('cleanup_complete', self.job._read())
        self.assertTrue((self.job.previous / 'runtime/python39.dll').is_file())
        self.assertFalse((self.job.previous / 'tools/common.py').exists())
        self.assertEqual(self.reopen().run('cleanup')['phase'], 'committed')
        self.assertEqual(snapshot(self.job.previous), self.cache)
        self.assertEqual(snapshot(self.root), self.new | self.personal)

    def test_never_target_development_checkout(self):
        write(self.root, {'rvc-build.json': b'{}'})
        with self.assertRaises(ValueError):
            self.reopen()

    def test_reject_links_even_if_original_content_matches(self):
        outside = self.base / 'outside.bin'
        outside.hardlink_to(self.root / 'runtime/python39.dll')
        with self.assertRaises(ValueError):
            self.job.run('prepare')
        self.assertEqual(outside.read_bytes(), b'old DLL')
        self.assert_original()


if __name__ == '__main__':
    unittest.main()
