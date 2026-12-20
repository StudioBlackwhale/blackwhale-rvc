"""Installed inventory checks run only on tiny, temporary synthetic payloads."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / 'packaging' / 'verify_installed.py'
spec = importlib.util.spec_from_file_location('verify_installed', SCRIPT)
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)


def item(path, data):
    return dict(path=path, size=len(data), sha256=hashlib.sha256(data).hexdigest())


class UpgradeInventoryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.root = self.base / 'app'
        self.target = [self.write('runtime/python.exe'), self.write('runtime/python314.dll'),
                       self.write('runtime/Lib/pkg/core.pyd'), self.write('tools/current.py'),
                       self.write('.env'), self.write('configs/inuse/config.json')]

    def write(self, name, content=b'new'):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return item(name, content)

    def check(self, **kw):
        return verify.verify(self.root, self.target, kw.pop('fixtures', {}), **kw)

    def test_new_and_upgraded_configs_only_require_saved_hash(self):
        self.assertFalse(self.check()['failures'])
        saved = self.write('configs/inuse/config.json', b'{"pitch":14}')
        model = self.write('voices/custom.pth', b'model')
        fixtures = {r'CONFIGS\inuse\config.json': saved['sha256'].upper(),
                    'voices/custom.pth': model['sha256']}
        self.assertFalse(self.check(fixtures=fixtures)['failures'])
        self.write(model['path'], b'other')
        self.assertEqual(self.check(fixtures=fixtures)['mismatched'], [model['path']])
        (self.root / model['path']).unlink()
        self.assertEqual(self.check(fixtures=fixtures)['missing'], [model['path']])

    def test_fixtures_cannot_override_runtime_or_source(self):
        for name in ('runtime/python314.dll', 'tools/current.py', 'runtime/python314._pth',
                     'runtime/Lib/site-packages/site.pth'):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'preservation'):
                self.check(fixtures={name: '0' * 64})

    def test_stale_or_unowned_files_are_reported_without_deleting_any(self):
        retired = self.write('tools/obsolete.py', b'old')
        changed = self.write('runtime/python39.dll', b'old')
        self.write(changed['path'], b'user edit')
        unknown = self.write('runtime/Lib/torch/lib/cudart64_120.dll')
        extra = self.write('runtime/Lib/site-packages/legacy.cp39-win_amd64.pyd')
        self.write('runtime/Lib/pkg/__pycache__/core.cpython-314.pyc')
        self.write('runtime/Lib/gone-1.dist-info/METADATA')
        self.write('unstaged.dll')
        self.write('runtime-dml/python39.dll')
        previous = [retired, changed, item('tools/removed.py', b'old'),
                    item(r'RUNTIME\PYTHON.EXE', b'old binary')]
        result = self.check(previous=previous)
        self.assertEqual(result['retired_matching_previous'], [retired['path']])
        self.assertEqual(result['review_required'], [changed['path']])
        self.assertEqual(result['generated_cache_files'], 1)
        for name in (extra['path'], unknown['path'], 'runtime/Lib/gone-1.dist-info',
                     'runtime-dml', 'runtime-dml/python39.dll', 'unstaged.dll'):
            self.assertIn(name, result['failures'])
        self.assertNotIn('runtime/python.exe', result['failures'])
        self.assertEqual((self.root / changed['path']).read_bytes(), b'user edit')
        self.assertEqual((self.root / retired['path']).read_bytes(), b'old')
        self.assertEqual(self.check(previous=previous), result)

    def test_stale_empty_runtime_and_metadata_folders_are_detected(self):
        for rel in ('runtime-dml', 'runtime-legacy', 'runtime/Lib/foo.egg-info'):
            (self.root / rel).mkdir()
        self.assertEqual(self.check()['failures'],
                         ['runtime-dml', 'runtime-legacy', 'runtime/Lib/foo.egg-info'])

    def test_retired_runtime_is_rejected_even_in_a_target_manifest(self):
        self.target.extend([self.write('runtime-dml/python312.dll'),
                            self.write('runtime-dml/python.exe')])
        with self.assertRaisesRegex(ValueError, 'Unknown payload layout'):
            self.check(layout='compat')
        self.assertEqual(self.check()['layout'], 'unified')
        self.assertIn('runtime-dml', self.check()['failures'])
        self.assertIn('runtime-dml', self.check(layout='unified')['failures'])
        self.target.append(self.write('runtime-dml/python39.dll'))
        self.assertIn('runtime-dml/python39.dll', self.check()['failures'])

    def test_personal_data_are_never_retired_or_changed(self):
        names = ('voices/M.pth', 'voices/M.index', 'presets.json', 'configs/old.json')
        old = [self.write(name, b'personal') for name in names]
        self.write('voices/M.index', b'changed')
        self.write('Uninstall.exe')
        self.write('unins000.exe')
        result = self.check(previous=old)
        self.assertFalse(result['failures'])
        self.assertEqual(result['unverified_user_data'], sorted(names))
        self.assertEqual((self.root / 'voices/M.index').read_bytes(), b'changed')

    def test_unlisted_programs_and_build_notes_are_reported(self):
        unexpected = ['tool.ExE', 'init.PS1', 'extra.cmd', 'tools/unins000.exe', 'tools/Uninstall.exe']
        forbidden = ['rvc_ui_layout_prototype/brand/whale-curve-source.txt',
                     'rvc_ui_layout_prototype/compute.json']
        for name in unexpected + forbidden + ['Uninstall.exe', 'unins001.exe']:
            self.write(name)
        result = self.check()
        self.assertEqual(result['unexpected_files'], sorted(unexpected))
        self.assertEqual(result['forbidden'], sorted(forbidden))
        self.assertEqual(result['failures'], sorted(unexpected + forbidden))

    def test_only_attested_inference_inputs_are_retired(self):
        names = ('assets/hubert/hubert_base.pt', 'assets/hubert/hubert_inputs.pth',
                 'assets/Synthesizer_inputs.pth')
        old = [self.write(name, b'old network') for name in names]
        self.write('assets/hubert/custom.pth')
        self.write('assets/personal.index')
        self.assertFalse(self.check()['failures'])
        pristine = self.check(previous=old)
        self.assertEqual(pristine['retired_matching_previous'], sorted(names))
        self.assertEqual(pristine['failures'], sorted(names))
        for name in names:
            self.write(name, b'edited')
        modified = self.check(previous=old)
        self.assertEqual(modified['review_required'], sorted(names))
        self.assertFalse(modified['retired_matching_previous'])
        for name in names:
            self.assertEqual((self.root / name).read_bytes(), b'edited')

    def test_unsafe_or_ambiguous_payload_names_fail(self):
        for key in ('../outside', r'C:\config', '/tmp/outside', 'foo//bar',
                    'runtime/../file', 'runtime/f:stream', r'RUNTIME\python.exe'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify.verify(self.root, self.target + [item(key, b'new')], {})

    def test_unknown_old_files_in_unrelated_subtrees_and_missing_files(self):
        old = [self.write('legacy/sub/export.bin')]
        (self.root / 'runtime/python314.dll').unlink()
        self.write('tools/current.py', b'bad')
        self.write('rvc_ui_layout_prototype/presets.json')
        result = self.check(previous=old)
        self.assertEqual(result['missing'], ['runtime/python314.dll'])
        self.assertEqual(result['mismatched'], ['tools/current.py'])
        self.assertEqual(result['retired_matching_previous'], ['legacy/sub/export.bin'])
        self.assertIn('rvc_ui_layout_prototype/presets.json', result['forbidden'])

    def test_cli_writes_external_report_before_nonzero_exit(self):
        manifest, output, fixture, previous = [self.base / n for n in ('new', 'report', 'fixture', 'old')]
        manifest.write_text(json.dumps(self.target), encoding='utf-8')
        fixture.write_text('{}', encoding='utf-8-sig')
        args = [str(path) for path in (self.root, manifest, output, fixture)]
        verify.main(args)
        self.assertEqual(json.loads(output.read_text())['failures'], [])
        stale = self.write('old.bin', b'retired')
        previous.write_text(json.dumps([stale]), encoding='utf-8')
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            verify.main(args + ['--previous-manifest', str(previous), '--layout', 'unified'])
        self.assertEqual(error.exception.code, 1)
        self.assertEqual(json.loads(output.read_text())['failures'], ['old.bin'])
        self.assertEqual((self.root / 'old.bin').read_bytes(), b'retired')
        alias = self.base / 'alias'
        os.link(self.root / '.env', alias)
        for forbidden in (self.root / '.env', fixture, alias):
            args[2] = str(forbidden)
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                verify.main(args)
        self.assertEqual((self.root / '.env').read_bytes(), b'new')


if __name__ == '__main__':
    unittest.main()
