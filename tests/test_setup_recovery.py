"""Source contracts for the installer wrapper and native recovery handoff."""
from pathlib import Path
import unittest

BASE = Path(__file__).resolve().parents[1] / 'packaging'
ENGINE = (BASE / 'installer.iss').read_text(encoding='utf-8-sig')
ADMIN = (BASE / 'SetupAdmin.cs').read_text(encoding='utf-8-sig')
WIZARD = (BASE / 'SetupWizard.cs').read_text(encoding='utf-8-sig')


class SetupRecoveryTests(unittest.TestCase):
    def test_legacy_recovery_needs_identity_manifest_and_single_writer(self):
        self.assertIn('SetupMutex=Global\\', ENGINE)
        self.assertIn("if Action = 'prepare' then Args := Args + ' --registered-source'", ENGINE)
        self.assertIn('--uninstall-sha256 {#GetSHA256OfFile(UninstallUI)}', ENGINE)
        self.assertIn("if not FileExists(Folder + '.upgrade-4.0\\state.json')", ENGINE)
        self.assertIn('IsRestorable(phase)', WIZARD)

    def test_resume_never_replaces_payload(self):
        branch = ENGINE.split("if RegisteredUpgrade(Folder, '4.0') then begin", 1)[1].split("    end;", 1)[0]
        self.assertIn("BWRESUME|0", branch)
        self.assertIn("ResumeRegisteredUpgrade(Folder);", branch)
        self.assertTrue(branch.strip().endswith('Exit;'))
        self.assertNotIn("Result := ''", branch)
        self.assertIn("MigrateAt('resume', Folder)", ENGINE)
        self.assertIn('!InstalledClient.CleanupFinished(destination)', WIZARD)
        self.assertIn('!EngineReported(engineLog,"BW-RESUME-OK")', WIZARD)

    def test_admin_and_user_recovery_modes_match(self):
        for script in (WIZARD, ADMIN):
            self.assertIn('/BWRESUME=', script)
        self.assertIn('Flag(config,"resume")&&!Flag(config,"update")', ADMIN)
        self.assertIn('expected.Resume==actual.Resume', WIZARD)
        self.assertIn('expected.Recover==actual.Recover', WIZARD)

    def test_completed_and_failed_rollback_are_distinct(self):
        self.assertIn("else Log('BW-ROLLBACK-OK')", ENGINE)
        self.assertIn('!UpdateMode||EngineReported(engineLog,"BW-ROLLBACK-OK")', WIZARD)
        self.assertIn('PostMessage(ProgressWindow, $802A', ENGINE)
        self.assertIn('m.Msg==0x802A', WIZARD)
        self.assertIn('!AskCancel()||postInstall||finished', WIZARD)

    def test_audio_marker_in_original_user_profile(self):
        self.assertIn('Path.Combine(data,"audio-setup-pending")', WIZARD)
        self.assertIn('Path.Combine(destination,"audio-setup-pending")', WIZARD)
        self.assertGreaterEqual(WIZARD.count('CheckPendingAudio();'), 2)

    def test_protect_user_scope_and_addon_during_removal(self):
        init = ENGINE.split("function InitializeUninstall()", 1)[1]
        self.assertLess(init.index('RemovalBlocked'), init.index('if UninstallSilent then'))
        self.assertIn('if IsAdminInstallMode then begin Result := False; Exit; end;', init)
        self.assertIn('Check.Enabled := not IsAdminInstallMode;', init)
        self.assertIn("AddonRegisteredAt(HKCU64, Folder)", ENGINE)
        self.assertIn("AddonRegisteredAt(HKLM64, Folder)", ENGINE)
        self.assertIn('"cleanup_complete": true', ENGINE)


if __name__ == '__main__':
    unittest.main()
