"""Release input coverage. Only temporary fixtures, no installer or signing."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'packaging'


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ReleaseInventoryTests(unittest.TestCase):
    def test_source_kit_and_readback_include_root_license(self):
        archive = load_module("verify_source_archive", PACKAGE / 'verify_source_archive.py')
        reader = load_module("release_readback", PACKAGE / 'online/automatic/verify_auto_setup.py')
        script = (ROOT / 'build_package.ps1').read_bytes()
        self.assertIn(b"@('.env','LICENSE','BlackwhaleRVC.exe','start.exe')", script)
        names = {'build_package.ps1': script, 'COPYRIGHT-NOTICE.txt': b'', 'LICENSE': b''}
        for file in (ROOT / 'tools').glob('*'):
            if file.is_file():
                names['tools/' + file.name] = b''
        self.assertIn('LICENSE', archive.staged_files(names))
        del names['LICENSE']
        with self.assertRaisesRegex(ValueError, 'LICENSE'):
            archive.staged_files(names)
        old = script.replace(b"'LICENSE',", b'')
        self.assertNotIn('LICENSE', archive.staged_files({**names, 'build_package.ps1': old}))
        index = dict.fromkeys(('.env', 'blackwhalervc.exe', 'start.exe', 'runtime/python.exe',
                               'runtime/python314.dll', 'copyright-notice.txt',
                               'rvc_ui_layout_prototype/samples/samples.json',
                               *(f'i18n/locale/{code.lower()}.json' for code in reader.LANGUAGES)),
                              (1, 'f' * 64))
        with self.assertRaisesRegex(ValueError, 'Missing payload file: license'):
            reader.check_paths(index)
        index['license'] = (1, 'f' * 64)
        reader.check_paths(index)

    def test_corresponding_build_inputs_cover_the_desktop_and_automatic_setup(self):
        delivery = load_module('source_delivery_coverage', PACKAGE / 'source_delivery.py')
        expected = {'Launcher.cs', 'installer.iss', 'SetupWizard.cs', 'SetupAdmin.cs',
                    'OnlineSetup.cs', 'UninstallWizard.cs', 'online/WebTransfer.cs',
                    'compile_installer.ps1', 'upgrade_migration.py', 'legacy-releases.json'}
        self.assertFalse(expected.difference(delivery.RELEASE_SCRIPTS))
        self.assertEqual(len(delivery.RELEASE_SCRIPTS), len(set(delivery.RELEASE_SCRIPTS)))

    @unittest.skipUnless(os.name == 'nt', 'PowerShell shipping tools')
    def test_full_inventory_is_required_before_signing_and_readback(self):
        for script in ('compile_installer.ps1', 'verify_updated_release.ps1'):
            self.assertIn('Assert-ReleaseSources ', (PACKAGE / script).read_text('utf-8-sig'))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            approved = []
            for name in ('.env', 'LICENSE', 'infer/a.py', 'configs/flags.json', 'i18n/locale/a.json',
                         'rvc_ui_layout_prototype/app.py', 'licenses/something/NOTICE', 'tools/a.py'):
                payload = name.encode()
                for base in ('source', 'stage'):
                    p = root / base / name
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(payload)
                approved.append({'path': name, 'sha256': hashlib.sha256(payload).hexdigest()})
            for sample, rows in {
                'good': approved, 'empty': [], 'partial': approved[:1],
                'missing-license': approved[:1] + approved[2:],
                'duplicate': approved + [dict(approved[2], path='INFER\\A.PY')],
                'wrong': [dict(approved[0], sha256='0' * 64)] + approved[1:],
            }.items():
                (root / (sample + '.json')).write_text(json.dumps(rows), encoding='utf8')
            test = root / 'check.ps1'
            test.write_text(r"""
$ErrorActionPreference = 'Stop'
. $env:BW_SOURCE_CHECK
$source = Join-Path $PSScriptRoot 'source'
$stage = Join-Path $PSScriptRoot 'stage'
$good = Join-Path $PSScriptRoot 'good.json'
Assert-ReleaseSources $source $stage $good
$map = @{}
foreach ($entry in (Get-Content -LiteralPath $good -Raw | ConvertFrom-Json)) {
    $map[$entry.path] = $entry
}
$count = Assert-ReleaseSources $source $stage $good $map
if ($count -ne 8) { throw 'Wrong approved file count.' }
function Confirm-Blocked([scriptblock]$Action, [string]$Expected) {
    try { & $Action } catch {
        if ($_.Exception.Message -notmatch $Expected) { throw }
        return
    }
    throw "Did not block: $Expected"
}
foreach ($case in @('empty','partial','missing-license','duplicate','wrong')) {
    Confirm-Blocked { Assert-ReleaseSources $source $stage (Join-Path $PSScriptRoot "$case.json") } 'No approved|Unapproved|Duplicate|Changed'
}
$map.Remove('infer/a.py')
Confirm-Blocked { Assert-ReleaseSources $source $stage $good $map } 'Missing/wrong'
[IO.File]::WriteAllText((Join-Path $stage 'tools\old.json'), 'old')
Confirm-Blocked { Assert-ReleaseSources $source $stage $good } 'Unapproved'
[IO.File]::WriteAllText((Join-Path $source 'tools\a.py'), 'changed')
Confirm-Blocked { Assert-ReleaseSources $source $stage $good } 'Changed'
""", encoding='ascii')
            shell = shutil.which('pwsh.exe') or str(Path(os.environ['SystemRoot']) /
                                                     'System32/WindowsPowerShell/v1.0/powershell.exe')
            result = subprocess.run([shell, '-NoProfile', '-NonInteractive', '-File', str(test)],
                                    env=dict(os.environ, BW_SOURCE_CHECK=str(PACKAGE / 'release_evidence.ps1')),
                                    capture_output=True, timeout=45)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))


if __name__ == '__main__':
    unittest.main()