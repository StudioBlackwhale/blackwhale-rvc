"""Synthetic release trees only. Neither setup nor registry access is needed."""
import hashlib
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HERE = Path(__file__).resolve()
fixture = _load('legacy_fixture', HERE.with_name('test_upgrade_migration.py'))
inventory = _load('legacy_inventory', HERE.parents[1] / 'packaging/verify_installed.py')
VERSIONS = ('1.1.0', '1.1.1', '1.1.2', '2.0.0', '3.0.0', '3.0.1', '3.1.1', '3.1.2', '3.1.3')
NEW_UI = b'4.0 removal wizard'


class LegacyUpgradeTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def stage(self, version):
        self.root = self.base / version / '한글 경로' / 'Blackwhale RVC'
        self.before = self.base / (version + '.json')
        self.after = self.base / 'current.json'
        ui = ('uninstaller ' + version).encode()
        self.entry = dict(dual=version.startswith('3.1.'),
                          uninstaller=None if version.startswith('1.') else
                          [len(ui), hashlib.sha256(ui).hexdigest()])
        old = {'BlackwhaleRVC.exe': version.encode(), 'start.exe': b'start',
               'runtime/python.exe': b'python39', 'runtime/python39.dll': b'39',
               'assets/hubert/hubert_base.pt': b'old hubert', '.env': b'old defaults'}
        if self.entry['dual']:
            old.update({'runtime-dml/python.exe': b'dml', 'runtime-dml/python39.dll': b'39'})
        if version.startswith(('1.', '2.')):
            old['configs/inuse/config.json'] = b'old config'
        self.new = {'BlackwhaleRVC.exe': b'4.0', 'start.exe': b'new start',
                    'runtime/python.exe': b'python314', 'runtime/python314.dll': b'314',
                    'assets/hubert/model.safetensors': b'unified hubert',
                    '.env': b'new defaults', 'configs/inuse/config.json': b'new config'}
        self.keep = {'.env': b'my settings', 'configs/inuse/config.json': b'{"pitch":12}',
                     'assets/voices/custom.pth': b'model', 'assets/voices/custom.index': b'index',
                     'presets.json': b'presets', 'ui_state.json': b'ui', 'unins000.exe': b'Inno'}
        rows = fixture.rows(old)
        if version == '2.0.0':
            for row in rows:
                row['sha256'] = row['sha256'].upper()
        self.before.write_text(json.dumps(rows), encoding='utf-8-sig')
        self.after.write_text(json.dumps(fixture.rows(self.new)), encoding='utf-8')
        if self.entry['uninstaller']:
            old['Uninstall.exe'] = ui
        self.original = old | self.keep
        fixture.write(self.root, self.original)

    def job(self):
        # Each phase is a separate process in the actual installer.
        return fixture.upgrade.Migration(
            self.root, self.before, self.after, legacy=self.entry,
            uninstall_sha256=hashlib.sha256(NEW_UI).hexdigest())

    def copy_new_files(self):
        fixture.write(self.root, {k: v for k, v in self.new.items() if k not in self.keep})
        fixture.write(self.root, {'Uninstall.exe': NEW_UI})

    def test_all_layers_agree_on_released_versions(self):
        package = HERE.parents[1] / 'packaging'
        catalog = json.loads((package / 'legacy-releases.json').read_bytes())
        self.assertEqual(set(catalog), set(VERSIONS))
        wizard = (package / 'SetupWizard.cs').read_text(encoding='utf-8-sig')
        allowlist = wizard.split('string[] UpgradeVersions={', 1)[1].split('}', 1)[0]
        self.assertEqual(set(json.loads('[' + allowlist + ']')), set(VERSIONS))
        engine = (package / 'installer.iss').read_text(encoding='utf-8-sig')
        source = engine.split('function RegisteredSource(', 1)[1].split('end;', 1)[0]
        for version, entry in catalog.items():
            self.assertIn("V = '" + version + "'", source)
            self.assertEqual(entry['dual'], version.startswith('3.1.'))
            self.assertEqual(entry['uninstaller'] is None, version.startswith('1.'))
        self.assertIn("expected.SourceVersion==actual.SourceVersion", wizard)

    def docs(self):
        self.stage('3.1.3')
        path = 'docs/UPSTREAM-README.md'
        self.new[path] = b'current release'
        self.after.write_text(json.dumps(fixture.rows(self.new)), encoding='utf-8')
        return path

    def test_older_official_docs_are_rolled_back_and_retired_on_success(self):
        path = self.docs()
        payload = b'older official file'
        digest = hashlib.sha256(payload).hexdigest()
        fixture.write(self.root, {path: payload, 'docs/notes.txt': b'personal'})
        with patch.dict(fixture.upgrade.LEGACY_DOCS, {digest: (path, len(payload))}, clear=True):
            self.job().run('prepare')
            self.copy_new_files()
            self.job().run('rollback')
            self.assertEqual((self.root / path).read_bytes(), payload)
            self.job().run('prepare')
            self.copy_new_files()
            self.job().run('commit')
            self.job().run('cleanup')
            self.assertEqual((self.root / path).read_bytes(), self.new[path])
            self.assertEqual((self.root / 'docs/notes.txt').read_bytes(), b'personal')
            self.assertEqual(fixture.snapshot(self.job().previous), {})

    def test_modified_previous_readme_blocks_before_moving_files(self):
        path = self.docs()
        fixture.write(self.root, {path: b'local edits'})
        original = fixture.snapshot(self.root)
        with self.assertRaises(FileExistsError):
            self.job().run('prepare')
        self.assertEqual(fixture.snapshot(self.root), original)
        self.assertFalse(self.job().folder.exists())

    def test_journal_cannot_supply_its_own_document(self):
        self.stage('3.1.2')
        job = self.job()
        job.run('prepare')
        state = json.loads(job.state.read_bytes())
        state['legacy_docs'] = ['../private.txt']
        job.state.write_text(json.dumps(state), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'Unknown legacy document'):
            self.job().run('rollback')

    def license_fixture(self):
        self.stage('3.1.2')
        folder = 'licenses/directml-runtime/torch/torch-2.4.1.dist-info'
        release = {folder + '/LICENSE': b'torch', folder + '/NOTICE': b'notice'}
        rows = json.loads(self.before.read_bytes()) + fixture.rows(release)
        self.before.write_text(json.dumps(rows), encoding='utf-8')
        fixture.write(self.root, release)
        self.original.update(release)
        return self.root / folder

    def test_retired_license_metadata_allows_inventory_and_restores_on_rollback(self):
        self.license_fixture()
        self.job().run('prepare')
        self.assertFalse((self.root / 'licenses/directml-runtime').exists())
        self.copy_new_files()
        report = inventory.verify(
            self.root, fixture.rows(self.new),
            json.loads(self.job().fixture.read_bytes()),
            previous=json.loads(self.before.read_bytes()), layout='unified')
        self.assertFalse(report['failures'])
        self.job().run('rollback')
        self.assertEqual(fixture.snapshot(self.root), self.original)

    def test_unowned_license_file_stays_and_stale_metadata_still_blocks(self):
        folder = self.license_fixture()
        (folder / 'my-note.txt').write_bytes(b'mine')
        self.job().run('prepare')
        self.copy_new_files()
        self.assertEqual((folder / 'my-note.txt').read_bytes(), b'mine')
        report = inventory.verify(
            self.root, fixture.rows(self.new),
            json.loads(self.job().fixture.read_bytes()),
            previous=json.loads(self.before.read_bytes()), layout='unified')
        self.assertIn(folder.relative_to(self.root).as_posix(), report['failures'])
        self.job().run('rollback')
        self.assertEqual((folder / 'my-note.txt').read_bytes(), b'mine')
        self.assertTrue((folder / 'LICENSE').is_file())

    def test_rollback_restores_exact_legacy_installation(self):
        for version in VERSIONS:
            with self.subTest(version=version):
                self.stage(version)
                self.job().run('prepare')
                self.assertEqual(fixture.snapshot(self.root), self.keep)
                self.copy_new_files()
                self.assertEqual(self.job().run('rollback')['phase'], 'rolled_back')
                self.assertEqual(fixture.snapshot(self.root), self.original)

    def test_upgrade_and_cleanup_preserve_settings_voices_and_presets(self):
        for version in VERSIONS:
            with self.subTest(version=version):
                self.stage(version)
                job = self.job()
                job.run('prepare')
                self.assertEqual(fixture.snapshot(self.root), self.keep)
                self.copy_new_files()
                report = inventory.verify(
                    self.root, fixture.rows(self.new),
                    json.loads(job.fixture.read_text(encoding='utf-8')),
                    previous=json.loads(self.before.read_text(encoding='utf-8-sig')),
                    layout='unified')
                self.assertEqual(report['failures'], [])
                self.assertEqual(self.job().run('commit')['phase'], 'committed')
                cleanup = self.job().run('cleanup')
                self.assertEqual(cleanup['removed_files'], len(self.original) - len(self.keep))
                self.assertEqual(fixture.snapshot(job.previous), {})
                self.assertEqual(fixture.snapshot(self.root),
                                 self.new | self.keep | {'Uninstall.exe': NEW_UI})
                self.assertTrue(self.job().run('verify-clean')['cleanup_complete'])

    def assert_conflict_before_move(self, version, other):
        self.stage(version)
        fixture.write(self.root, other)
        before = fixture.snapshot(self.root)
        with self.assertRaises((ValueError, FileExistsError)):
            self.job().run('prepare')
        self.assertEqual(fixture.snapshot(self.root), before)
        self.assertFalse(self.job().folder.exists())

    def test_unrecognized_uninstaller_is_never_claimed(self):
        for version in ('1.1.0', '2.0.0', '3.1.2'):
            with self.subTest(version=version):
                self.assert_conflict_before_move(version, {'Uninstall.exe': b'unknown'})

    def test_single_runtime_does_not_claim_a_foreign_dml_tree(self):
        for version in ('1.1.1', '2.0.0', '3.0.1'):
            with self.subTest(version=version):
                self.assert_conflict_before_move(version, {'runtime-dml/private.bin': b'keep'})

    def test_dual_runtime_must_match_its_manifest(self):
        self.assert_conflict_before_move('3.1.1', {'runtime-dml/python39.dll': b'changed'})


if __name__ == '__main__':
    unittest.main()
