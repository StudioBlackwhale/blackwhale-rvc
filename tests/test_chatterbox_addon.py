"""Optional add-on inventory and recovery gates."""
from pathlib import Path
import importlib.util
import tempfile
import json
import unittest

ROOT = Path(__file__).resolve().parents[1] / "packaging/addon"
spec = importlib.util.spec_from_file_location("addon_inputs", ROOT / "prepare_addon.py")
addon = importlib.util.module_from_spec(spec)
spec.loader.exec_module(addon)


class AddonContracts(unittest.TestCase):
    def test_only_matching_offline_payload_can_be_installed(self):
        with self.assertRaises(ValueError):
            addon.plan({"unexpected": {}}, {}, {})
        with self.assertRaises(ValueError):
            addon.plan({}, {"orphan": {}}, {})

    def test_manifest_names_cannot_collide_with_each_other(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / "manifest.json"
            for names in [["a", "A"], ["a/../b"], ["c:/outside"], ["/root"], ["a/b."]]:
                p.write_text(json.dumps([dict(path=name, size=1, sha256="a"*64) for name in names]))
                with self.subTest(names=names), self.assertRaises(ValueError):
                    addon.inventory(p)

    def test_pending_recovery_must_block_addon(self):
        code = (ROOT / "addon.iss").read_text(encoding="utf-8-sig")
        for token in ['"cleanup_complete": true', '"phase": "committed"',
                      'SafeDirectory(Journal, False)', 'CheckForMutexes(',
                      'if not RegistrationMatches then Exit;', 'if not Vacant(Root) then Exit;',
                      'VerifiedCount <> 978', 'ShellExec(']:
            self.assertIn(token, code)
        for section in ('function InitializeSetup', 'function PrepareToInstall', 'procedure FinishFiles'):
            self.assertIn("UpgradeSettled(Root)", code.split(section, 1)[1].split("\nend;", 1)[0])
        self.assertIn("Machine <> IsAdminInstallMode", code)
        for bad in ("[InstallDelete]", "[UninstallDelete]", "[Run]", "[UninstallRun]"):
            self.assertNotIn(bad, code)
