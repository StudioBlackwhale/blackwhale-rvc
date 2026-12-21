"""Build-time Inno contracts. Never launch setup or read the live registry."""
from pathlib import Path
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "packaging" / "installer.iss"


def variant(*symbols):
    """Select the engine's conditional sections without requiring Inno on CI."""
    rows = []
    enabled = [True]
    for line in SOURCE.read_text(encoding="utf-8-sig").splitlines():
        token = line.strip()
        if token.startswith(("#ifdef ", "#ifndef ")):
            op, name = token.split()
            enabled.append(enabled[-1] and ((name in symbols) == (op == "#ifdef")))
        elif token == "#else":
            enabled[-1] = enabled[-2] and not enabled[-1]
        elif token == "#endif":
            enabled.pop()
        elif enabled[-1]:
            rows.append(line)
    if enabled != [True]:
        raise AssertionError("Unbalanced build conditions")
    return "\n".join(rows)


def body(script, signature):
    return script.split(signature, 1)[1].split("\nend;", 1)[0]


class UpgradeEngineTests(unittest.TestCase):
    auto = variant("Payload", "Output", "UpgradeInputs", "AutoUpgrade", "UninstallUI")
    smoke = variant("Payload", "Output", "UpgradeInputs")
    legacy = variant("Payload", "Output")

    def test_automatic_requires_inputs_but_not_smoke_authorization(self):
        self.assertIn("#error AutoUpgrade requires", variant("Payload", "Output", "AutoUpgrade"))
        self.assertNotIn("IsSmokeRoot", self.auto)
        self.assertNotIn("BWSMOKETOKEN", self.auto)
        self.assertNotIn("Migrate(", self.legacy)
        self.assertNotIn("UpgradeInputs", self.legacy)
        self.assertIn("if not IsSmokeRoot(Folder, '3.1.3') then Exit", self.smoke)
        self.assertIn("BWSMOKETOKEN", self.smoke)
        self.assertIn("if IsAdminInstallMode or not WizardSilent or ManagedSetup then Exit", self.smoke)
        self.assertNotIn("Migrate('cleanup')", self.smoke)

    def test_registration_checked_in_selected_scope_before_any_move(self):
        check = body(self.auto, "function RegisteredUpgrade(")
        self.assertIn("OtherScopePresent(Key)", check)
        self.assertIn("RegQueryStringValue(HKA, Key, 'DisplayVersion'", check)
        self.assertIn("RegQueryStringValue(HKA, Key, 'InstallLocation'", check)
        self.assertIn("Version <> ExpectedVersion", check)
        self.assertIn("CompareText(RemoveBackslashUnlessRoot(Registered), Folder) <> 0", check)
        self.assertIn("SafeRegisteredFolder(Folder)", check)
        prepare = body(self.auto, "procedure PrepareMigration;")
        self.assertLess(prepare.index("MigrationRegistration(MigrationVersion)"), prepare.index("Migrate('prepare')"))
        self.assertGreater(prepare.rindex("MigrationRegistration(MigrationVersion)"), prepare.index("Migrate('prepare')"))

    def test_requested_mode_cannot_silently_change_across_elevation(self):
        mode = body(self.auto, "function PrepareToInstall(")
        registered, fresh = mode.split("MigrationRoot := Folder;", 1)
        self.assertIn("if ExpandConstant('{param:BWUPDATE|auto}') = '0' then Exit", registered)
        self.assertIn("MigrationVersion := RegisteredSource(Folder)", registered)
        self.assertIn("if MigrationVersion = '' then Exit", registered)
        self.assertIn("RegisteredUpgrade(Folder, V)", body(self.auto, "function RegisteredSource("))
        self.assertIn("--source-version ' + MigrationVersion", self.auto)
        self.assertIn("--previous-manifest selected.json --layout unified", self.auto)
        self.assertIn("if RegisteredUpgrade(Folder, '4.0') then begin", registered)
        for item in ("runtime\\python39.dll", "runtime-dml\\python39.dll",
                     "rvc-build.json", "BlackwhaleRVC-Dev.exe"):
            self.assertIn(item, registered)
        self.assertIn("ShowUpgrade or (ExpandConstant('{param:BWUPDATE|auto}') = '1') then Exit", fresh)
        self.assertIn("if IsFreshTarget(Folder) then Result := ''", fresh)

    def test_reinstall_checks_both_journal_and_actual_contents(self):
        fresh = body(self.auto, "procedure CheckFreshInstall;")
        self.assertIn("RegKeyExists(HKA, Key) or OtherScopePresent(Key)", fresh)
        self.assertIn("if not IsFreshTarget(Folder) then Abort", fresh)
        self.assertIn("if not MigrateAt('verify-clean', Folder) then Abort", fresh)
        self.assertIn("if CompareText(ReinstallRoot, Folder) <> 0 then Abort", fresh)
        self.assertIn("onlyifdoesntexist uninsneveruninstall recursesubdirs", self.auto)
        retained = body(self.auto, "function HasOnlySettings(")
        for name in ("'.env'", "'configs'", "'inuse'", "'v1'", "'v2'", "'.json'"):
            self.assertIn(name, retained)
        self.assertIn("if (F.Attributes and $400) <> 0 then Exit", retained)

    def test_cleanup_follows_verified_registration_and_commit(self):
        finish = body(self.auto, "procedure FinishMigration;")
        order = ["if not MigrationVerified or not MigrationActive then Exit",
                 "if not MigrationRegistration('4.0') then Exit",
                 "if not Migrate('commit') then Exit", "MigrationActive := False",
                 "MigrationFailed := False", "CleanupPending := True", "Migrate('cleanup')"]
        positions = [finish.index(step) for step in order]
        self.assertEqual(positions, sorted(positions))
        self.assertEqual(self.auto.count("Migrate('cleanup')"), 1)
        self.assertIn("if CleanupPending then Result := 32", self.auto)
        self.assertIn("if MigrationActive or MigrationFailed then Result := 31", self.auto)
        rollback = body(self.auto, "procedure DeinitializeSetup;")
        self.assertIn("if NativeInstallFinished or not MigrationRegistration(MigrationVersion) then", rollback)
        self.assertIn("else if not Migrate('rollback')", rollback)

    def test_updates_leave_audio_and_language_untouched(self):
        steps = body(self.auto, "procedure CurStepChanged(")
        skip = steps.index("if MigrationRoot <> '' then Exit")
        for effect in ("Language :=", "install-language.json", "user-data-location.txt", "ConfigureAudio"):
            self.assertGreater(steps.index(effect), skip)
        self.assertIn("if (CurStep = ssInstall) and (MigrationRoot = '') then CheckFreshInstall", steps)
        self.assertIn("if MigrationRoot <> '' then begin", steps)
        self.assertIn("AfterInstall: VerifyMigration", self.auto)

    def test_spanned_output_is_only_selected_explicitly(self):
        self.assertNotIn("DiskSpanning", self.auto)
        for option in ("DiskSpanning=yes", "DiskSliceSize=max"):
            self.assertIn(option, variant("Payload", "Output", "UpgradeInputs", "AutoUpgrade", "SingleSlice"))


if __name__ == "__main__":
    unittest.main()
