import importlib.util
import tempfile
import unittest
import zipfile
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch


script = Path(__file__).resolve().parents[1] / 'packaging' / 'build_setup_archive.py'
spec = importlib.util.spec_from_file_location('build_setup_archive', script)
archive = importlib.util.module_from_spec(spec)
spec.loader.exec_module(archive)


class SetupArchiveTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        directory = Path(work.name)
        self.exe = directory / 'Setup.exe'
        self.data = directory / 'Setup-1.bin'
        self.output = directory / 'Setup.zip'
        self.exe.write_bytes(b'MZ' * 50)
        self.data.write_bytes(b'1234' * 1000)
        self.digest = sha256(self.data.read_bytes()).hexdigest()

    def build(self):
        return archive.build(self.exe, self.data, self.output, self.digest.upper())

    def test_zip64_pair(self):
        # Require ZIP64 with a tiny dummy payload on all test machines.
        with patch.object(zipfile, 'ZIP64_LIMIT', 2048):
            result = self.build()
            self.assertEqual(result[self.data.name], self.digest)
            with zipfile.ZipFile(self.output) as z:
                self.assertEqual(z.namelist(), [self.exe.name, self.data.name])
                self.assertEqual(z.getinfo(self.data.name).extract_version, 45)
                self.assertEqual(z.getinfo(self.data.name).compress_type, zipfile.ZIP_STORED)
                self.assertEqual(z.read(self.exe.name), self.exe.read_bytes())
                self.assertEqual(z.read(self.data.name), self.data.read_bytes())

    def test_pinned_slice_digest(self):
        self.data.write_bytes(b'0000' * 1000)
        with self.assertRaisesRegex(ValueError, 'checksum'):
            self.build()
        self.assertFalse(self.output.exists())

    def test_refuse_previous_output(self):
        self.output.write_bytes(b'existing')
        with self.assertRaises(FileExistsError):
            self.build()
        self.assertEqual(self.output.read_bytes(), b'existing')

    def test_wrong_slice_name(self):
        self.data = self.data.with_name('unrelated.bin')
        with self.assertRaisesRegex(ValueError, 'filename'):
            self.build()
        self.assertFalse(self.output.exists())


if __name__ == '__main__':
    unittest.main()
