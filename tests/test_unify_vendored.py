"""Exercise staged vendoring against a small disposable RECORD fixture."""
import base64
import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

FILE = Path(__file__).resolve().parents[1] / 'packaging/unify_vendored.py'
spec = importlib.util.spec_from_file_location('unify_vendored', FILE)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def line(name, data):
    value = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip('=')
    return f'{name},sha256={value},{len(data)}\n'.encode()


class UnifyVendoredTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.stage = self.root / '시험 복제본'
        self.site = self.stage / 'runtime/Lib/site-packages'
        self.backup = self.root / 'copy'
        common = {}
        for name in ('packaging', 'platformdirs'):
            record = name + '.dist-info/RECORD'
            filename = name + '/__init__.py'
            self.put(filename, b'common')
            rows = line(filename, b'common') + f'{record},,\n'.encode()
            self.put(record, rows)
            common[record] = hashlib.sha256(rows).hexdigest()
        original = updated = f'{mod.RECORD},,\n'.encode()
        for folder in mod.FOLDERS:
            info = folder.endswith('.dist-info')
            filename = mod.VENDOR + folder + ('/licenses/LICENSE' if info else '/__init__.py')
            data = folder.encode()
            self.put(filename, data)
            original += line(filename, data)
            if info:
                updated += line(mod.LICENSES + folder.split('-')[0] + '/LICENSE', data)
        self.put(mod.RECORD, original)
        self.put('torch/_vendor/packaging/version.py', b'unrelated')
        self.before = self.snapshot()
        repl = patch.multiple(mod, COMMON=common, ORIGINAL=hashlib.sha256(original).hexdigest(),
                              UNIFIED=hashlib.sha256(updated).hexdigest())
        repl.start()
        self.addCleanup(repl.stop)

    def put(self, path, data):
        dest = self.site / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)

    def snapshot(self):
        return {p.relative_to(self.site).as_posix(): p.read_bytes()
                for p in self.site.rglob('*') if p.is_file()}

    def act(self, action):
        return mod.run(action, self.stage, self.backup)

    def test_speech_step_cannot_run_on_a_core_only_stage(self):
        self.act('apply')
        unchanged = self.snapshot()
        other = self.root / 'second'
        with self.assertRaises((OSError, ValueError)):
            mod.run('apply', self.stage, other, speech=True)
        self.assertFalse(other.exists())
        self.assertEqual(self.snapshot(), unchanged)

    def test_speech_step_is_independent_and_reversible(self):
        self.act('apply')
        notices = self.snapshot()
        group = mod.group_for(True)
        first = (self.site / mod.RECORD).read_bytes()
        original = updated = first
        for folder in group.folders:
            info = folder.endswith('.dist-info')
            filename = mod.VENDOR + folder + ('/licenses/LICENSE' if info else '/__init__.py')
            data = folder.encode()
            self.put(filename, data)
            original += line(filename, data)
            if info:
                updated += line(group.licenses + folder.split('-')[0] + '/LICENSE', data)
        self.put(mod.RECORD, original)
        prior = self.snapshot()
        alternate = group._replace(original=hashlib.sha256(original).hexdigest(),
                                   unified=hashlib.sha256(updated).hexdigest(), common=mod.COMMON)
        backup = self.root / 'speech'

        def step(name):
            return mod.run(name, self.stage, backup, speech=True)

        with patch.object(mod, 'group_for', return_value=alternate):
            self.assertEqual(step('plan')['preserved_licenses'], 2)
            self.assertEqual(step('apply')['removed'], 4)
            self.assertTrue(step('verify')['verified'])
            files = self.snapshot()
            for k in notices:
                if k.startswith(mod.LICENSES):
                    self.assertEqual(notices[k], files[k])
            self.assertEqual(files[group.licenses + 'zipp/LICENSE'], b'zipp-3.23.0.dist-info')
            self.assertEqual(files[group.licenses + 'importlib_metadata/LICENSE'],
                             b'importlib_metadata-8.7.1.dist-info')
            self.assertTrue(step('restore')['restored'])
        self.assertEqual(self.snapshot(), prior)

    def test_restore_exact_record_and_preserve_notices(self):
        self.assertEqual(self.act('plan')['removed'], 4)
        self.assertEqual(self.before, self.snapshot())
        self.assertFalse(self.backup.exists())
        self.act('apply')
        self.assertTrue(self.act('verify')['verified'])
        files = self.snapshot()
        self.assertFalse(any(n.startswith(mod.VENDOR) for n in files))
        self.assertEqual(files['torch/_vendor/packaging/version.py'], b'unrelated')
        self.assertEqual(files[mod.LICENSES + 'packaging/LICENSE'], b'packaging-26.0.dist-info')
        self.act('restore')
        self.assertEqual(self.before, self.snapshot())

    def test_stop_on_changed_package_or_untracked_file(self):
        for p in ('packaging/__init__.py', mod.VENDOR + 'platformdirs/extra.py', mod.RECORD):
            with self.subTest(p=p):
                self.put(p, b'new')
                with self.assertRaises(ValueError):
                    self.act('apply')
                self.assertFalse(self.backup.exists())
                if p in self.before:
                    self.put(p, self.before[p])
                else:
                    (self.site / p).unlink()

    def test_refuse_development_and_registered_tree(self):
        for flag in ('rvc-build.json', 'Uninstall.exe', 'unins000.exe'):
            (self.stage / flag).touch()
            with self.assertRaises(ValueError):
                self.act('apply')
            (self.stage / flag).unlink()
        with self.assertRaises(ValueError):
            mod.run('apply', self.stage, self.site / 'backup')
        self.assertEqual(self.before, self.snapshot())

    def test_restore_refuses_conflicting_new_file(self):
        self.act('apply')
        self.put(mod.VENDOR + 'packaging/__init__.py', b'new')
        before = self.snapshot()
        with self.assertRaises(ValueError):
            self.act('restore')
        self.assertEqual(before, self.snapshot())

    def test_failed_postcheck_rolls_back(self):
        with patch.object(mod, 'check', side_effect=[None, OSError('interrupted')]):
            with self.assertRaises(OSError):
                self.act('apply')
        self.assertEqual(self.before, self.snapshot())

    def test_restore_resumes_partial_change_without_overwrite(self):
        self.act('apply')
        p = mod.VENDOR + 'platformdirs/__init__.py'
        self.put(p, self.before[p])
        self.act('restore')
        self.assertEqual(self.before, self.snapshot())

    def test_restore_refuses_corrupt_backup(self):
        self.act('apply')
        (self.backup / mod.RECORD).write_bytes(b'broken')
        before = self.snapshot()
        with self.assertRaises(ValueError):
            self.act('restore')
        self.assertEqual(before, self.snapshot())


if __name__ == '__main__':
    unittest.main()
