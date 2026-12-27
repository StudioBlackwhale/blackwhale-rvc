"""Offline checks on small synthetic data. No installer, hardware or network."""
import copy
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path
import tempfile
import unittest

FILE = Path(__file__).resolve().parents[1] / 'packaging/online/automatic/verify_auto_setup.py'
spec = importlib.util.spec_from_file_location('verify_auto_setup', FILE)
reader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reader)
api = reader.api


def sha(data):
    return hashlib.sha256(data).hexdigest()


class TestReleaseReadback(unittest.TestCase):
    def setUp(self):
        job = tempfile.TemporaryDirectory()
        self.addCleanup(job.cleanup)
        self.work = Path(job.name).resolve()
        self.media = self.work / 'assets'
        self.media.mkdir()
        self.parts = []
        self.names = []
        self.repo = 'test/release'
        self.payload = b'local-1local-2'
        for i, data in enumerate((b'local-1', b'local-2'), 1):
            name = f'bw-0001-{i:04}-{sha(data)}.part'
            (self.media / name).write_bytes(data)
            self.names.append(name)
            url = f'https://github.com/{self.repo}/releases/download/v4.0/{name}'
            self.parts.append(dict(sha256=sha(data), url=url, size=len(data)))
        self.item = dict(parts=self.parts, path=api.BIN, size=len(self.payload), sha256=sha(self.payload))
        self.catalog = dict(version=1, packages=[dict(id='setup', files=[self.item])])

    def verify(self):
        return api.verify_catalog(self.catalog, self.media, self.repo,
                                  len(self.payload), sha(self.payload))

    def test_reconstruct_both_parts(self):
        self.assertEqual(self.verify(), 'v4.0')
        reader.check_assets(self.media, set(self.names))

    def test_tamper_content_while_preserving_size(self):
        (self.media / self.names[1]).write_bytes(b'local-3')
        with self.assertRaisesRegex(ValueError, 'does not match catalog'):
            self.verify()

    def test_wrong_order(self):
        self.parts.reverse()
        with self.assertRaises(ValueError):
            self.verify()

    def test_wrong_combined_digest(self):
        self.item['sha256'] = '1' * 64
        with self.assertRaises(ValueError):
            api.verify_catalog(self.catalog, self.media, self.repo, len(self.payload), self.item['sha256'])

    def test_mixed_release_within_one_variant(self):
        self.parts[0]['url'] = self.parts[0]['url'].replace('v4.0', 'v4.1')
        with self.assertRaises(ValueError):
            self.verify()

    def test_foreign_repository(self):
        self.repo = 'test/other'
        with self.assertRaises(ValueError):
            self.verify()

    def test_missing_and_unexpected_parts(self):
        extra = self.media / 'unused.PART'
        extra.write_bytes(b'')
        with self.assertRaises(ValueError):
            reader.check_assets(self.media, set(self.names))
        extra.unlink()
        (self.media / self.names[0]).unlink()
        with self.assertRaises(ValueError):
            reader.check_assets(self.media, set(self.names))
        with self.assertRaises(FileNotFoundError):
            self.verify()

    def test_record_binding_and_distinct_slices(self):
        pair = {v: dict(facts=dict(SliceHash=sha(v.encode())), tag='v4.0') for v in api.VARIANTS}
        reader.check_pair(copy.deepcopy(pair), pair)
        with self.assertRaises(ValueError):
            reader.check_pair(dict(cpu=pair['cuda'], cuda=pair['cpu']), pair)
        pair['cpu'] = pair['cuda']
        with self.assertRaises(ValueError):
            reader.check_pair(pair, pair)

    def test_duplicate_keys_rejected(self):
        with self.assertRaises(ValueError):
            json.loads('{"files": [], "files": ["other"]}', object_pairs_hook=reader.unique)

    def test_outer_constants_match_exactly(self):
        key = self.work / 'cpu.SliceBytes'
        key.write_text('1', encoding='ascii')
        reader.check_constants(self.work, 'cpu', {'SliceBytes': 1})
        with self.assertRaises(ValueError):
            reader.check_constants(self.work, 'cpu', {'SliceBytes': 2})

    def test_reject_extra_modified_or_missing_stage_file(self):
        stage = self.work / 'stage'
        stage.mkdir()
        managed = stage / 'file.py'
        index = {'file.py': (4, sha(b'good'))}
        managed.write_bytes(b'good')
        reader.verify_stage(stage, index)
        extra = stage / 'unapproved.py'
        extra.write_bytes(b'test')
        with self.assertRaisesRegex(ValueError, 'Unexpected'):
            reader.verify_stage(stage, index)
        extra.unlink()
        managed.write_bytes(b'bad!')
        with self.assertRaisesRegex(ValueError, 'Stale'):
            reader.verify_stage(stage, index)
        managed.unlink()
        with self.assertRaisesRegex(ValueError, 'Missing'):
            reader.verify_stage(stage, index)

    def test_private_and_unsafe_names(self):
        for name in ('profiles/x', 'configs/presets.json', 'records/x', 'assets/weights/x.pth',
                     'some/.env', 'local/compute.json', 'temp/example.pfx', 'infer/con.txt',
                     'scripts/name.', 'x/../settings', 'recordings/speech', 'test/file:stream'):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'Private|Invalid relative'):
                reader.check_paths({name: (1, '1' * 64)})

    def test_app_mismatch_rejected(self):
        data = {'infer/app.py': (10, '0' * 64)}
        with self.assertRaisesRegex(ValueError, 'mismatch'):
            api.compare_pairs(data, {})

    def test_unused_sources_remain_outside_release_and_exclusions_are_bounded(self):
        archive = reader.load('archive_filter', reader.PACKAGE / 'verify_source_archive.py')
        program = (reader.PACKAGE.parent / 'build_package.ps1').read_text(encoding='utf-8-sig')
        folders, files = archive.source_only(program)
        self.assertEqual(set(folders), {'infer/modules/train/', 'infer/lib/train/',
                                        'infer/lib/uvr5_pack/', 'infer/modules/uvr5/'})
        self.assertEqual(files, {'rvc_ui_layout_prototype/realtime_audio_worker.py',
                                'i18n/scan_i18n.py', 'i18n/locale_diff.py'})
        self.assertIn('@skipDirs /XF @skipFiles', program)
        self.assertIn('$forbidden = $sourceOnlyDirs + $sourceOnlyFiles', program)
        with self.assertRaises(ValueError):
            archive.source_only(program.replace(r'infer\modules\uvr5', r'infer\modules\vc'))
        # Existing kits had no explicit source-only declarations.
        self.assertEqual(archive.source_only(''), (('infer/modules/train/', 'infer/lib/train/'), set()))

    @unittest.skipUnless(os.name == 'nt', 'Windows release record reader')
    def test_release_evidence_rejects_partial_and_wrongly_typed_records(self):
        # No launcher, installer, filesystem changes or signature verification.
        shell = (shutil.which('pwsh.exe') or
                 Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe')
        env = os.environ.copy()
        env['BLACKWHALE_TEST_READER'] = str(reader.PACKAGE / 'release_evidence.ps1')
        program = r"""
$ErrorActionPreference = 'Stop'
. $env:BLACKWHALE_TEST_READER
$stage = $env:TEMP
$exe = Join-Path $stage 'BlackwhaleRVC.exe'
$hash = 'a' * 64
$proof = @{
    Tests = @{run=2300; skipped=6; successful=$true; errors=0; failures=0; pattern='test*.py'; failure_details=@()}
    Rules = @{passed=$true; program_files_installed=$true}
    HostCheck = @{executable=$exe; child_exitcode=0; child=@{executable=$exe; calculation=4950}}
    Ui = @{executable=$exe; source_root=$stage; schema=2; title='Test'; expected_title='Test';
           source_override=$false; sample_models_verified=$true; sample_ids=@('example'); success=$true}
    Extraction = @{passed=$true; sha256=$hash}
    EngineTests = @{passed=$true; settings_preserved=$true; cancellation_rollback=$true}
}
$json = $proof | ConvertTo-Json -Depth 6
function Test-Records($Data) {
    Assert-ReleaseEvidence $Data.Tests $Data.Rules $Data.HostCheck $Data.Ui $Data.Extraction $Data.EngineTests $stage $hash
}
Test-Records ($json | ConvertFrom-Json)
$changes = @(
    {$x.Tests.errors=1}, {$x.Tests.successful='False'}, {$x.Tests.run='2300'},
    {$x.Tests.pattern='test_single.py'}, {$x.Tests.failures=$null},
    {$x.Tests.PSObject.Properties.Remove('pattern')}, {$x.Tests.pattern=''},
    {$x.Tests.skipped=$x.Tests.run}, {$x.Tests.skipped=$null}, {$x.Tests.skipped='0'},
    {$x.Tests.skipped=-1}, {$x.Tests.run=552; $x.Tests.skipped=551},
    {$x.Tests.failure_details=@('unexpected error')}, {$x.Tests.pattern=@('test*.py')},
    {$x.Ui.schema='2'}, {$x.HostCheck.child.calculation='4950'},
    {$x.Ui.sample_ids='example'}, {$x.Ui.sample_ids=@('a','A')}, {$x.Ui.sample_ids=@(' ')},
    {$x.Rules.passed='true'}, {$x.Rules.program_files_installed=$false},
    {$x.HostCheck.child_exitcode=$false}, {$x.HostCheck.child.calculation=7},
    {$x.HostCheck.child.executable='elsewhere.exe'}, {$x.Ui.schema=1},
    {$x.Ui.source_override='False'}, {$x.Ui.sample_models_verified='False'},
    {$x.Ui.sample_ids=@()}, {$x.Ui.source_root='.'}, {$x.Ui.success='true'},
    {$x.Extraction.passed='True'}, {$x.Extraction.sha256='b'*64},
    {$x.EngineTests.passed='True'}, {$x.EngineTests.cancellation_rollback=$false},
    {$x.EngineTests.settings_preserved=$null}
)
foreach ($change in $changes) {
    $x = $json | ConvertFrom-Json
    & $change
    $blocked = $false
    try { Test-Records $x } catch { $blocked = $true }
    if (!$blocked) { throw "Accepted a bad record: $change" }
}
Write-Output "Denied $($changes.Count)"
"""
        trial = subprocess.run([shell, '-NoProfile', '-NonInteractive', '-Command', program],
                               env=env, capture_output=True, timeout=45)
        self.assertEqual(trial.returncode, 0, trial.stderr[-1000:])
        self.assertIn(b'Denied 35', trial.stdout)

    def test_wrong_image_layout_rejected(self):
        image = self.work / 'dummy.dat'
        image.write_bytes(b'Not an installer')
        with self.assertRaisesRegex(ValueError, 'Invalid wrapper'):
            api.verify_engine(image, '0' * 64)


if __name__ == '__main__':
    unittest.main()
