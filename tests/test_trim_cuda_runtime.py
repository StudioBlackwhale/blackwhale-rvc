"""No real torch runtime or accelerator is required for these checks."""
import base64
import hashlib
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / 'packaging' / 'trim_cuda_runtime.py'
spec = importlib.util.spec_from_file_location('trim_cuda_runtime', SOURCE)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


class CudaTrimTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name).resolve()
        self.stage = root / '임시 사본'
        self.backup = root / 'backup'
        package = self.stage / 'runtime/Lib/site-packages'
        self.lib = package / 'torch/lib'
        self.record = package / tool.DIST / 'RECORD'
        self.record.parent.mkdir(parents=True)
        self.lib.mkdir(parents=True)
        self.untouched = self.lib / 'cusolver64_12.dll'
        self.untouched.write_bytes(b'keep')
        lines = [f'{tool.DIST}/RECORD,,\r\n', 'torch/keep.py,,\r\n']
        files = {}
        for n in tool.REMOVED:
            data = n.encode()
            (self.lib / n).write_bytes(data)
            digest = hashlib.sha256(data)
            files[n] = (len(data), digest.hexdigest())
            val = base64.urlsafe_b64encode(digest.digest()).decode().rstrip('=')
            lines.append(f'torch/lib/{n},sha256={val},{len(data)}\r\n')
        self.original = ''.join(lines).encode()
        self.record.write_bytes(self.original)
        self.expected = ''.join(lines[:2]).encode()
        self.enterContext(patch.object(tool, 'REMOVED', files))

    def assert_original(self):
        self.assertEqual(self.original, self.record.read_bytes())
        for name in tool.REMOVED:
            self.assertEqual(name.encode(), (self.lib / name).read_bytes())
        self.assertEqual(b'keep', self.untouched.read_bytes())

    def test_only_read_only_check_can_use_target_interpreter(self):
        tool.run(self.stage, 'apply', self.backup)
        with patch.object(tool.sys, 'executable', str(self.stage / 'runtime' / 'python.exe')):
            self.assertEqual(tool.run(self.stage, 'check'), 'trimmed')
            for operation in ('restore', 'apply'):
                with self.subTest(operation=operation), self.assertRaisesRegex(ValueError, 'separate Python'):
                    tool.run(self.stage, operation, self.backup)
        self.assertEqual(self.record.read_bytes(), self.expected)

    def test_round_trip_and_repeated_apply(self):
        with self.assertRaises(ValueError):
            tool.run(self.stage, 'check')
        tool.run(self.stage, 'apply', self.backup)
        self.assertEqual(self.record.read_bytes(), self.expected)
        self.assertEqual(tool.run(self.stage, 'apply', self.backup), 'trimmed')
        tool.run(self.stage, 'check')
        self.assertEqual(b'keep', self.untouched.read_bytes())
        self.assertFalse(any((self.lib / n).exists() for n in tool.REMOVED))
        tool.run(self.stage, 'restore', self.backup)
        self.assert_original()

    def test_existing_or_in_payload_backup_rejected(self):
        self.backup.mkdir()
        for folder in (self.backup, self.stage / 'backup'):
            with self.assertRaises((ValueError, FileExistsError)):
                tool.run(self.stage, 'apply', folder)
            self.assert_original()

    def test_record_integrity_and_binary_pins(self):
        p = self.lib / next(iter(tool.REMOVED))
        raw = p.read_bytes()
        p.write_bytes(bytes(len(raw)))
        with self.assertRaises(ValueError):
            tool.run(self.stage, 'apply', self.backup)
        p.write_bytes(raw)
        self.record.write_bytes(self.original.replace(b'sha256=', b'sha999='))
        with self.assertRaises(ValueError):
            tool.run(self.stage, 'apply', self.backup)
        self.assertFalse(self.backup.exists())
        self.record.write_bytes(self.original)
        self.assert_original()

    def test_manifest_failure_rolls_back_both_dlls(self):
        with patch.object(tool, 'atomic_record', side_effect=OSError):
            with self.assertRaises(OSError):
                tool.run(self.stage, 'apply', self.backup)
        self.assert_original()

    def test_refuse_restore_to_modified_installation(self):
        tool.run(self.stage, 'apply', self.backup)
        raw = self.expected + b'added.py,,\n'
        self.record.write_bytes(raw)
        with self.assertRaises(ValueError):
            tool.run(self.stage, 'restore', self.backup)
        self.assertEqual(raw, self.record.read_bytes())
        self.assertFalse(any((self.lib / n).exists() for n in tool.REMOVED))

    def test_notice_failure_if_inventory_missing(self):
        with self.assertRaises(FileNotFoundError):
            tool.verify_notices(self.stage)


if __name__ == '__main__':
    unittest.main()
