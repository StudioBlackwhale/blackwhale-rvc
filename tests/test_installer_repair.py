"""Exercise update recovery using isolated synthetic trees, without changing Windows."""
import hashlib
import importlib.util
from pathlib import Path
import re
import unittest
from unittest.mock import patch


BASE = Path(__file__).resolve().parents[1] / 'packaging'
ENGINE = (BASE / 'installer.iss').read_text('utf-8-sig')
WIZARD = (BASE / 'SetupWizard.cs').read_text('utf-8-sig')
spec = importlib.util.spec_from_file_location(
    'repair_fixture', Path(__file__).with_name('test_upgrade_migration.py'))
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)


class RemovalRepairTests(unittest.TestCase):
    def setUp(self):
        self.x = fixture.UpgradeTests()
        self.x.setUp()
        self.addCleanup(self.x.doCleanups)
        self.wrapper = b'4.0 removal wrapper'
        self.digest = hashlib.sha256(self.wrapper).hexdigest()

    def job(self):
        x = self.x
        return fixture.upgrade.Migration(x.root, x.old_manifest, x.manifest,
                                         uninstall_sha256=self.digest)

    def interrupt(self):
        self.job().run('prepare')
        self.x.overlay()
        (self.x.root / 'Uninstall.exe').write_bytes(self.wrapper)

    def test_recheck_completed_update_twice_without_touching_user_or_repeating_cleanup(self):
        self.interrupt()
        self.job().run('commit')
        self.job().run('cleanup')
        (self.x.root / '.env').write_bytes(b'edited after update')
        before = fixture.snapshot(self.x.base)
        with self.assertRaises(ValueError):
            self.job().run('resume')
        for _ in range(2):
            job = self.job()
            with patch.object(job, '_cleanup', side_effect=AssertionError('cleanup repeated')):
                result = job.run('resume', repair_removal=True)
            self.assertTrue(result['already_clean'])
            self.assertEqual(fixture.snapshot(self.x.base), before)

    def test_before_commit_still_verifies_program_before_resuming(self):
        self.interrupt()
        (self.x.root / 'Uninstall.exe').write_bytes(b'wrong wrapper')
        with self.assertRaises(ValueError):
            self.job().run('resume', repair_removal=True)
        self.assertEqual(self.job()._read()['phase'], 'prepared')
        (self.x.root / 'Uninstall.exe').write_bytes(self.wrapper)
        self.job().run('resume', repair_removal=True)
        self.assertTrue(self.job()._read()['cleanup_complete'])

    def test_completed_journal_never_authorizes_different_program_or_wrapper(self):
        self.interrupt()
        self.job().run('resume', repair_removal=True)
        for name in ('Uninstall.exe', 'BlackwhaleRVC.exe'):
            with self.subTest(name=name):
                path = self.x.root / name
                saved = path.read_bytes()
                path.write_bytes(b'wrong')
                with self.assertRaises(ValueError):
                    self.job().run('resume', repair_removal=True)
                path.write_bytes(saved)

    def test_no_repair_without_uninstaller_pin_or_outside_resume(self):
        with self.assertRaises(ValueError):
            self.x.job.run('resume', repair_removal=True)
        with self.assertRaises(ValueError):
            self.job().run('prepare', repair_removal=True)
        self.assertFalse(self.x.job.folder.exists())

    def test_same_publication_step_before_resume_success_and_on_normal_finish(self):
        resume = ENGINE.split('procedure ResumeRegisteredUpgrade(const Folder: String);\n', 1)[1]
        self.assertLess(resume.index("MigrateAt('resume', Folder)"), resume.index("PublishRemoval(Folder, '')"))
        self.assertLess(resume.index("PublishRemoval(Folder, '')"), resume.index("Log('BW-RESUME-OK')"))
        self.assertIn("if Action = 'resume' then Args := Args + ' --repair-removal'", ENGINE)
        self.assertIn('RemovalFailed := not PublishRemoval(', ENGINE)
        self.assertIn('if RemovalFailed then Result := 33', ENGINE)
        self.assertIn('phase=="done"&&!RemovalReady(record.Folder,key)', WIZARD)
        self.assertIn('!InstalledClient.RemovalRegistered(destination,allUsers)', WIZARD)

    def test_fresh_removal_failure_does_not_assume_a_migration_journal(self):
        import json
        values = WIZARD.split('{"removalFresh",new[]{', 1)[1].split('}}', 1)[0]
        messages = json.loads('[' + values + ']')
        self.assertEqual(len(messages), 10)
        self.assertTrue(all('Windows' in msg for msg in messages))
        self.assertEqual(WIZARD.count('T(UpdateMode?"removalIncomplete":"removalFresh")'), 2)
        read = WIZARD.split('static InstalledClient ReadScope(', 1)[1].split('static bool MatchesLauncher', 1)[0]
        self.assertIn('if(phase==""&&!Directory.Exists(record.Folder+".upgrade-4.0")&&!RemovalReady(record.Folder,key))', read)
        self.assertLess(read.index('Problem="removalFresh"'), read.index('record.Resume=true'))

    def test_removal_metadata_guarded_and_quiet_command_is_preserved(self):
        publish = ENGINE.split('function PublishRemoval(', 1)[1].split('end;\n#endif', 1)[0]
        write = publish.index("RegWriteStringValue(HKA, Key, 'UninstallString'")
        for guard in ("RegisteredUpgrade(Folder, '4.0')", "GetSHA256OfFile(Wrapper)",
                      'NativeEngineName(Name)', "ChangeFileExt(Engine, '.dat')",
                      'WriteRemovalMarker(Folder, Name)', 'Actual <> Quiet', 'Actual <> Current'):
            self.assertLess(publish.index(guard), write)
        self.assertNotIn("RegWriteStringValue(HKA, Key, 'QuietUninstallString'", ENGINE)
        self.assertIn("RegQueryStringValue(HKA, Key, 'UninstallString'", publish[write:])

    def test_standalone_has_no_alias_and_never_elevates_an_app_copy(self):
        self.assertNotIn('cablealias', ENGINE.casefold())
        self.assertNotIn("Helper('alias'", ENGINE)
        self.assertNotIn("ShellExec('runas'", ENGINE)
        self.assertIn("if not IsAdminInstallMode or not IsAdmin then", ENGINE)
        self.assertIn("ExtractTemporaryFiles('{app}\\vendor\\VB-CABLE\\*')", ENGINE)
        self.assertIn("GetSHA256OfFile(Installer)", ENGINE)
        self.assertIn('if not ManagedSetup then ConfigureAudio;', ENGINE)
        self.assertIn('aliasCable', WIZARD)

    def test_progress_uses_unsigned_window_and_checks_owner(self):
        self.assertIn('/PROGRESSPID=', WIZARD)
        self.assertIn('unchecked((uint)Handle.ToInt64())', WIZARD)
        self.assertIn('GetWindowThreadProcessId(ProgressWindow, Owner)', ENGINE)
        self.assertIn('Owner = ProgressPid', ENGINE)
        self.assertNotIn('ProgressWindow := StrToIntDef', ENGINE)
        self.assertEqual(ENGINE.count('else if not PostMessage(ProgressWindow,'), 2)

    def test_inno_messages_have_all_supported_translations(self):
        messages = set(re.findall(r"CustomMessage\('(\w+)'\)", ENGINE))
        for language in ('english', 'korean', 'japanese', 'zh_CN', 'zh_TW',
                         'es_ES', 'pt_BR', 'ru_RU', 'fr_FR', 'de_DE'):
            self.assertIn('Name: "' + language + '"; MessagesFile:', ENGINE)
            entries = set(re.findall(r'(?m)^' + language + r'\.(\w+)=.+$', ENGINE))
            self.assertFalse(messages - entries, (language, messages - entries))
        self.assertNotRegex(ENGINE.split('[Code]', 1)[1], '[가-힣]')


if __name__ == '__main__':
    unittest.main()
