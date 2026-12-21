"""Recover only verified offline 3.1.3 upgrades. Use synthetic trees exclusively."""
import hashlib
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch


_spec = importlib.util.spec_from_file_location(
    'migration_fixture', Path(__file__).with_name('test_upgrade_migration.py'))
fixture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fixture)
migration = fixture.upgrade


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.x = fixture.UpgradeTests()
        self.x.setUp()
        self.addCleanup(self.x.doCleanups)

    def job(self, **kw):
        x = self.x
        return migration.Migration(x.root, x.old_manifest, x.manifest, **kw)

    def switch_packages(self):
        x = self.x
        x.new['assets/chatterbox/voice.bin'] = b'another build'
        x.manifest.write_text(json.dumps(fixture.rows(x.new)), encoding='utf8')

    def test_interrupted_inno_runtime_temp_is_quarantined_only_on_registered_retry(self):
        x = self.x
        x.job.run('prepare')
        path = 'runtime/Lib/is-P5I54HHCM9.tmp'
        fixture.write(x.root, {path: b'incomplete temporary payload'})
        with self.assertRaises(ValueError):
            self.job().run('rollback')
        self.job(registered_source=True).run('prepare')
        self.assertEqual((x.job.folder / 'failed' / x.job.attempt / path).read_bytes(),
                         b'incomplete temporary payload')
        self.job().run('rollback')
        x.assert_original()

    def test_unknown_runtime_data_still_blocks_automatic_rollback(self):
        x = self.x
        x.job.run('prepare')
        fixture.write(x.root, {'runtime/other/is-P5I54HHCM9.tmp': b'unexpected location'})
        before = fixture.snapshot(x.root)
        with self.assertRaises(ValueError):
            self.job(registered_source=True).run('prepare')
        self.assertEqual(fixture.snapshot(x.root), before)


    def test_first_setting_failure_keeps_old_tree_and_allows_retry(self):
        x = self.x
        with patch.object(x.job, '_copy_setting', side_effect=PermissionError('busy')):
            with self.assertRaises(PermissionError):
                x.job.run('prepare')
        x.assert_original()
        self.assertEqual(x.job._read()['phase'], 'initializing')
        self.assertEqual(self.job().run('plan')['preserved_files'], 2)
        self.assertEqual(self.job().run('prepare')['phase'], 'prepared')
        self.job().run('rollback')
        x.assert_original()

    def test_crash_before_initial_journal_publish_does_not_block_a_new_try(self):
        x = self.x
        with patch.object(migration, '_move', side_effect=SystemExit('power cut')):
            with self.assertRaises(SystemExit):
                x.job.run('prepare')
        self.assertFalse(x.job.folder.exists())
        x.assert_original()
        self.assertEqual(self.job().run('prepare')['phase'], 'prepared')

    def test_registered_source_recovers_power_cut_after_launcher_move(self):
        x = self.x
        move = migration._move

        def crash(source, dest, base):
            move(source, dest, base)
            if source == x.root / 'BlackwhaleRVC.exe':
                raise SystemExit('interrupted')

        with patch.object(migration, '_move', crash):
            with self.assertRaises(SystemExit):
                x.job.run('prepare')
        self.assertFalse((x.root / 'BlackwhaleRVC.exe').exists())
        with self.assertRaises(ValueError):
            self.job().run('prepare')
        self.assertTrue(self.job(registered_source=True).run('prepare')['restored_source'])
        self.job().run('rollback')
        x.assert_original()

    def test_incomplete_state_refuses_another_build_even_on_registered_retry(self):
        x = self.x
        x.job.run('prepare')
        self.switch_packages()
        before = fixture.snapshot(x.job.folder)
        with self.assertRaises(ValueError):
            self.job(registered_source=True).run('prepare')
        self.assertEqual(fixture.snapshot(x.job.folder), before)

    def test_rolled_back_accepts_new_build_after_validation_keeps_history(self):
        x = self.x
        x.job.run('prepare')
        x.overlay()
        self.job().run('rollback')
        backup = fixture.snapshot(x.job.folder / 'settings')
        self.switch_packages()
        orphan = x.job.previous / 'unresolved.bin'
        orphan.write_bytes(b'keep')
        with self.assertRaises(ValueError):
            self.job().run('prepare')
        self.assertEqual(orphan.read_bytes(), b'keep')
        orphan.rename(x.base / 'safe')
        self.job().run('prepare')
        self.assertTrue(set(backup.items()).issubset(fixture.snapshot(x.job.folder / 'settings').items()))
        self.assertTrue(any((x.job.folder / 'history').rglob('state.json')))
        x.overlay()
        self.job().run('commit')

    def test_completed_journal_authorizes_fresh_target_for_other_package(self):
        x = self.x
        x._commit()
        self.job().run('cleanup')
        before = fixture.snapshot(x.job.folder)
        x.root.rename(x.base / 'old')
        self.switch_packages()
        self.assertTrue(self.job(allow_removed=True).run('verify-clean')['cleanup_complete'])
        self.assertEqual(before, fixture.snapshot(x.job.folder))

    def test_uninstaller_restored_on_cancel_and_hash_checked_before_commit(self):
        x = self.x
        old, new = b'legacy uninstaller', b'new 4.0 wrapper'
        digest = hashlib.sha256(new).hexdigest()
        wrapper = x.root / 'Uninstall.exe'
        wrapper.write_bytes(old)
        expected = fixture.snapshot(x.root)
        with patch.object(migration, 'LEGACY_UI', (len(old), hashlib.sha256(old).hexdigest())):
            self.job(uninstall_sha256=digest).run('prepare')
            self.assertFalse(wrapper.exists())
            self.job(uninstall_sha256=digest).run('rollback')
            self.assertEqual(expected, fixture.snapshot(x.root))
            self.job(uninstall_sha256=digest).run('prepare')
            x.overlay()
            wrapper.write_bytes(b'wrong')
            with self.assertRaises(ValueError):
                self.job(uninstall_sha256=digest).run('commit')
            wrapper.write_bytes(new)
            self.job(uninstall_sha256=digest).run('resume')
            self.assertEqual(wrapper.read_bytes(), new)
            self.assertFalse((x.job.previous / wrapper.name).exists())

    def test_unknown_uninstaller_prevents_overwrite(self):
        x = self.x
        (x.root / 'Uninstall.exe').write_bytes(b'private file')
        original = fixture.snapshot(x.root)
        with self.assertRaises(ValueError):
            self.job(uninstall_sha256='0' * 64).run('prepare')
        self.assertEqual(original, fixture.snapshot(x.root))

    def test_resume_after_native_40_registration_and_before_commit(self):
        x = self.x
        x.job.run('prepare')
        with self.assertRaises(ValueError):
            self.job().run('resume')
        x.overlay()
        self.assertEqual(self.job().run('resume')['phase'], 'committed')
        self.assertTrue(self.job().run('verify-clean')['cleanup_complete'])
        with self.assertRaises(ValueError):
            self.job().run('resume')

    def test_resume_preserves_user_edits_after_commit_but_rechecks_binary(self):
        x = self.x
        x._commit()
        fixture.write(x.root, {'.env': b'current setting', 'runtime/python.exe': b'bad'})
        before = fixture.snapshot(x.job.previous)
        with self.assertRaises(ValueError):
            self.job().run('resume')
        self.assertEqual(before, fixture.snapshot(x.job.previous))
        fixture.write(x.root, {'runtime/python.exe': x.new['runtime/python.exe']})
        self.job().run('resume')
        self.assertEqual((x.root / '.env').read_bytes(), b'current setting')

    def test_fresh_install_archives_a_rolled_back_legacy_journal(self):
        x = self.x
        x.job.run('prepare')
        x.overlay()
        self.job().run('rollback')
        self.switch_packages()
        before = fixture.snapshot(x.job.folder)
        with self.assertRaises(ValueError):
            self.job(allow_removed=True).run('verify-clean')
        x.root.rename(x.base / 'retired')
        fixture.write(x.root, {'.env': b'keep', 'configs/config.json': b'{}'})
        report = self.job(allow_removed=True).run('verify-clean')
        self.assertFalse(x.job.folder.exists())
        self.assertEqual(fixture.snapshot(Path(report['archived'])), before)
        self.assertEqual((x.root / '.env').read_bytes(), b'keep')

    def test_fresh_install_archives_abandoned_initialization_only_when_idle(self):
        x = self.x
        with patch.object(x.job, '_copy_setting', side_effect=PermissionError('busy')):
            with self.assertRaises(PermissionError):
                x.job.run('prepare')
        x.root.rename(x.base / 'retired')
        before = fixture.snapshot(x.job.folder)
        with migration._lock(x.job.folder):
            with self.assertRaises(OSError):
                self.job(allow_removed=True).run('verify-clean')
        result = self.job(allow_removed=True).run('verify-clean')
        self.assertEqual(fixture.snapshot(Path(result['archived'])), before)

    def test_fresh_install_refuses_pending_data_links_and_unfinished_state(self):
        x = self.x
        x.job.run('prepare')
        x.root.rename(x.base / 'retired')
        with self.assertRaises(ValueError):
            self.job(allow_removed=True).run('verify-clean')
        (x.base / 'retired').rename(x.root)
        self.job().run('rollback')
        x.root.rename(x.base / 'retired')
        fixture.write(x.job.previous, {'do-not-touch.pth': b'private'})
        with self.assertRaises(ValueError):
            self.job(allow_removed=True).run('verify-clean')
        keep = x.job.previous / 'do-not-touch.pth'
        dest = x.job.folder / 'keep.pth'
        keep.rename(dest)
        (x.base / 'other.pth').hardlink_to(dest)
        with self.assertRaises(ValueError):
            self.job(allow_removed=True).run('verify-clean')
        self.assertEqual(dest.read_bytes(), b'private')

    def test_cleanup_resume_allows_user_deletion_only_after_commit(self):
        x = self.x
        x._commit()
        (x.root / '.env').unlink()
        (x.root / 'configs/config.json').unlink()
        with self.assertRaises(ValueError):
            self.job().run('cleanup')
        self.job().run('resume')
        self.assertTrue(self.job().run('verify-clean')['cleanup_complete'])
        self.assertFalse((x.root / '.env').exists())
        self.assertFalse((x.root / 'configs/config.json').exists())



if __name__ == '__main__':
    unittest.main()
