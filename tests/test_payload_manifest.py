"""Build layout tests use disposable metadata, with no second Python installation."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch


def load_script(name):
    path = Path(__file__).resolve().parents[1] / 'packaging' / (name + '.py')
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


manifest = load_script('payload_manifest')
verifier = load_script('verify_dpdfnet_runtime')


def add_package(site, name, version, *, folder=None):
    info = site / ((folder or name.replace('-', '_')) + '-' + version + '.dist-info')
    info.mkdir(parents=True)
    (info / 'METADATA').write_text(f'Name: {name}\nVersion: {version}\n', encoding='utf-8')
    return info


def make_runtime(root, name='runtime'):
    base = root / name
    site = base / 'Lib/site-packages'
    site.mkdir(parents=True)
    (base / 'python.exe').touch()
    (base / 'python314.dll').touch()
    for package, version in manifest.PINS[name].items():
        add_package(site, package, version)
    return site


class LayoutTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / 'stage'
        self.output = self.root.parent / 'manifest.json'

    def test_unified_writes_inventory_without_creating_dml(self):
        make_runtime(self.root)
        manifest.main(self.root, self.output, 'unified')
        self.assertFalse((self.root / 'runtime-dml').exists())
        packages = json.loads(self.output.with_name('runtime-packages.json').read_text('utf-8'))
        self.assertEqual({p['runtime'] for p in packages}, {'runtime'})
        self.assertEqual({p['name'] for p in packages}, {'onnxruntime', 'dpdfnet', 'torch', 'torchaudio'})
        files = json.loads(self.output.read_text('utf-8'))
        self.assertIn('runtime/python314.dll', {item['path'] for item in files})

    def test_offline_model_inventory(self):
        doc = json.loads(Path(manifest.__file__).with_name('chatterbox-weights.json').read_text('utf-8'))
        rows = [dict(path='assets/chatterbox/' + item['name'], size=item['size'], sha256=item['sha256'])
                for item in doc['files']]
        japanese = json.loads(Path(manifest.__file__).with_name('chatterbox-japanese.json').read_text('utf8'))
        self.assertIn('sudachidict_core/resources/system.dic', japanese)
        self.assertIn('sudachipy/sudachipy.pyd', japanese)
        rows.extend(dict(path='runtime/Lib/site-packages/' + name, **info)
                    for name, info in japanese.items())
        packages = [{'name': 'Chatterbox_TTS'}]
        manifest.check_chatterbox_models(rows, packages)
        self.assertIn('assets/chatterbox/spacy_ontonotes/weights.npz', {row['path'] for row in rows})
        for i, row in enumerate(rows):
            with self.subTest(row['path']), self.assertRaises(RuntimeError):
                manifest.check_chatterbox_models(rows[:i] + rows[i + 1:], packages)
        with self.assertRaises(RuntimeError):
            manifest.check_chatterbox_models(rows, [])
        with self.assertRaises(RuntimeError):
            manifest.check_chatterbox_models(rows + [dict(rows[0], path='assets/chatterbox/private.wav')], packages)
        dic = next(row for row in rows if row['path'].endswith('/system.dic'))
        damaged = [dict(row, sha256='0' * 64) if row is dic else row for row in rows]
        with self.assertRaisesRegex(RuntimeError, 'system.dic'):
            manifest.check_chatterbox_models(damaged, packages)
        rows[0]['sha256'] = '0' * 64
        with self.assertRaises(RuntimeError):
            manifest.check_chatterbox_models(rows, packages)

    def test_observed_versions_are_an_exact_inventory_for_both_builds(self):
        folder = Path(manifest.__file__).resolve().parent
        lines = (folder.parent / 'environment-observed.txt').read_text(encoding='utf-8-sig').splitlines()
        packages = []
        for line in lines:
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            name, version = line.split('==')
            packages.append({'name': manifest.canonical(name), 'version': version})
        # Verify the observed torch version before substituting the CPU wheel.
        manifest.check_locked_packages(packages, folder / 'runtime-314-chatterbox.lock')
        cpu = [dict(row, version=manifest.TORCH_VARIANTS['cpu']) if row['name'] == 'torch' else row
               for row in packages]
        manifest.check_locked_packages(cpu, folder / 'runtime-314-chatterbox-cpu.lock')

    def test_both_locks_require_upstream_packages_and_encoded_torch_wheel(self):
        import re
        for filename in ('runtime-314.lock', 'runtime-314-chatterbox.lock'):
            with self.subTest(filename=filename):
                lock = Path(manifest.__file__).with_name(filename)
                pins = manifest.PINS['runtime']
                packages = [{'name': 'torch', 'version': pins['torch']}]
                for name, version in re.findall(r'^([\w.-]+)==(\S+)', lock.read_text(encoding='utf8'), re.M):
                    packages.append({'name': name, 'version': version})
                versions = {p['name']: p['version'] for p in packages}
                for name, pinned in pins.items():
                    self.assertEqual(versions[name], pinned)
                self.assertEqual({'onnxruntime'}, versions.keys() & manifest.MODULE_PROVIDERS['onnxruntime'])
                self.assertEqual('0.6.0', versions['dpdfnet'])
                self.assertEqual('chatterbox-tts' in versions, filename == 'runtime-314-chatterbox.lock')
                if 'chatterbox-tts' in versions:
                    self.assertEqual(versions['sudachipy'], '0.7.0')
                    self.assertEqual(versions['sudachidict-core'], '20261015')
                    self.assertNotIn('pykakasi', versions)
                manifest.check_locked_packages(packages, lock)
                packages[0]['version'] = '2.15.0+cpu'
                with self.assertRaisesRegex(RuntimeError, 'requires torch'):
                    manifest.check_locked_packages(packages, lock)

    def test_lock_rejects_extra_missing_changed_or_ambiguous_pins(self):
        lock = self.root.parent / 'runtime.lock'
        suffix = ' --hash=sha256:' + 'a' * 64 + '\n'
        lock.write_text('Test_Pkg==1.1' + suffix, encoding='utf8')
        good = [{'name': 'test-pkg', 'version': '1.1'}]
        manifest.check_locked_packages(good, lock)
        for bad in ([], good + [{'name': 'extra', 'version': '1'}],
                    [{'name': 'test-pkg', 'version': '1.2'}]):
            with self.subTest(installed=bad), self.assertRaises(RuntimeError):
                manifest.check_locked_packages(bad, lock)
        for entry in ('Test_Pkg==1.1' + suffix + 'TeSt.pkg==1.1' + suffix,
                      'test-pkg>=1.1' + suffix, 'test-pkg==1.*' + suffix, 'test-pkg==1.1',
                      'test-pkg @ https://example.invalid/wrong-1.1-py3-none-any.whl' + suffix):
            lock.write_text(entry, encoding='utf8')
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                manifest.check_locked_packages(good, lock)

    def test_check_only_never_writes_a_manifest(self):
        make_runtime(self.root)
        manifest.main(self.root, None, 'unified')
        self.assertEqual(list(self.root.parent.iterdir()), [self.root])
        with self.assertRaisesRegex(RuntimeError, 'outside'):
            manifest.main(self.root, self.root / 'manifest.json', 'unified')

    def test_windows_ml_cannot_replace_ort_for_release(self):
        site = make_runtime(self.root)
        path = next(site.glob('onnxruntime-*.dist-info/METADATA'))
        path.write_text('Name: onnxruntime-windowsml\nVersion: 1.30.1.202610302006\n', encoding='utf-8')
        with self.assertRaisesRegex(RuntimeError, 'requires onnxruntime '):
            manifest.main(self.root, self.output, 'unified')
        self.assertFalse(self.output.exists())

    def test_unified_has_no_leftover_host_or_python39(self):
        make_runtime(self.root)
        (self.root / 'runtime-dml').mkdir()
        with self.assertRaisesRegex(RuntimeError, 'Unexpected runtime-dml'):
            manifest.runtime_packages(self.root, 'unified')
        (self.root / 'runtime-dml').rmdir()
        (self.root / 'runtime/python39.dll').touch()
        with self.assertRaisesRegex(RuntimeError, 'Unexpected Python DLL'):
            manifest.runtime_packages(self.root, 'unified')

    def test_unified_does_not_allow_torch_directml_even_without_metadata(self):
        site = make_runtime(self.root)
        (site / 'torch_directml').mkdir()
        with self.assertRaisesRegex(RuntimeError, 'torch-directml'):
            manifest.runtime_packages(self.root, 'unified')

    def test_missing_python_file_or_mismatched_dll(self):
        make_runtime(self.root)
        dll = self.root / 'runtime/python314.dll'
        dll.rename(dll.with_name('python312.dll'))
        with self.assertRaisesRegex(RuntimeError, 'file missing: python314.dll'):
            manifest.runtime_packages(self.root, 'unified')
        dll.with_name('python312.dll').rename(dll)
        (self.root / 'runtime/python.exe').unlink()
        with self.assertRaisesRegex(RuntimeError, 'file missing: python.exe'):
            manifest.runtime_packages(self.root, 'unified')

    def test_directml_wheel_cannot_replace_or_shadow_ort(self):
        site = make_runtime(self.root)
        add_package(site, 'onnxruntime-directml', '1.24.4')
        with self.assertRaisesRegex(RuntimeError, 'Conflicting providers for onnxruntime'):
            manifest.runtime_packages(self.root, 'unified')
        info = next(site.glob('onnxruntime-*.dist-info'))
        (info / 'METADATA').unlink()
        info.rmdir()
        with self.assertRaisesRegex(RuntimeError, 'requires onnxruntime '):
            manifest.runtime_packages(self.root, 'unified')

    def test_only_unified_layout_accepts_a_runtime(self):
        make_runtime(self.root)
        with self.assertRaisesRegex(ValueError, 'Unknown payload layout'):
            manifest.runtime_packages(self.root, 'compat')
        self.assertEqual(set(manifest.LAYOUTS), {'unified'})
        self.assertNotIn('runtime-dml', manifest.PINS)
        self.assertNotIn('onnxruntime-directml', manifest.PINS['runtime'])

    def test_duplicate_normalized_name_even_if_versions_match(self):
        site = make_runtime(self.root)
        add_package(site, 'example-pkg', '1')
        add_package(site, 'Example.Pkg', '1', folder='example.second')
        with self.assertRaisesRegex(RuntimeError, 'Duplicate package'):
            manifest.runtime_packages(self.root, 'unified')

    def test_duplicate_with_different_versions(self):
        site = make_runtime(self.root)
        add_package(site, 'torch', '2.4.1')
        with self.assertRaisesRegex(RuntimeError, 'Duplicate package'):
            manifest.runtime_packages(self.root, 'unified')

    def test_different_packages_cannot_claim_the_same_windows_code_file(self):
        site = make_runtime(self.root)
        first = add_package(site, 'vendor-a', '1') / 'RECORD'
        second = add_package(site, 'vendor-b', '1') / 'RECORD'
        for ext in ('py', 'pyd', 'dll'):
            with self.subTest(ext=ext):
                first.write_text(f'"shared/sub/../part,one.{ext}",,\n', encoding='utf-8')
                second.write_text(f'"SHARED\\PART,ONE.{ext.upper()}",,\n', encoding='utf-8')
                with self.assertRaisesRegex(RuntimeError, 'Conflicting file owners in runtime:') as err:
                    manifest.main(self.root, self.output, 'unified')
                for detail in ('vendor-a', 'vendor-b', f'part,one.{ext}'):
                    self.assertIn(detail, str(err.exception))
                self.assertFalse(self.output.exists())
                self.assertFalse(self.output.with_name('runtime-packages.json').exists())

    def test_namespace_packages_can_share_a_directory(self):
        site = make_runtime(self.root)
        for name in ('first', 'second'):
            info = add_package(site, name, '1')
            (info / 'RECORD').write_text(f'shared/{name}.py,,\nshared/NOTICE.txt,,\n', encoding='utf-8')
        manifest.runtime_packages(self.root, 'unified')

    def test_absolute_and_relative_record_paths_cannot_claim_the_same_file(self):
        site = make_runtime(self.root)
        first = add_package(site, 'engine', '1')
        (first / 'RECORD').write_text('engine/core.dll,,\n', encoding='utf-8')
        manifest.runtime_packages(self.root, 'unified')
        other = add_package(site, 'stale-engine', '1')
        (other / 'RECORD').write_text(f'{site.as_posix()}/engine/core.dll,,\n', encoding='utf-8')
        with self.assertRaisesRegex(RuntimeError, 'Conflicting file owners in runtime:'):
            manifest.runtime_packages(self.root, 'unified')

    def test_two_ort_distributions_are_never_allowed(self):
        site = make_runtime(self.root)
        add_package(site, 'onnxruntime-windowsml', '1.30.1.202610302006')
        with self.assertRaisesRegex(RuntimeError, 'Conflicting providers for onnxruntime'):
            manifest.runtime_packages(self.root, 'unified')

    def test_stale_ort_cuda_directory_is_rejected(self):
        site = make_runtime(self.root)
        (site / 'onnxruntime-cuda').mkdir()
        with self.assertRaisesRegex(RuntimeError, 'Unexpected onnxruntime-cuda'):
            manifest.runtime_packages(self.root, 'unified')

    def test_two_pyworld_distributions_are_never_allowed(self):
        site = make_runtime(self.root)
        add_package(site, 'pyworld-prebuilt', '0.3.6.post1')
        add_package(site, 'pyworld', '0.3.5')
        with self.assertRaisesRegex(RuntimeError, 'Conflicting providers for pyworld'):
            manifest.runtime_packages(self.root, 'unified')

    def test_malformed_metadata_is_not_ignored(self):
        site = make_runtime(self.root)
        info = add_package(site, 'extra', '1.2')
        (info / 'METADATA').write_text('Name: extra\n', encoding='utf-8')
        with self.assertRaisesRegex(RuntimeError, 'Incomplete package metadata'):
            manifest.runtime_packages(self.root, 'unified')

    def test_changed_ort_and_patched_dpdfnet_are_rejected(self):
        site = make_runtime(self.root)
        for name, version in [('onnxruntime', '1.31.0'), ('dpdfnet', '0.6.0+blackwhale.windowsml')]:
            with self.subTest(package=name):
                path = next(site.glob(f'{name}-*.dist-info/METADATA'))
                original = path.read_bytes()
                path.write_text(f'Name: {name}\nVersion: {version}\n', encoding='utf-8')
                with self.assertRaisesRegex(RuntimeError, f'requires {name} '):
                    manifest.runtime_packages(self.root, 'unified')
                path.write_bytes(original)


class ModelGateTests(unittest.TestCase):
    def test_rmvpe_asset_probe_requests_only_cpu_and_checks_output(self):
        ort, np = Mock(), Mock()
        session = ort.InferenceSession.return_value
        session.get_providers.return_value = ['CPUExecutionProvider']
        session.get_inputs.return_value = [Mock()]
        session.run.return_value = [Mock(shape=(1, 32, 360))]
        np.isfinite.return_value.all.return_value = True
        verifier.verify_rmvpe(Path('root'), ort, np)
        kwargs = ort.InferenceSession.call_args.kwargs
        self.assertEqual(kwargs['providers'], ['CPUExecutionProvider'])
        self.assertFalse(kwargs['enable_fallback'])
        np.isfinite.return_value.all.return_value = False
        with self.assertRaisesRegex(RuntimeError, 'Invalid RMVPE output'):
            verifier.verify_rmvpe(Path('root'), ort, np)
        session.get_providers.return_value = ['OpenVINOExecutionProvider', 'CPUExecutionProvider']
        with self.assertRaisesRegex(RuntimeError, 'CPU-only'):
            verifier.verify_rmvpe(Path('root'), ort, np)

    def test_dpdfnet_requires_selected_ort_distribution(self):
        with patch.object(verifier.importlib.metadata, 'requires', return_value=['onnxruntime>=1.20']):
            verifier.check_dpdfnet_dependency('1.32.0')
            with self.assertRaisesRegex(RuntimeError, 'DPDFNet requires'):
                verifier.check_dpdfnet_dependency('1.19.2')
        for dependencies in ([], ['onnxruntime-windowsml>=1.20'], ['onnxruntime', 'onnxruntime-gpu']):
            with self.subTest(dependencies=dependencies), patch.object(
                    verifier.importlib.metadata, 'requires', return_value=dependencies):
                with self.assertRaises(RuntimeError):
                    verifier.check_dpdfnet_dependency('1.32.0')


if __name__ == '__main__':
    unittest.main()
