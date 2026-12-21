import base64
import hashlib
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    'prepare_numba', Path(__file__).resolve().parents[1] / 'packaging/prepare_numba.py')
prep = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prep)


class NumbaPreparationTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        top = Path(tmp.name).resolve()
        self.runtime = top / 'stage/runtime'
        self.site = self.runtime / 'Lib/site-packages'
        self.backup = top / 'backup'
        self.record = self.site / prep.RECORD
        rows = ['ordinary/module.py,,\r\n']
        for mapping in (prep.HEADERS, prep.NOTICES):
            fake = {}
            for entry in mapping:
                data = ('test ' + entry).encode()
                path = self.site / entry
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                fake[entry] = hashlib.sha256(data).hexdigest()
                sig = base64.urlsafe_b64encode(bytes.fromhex(fake[entry])).rstrip(b'=').decode()
                rows.append(f'{entry},sha256={sig},{len(data)}\r\n')
            mock = patch.dict(mapping, fake)
            mock.start()
            self.addCleanup(mock.stop)
        self.raw = (''.join(rows) + prep.RECORD + ',,\r\n').encode()
        self.record.write_bytes(self.raw)

    def apply(self):
        return prep.prepare(self.runtime, 'apply', self.backup)

    def test_apply_idempotence_and_restore(self):
        with self.assertRaises(ValueError):
            prep.prepare(self.runtime)
        self.assertEqual(self.apply(), 'prepared')
        self.assertEqual(prep.prepare(self.runtime), 'clean')
        self.assertNotIn(b'cuda_fp16', self.record.read_bytes())
        self.assertEqual(self.apply(), 'clean')
        self.assertEqual(prep.prepare(self.runtime, 'restore', self.backup), 'restored')
        self.assertEqual(self.record.read_bytes(), self.raw)
        for entry, expected in prep.HEADERS.items():
            self.assertEqual(hashlib.sha256((self.site / entry).read_bytes()).hexdigest(), expected)

    def test_modify_or_misplace_backup(self):
        with self.assertRaises(ValueError):
            prep.prepare(self.runtime, 'apply', self.runtime.parent / 'inside')
        self.apply()
        (self.backup / 'RECORD').write_bytes(self.raw + b'new.py,,\n')
        with self.assertRaises(ValueError):
            prep.prepare(self.runtime, 'restore', self.backup)
        self.assertEqual(prep.prepare(self.runtime), 'clean')

    def test_partial_or_changed_input_refused(self):
        path = self.site / next(iter(prep.HEADERS))
        path.write_bytes(b'unreviewed')
        with self.assertRaises(ValueError):
            self.apply()
        path.unlink()
        with self.assertRaises(ValueError):
            self.apply()
        self.assertFalse(self.backup.exists())

    def test_failed_write_rolls_back(self):
        with patch.object(prep, 'replace_record', side_effect=OSError):
            with self.assertRaises(OSError):
                self.apply()
        self.assertEqual(self.record.read_bytes(), self.raw)
        for entry, digest in prep.HEADERS.items():
            prep.original(self.site, entry, digest)

    def test_stale_record_and_missing_notice_refused(self):
        self.apply()
        cleaned = self.record.read_bytes()
        self.record.write_bytes(self.raw)
        with self.assertRaises(ValueError):
            prep.prepare(self.runtime)
        self.record.write_bytes(cleaned)
        (self.site / next(iter(prep.NOTICES))).unlink()
        with self.assertRaises(FileNotFoundError):
            prep.prepare(self.runtime)
