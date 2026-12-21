"""Exercise wrapper cleanup only in a disposable, minimal staged runtime."""
import base64
import hashlib
import importlib.util
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("prepare_stage_cli", Path(__file__).resolve().parents[1] / "packaging/prepare_stage_cli.py")
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


class StagingTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.stage = Path(scratch.name).resolve() / "stage"
        site = self.stage / "runtime/Lib/site-packages"
        self.bin = site / "bin"
        self.bin.mkdir(parents=True)
        (self.stage / "runtime/python.exe").touch()
        (site / "torch-2.15.0+cpu.dist-info").mkdir()
        (site / "torch-2.15.0+cpu.dist-info/RECORD").touch()
        self.record = site / "numba-1.0.dist-info/RECORD"
        self.record.parent.mkdir()
        self.tool = self.bin / "numba"
        body = b"#!build/python.exe\n"
        self.tool.write_bytes(body)
        sig = base64.urlsafe_b64encode(hashlib.sha256(body).digest()).decode().rstrip("=")
        self.record.write_bytes(f"bin/numba,sha256={sig},{len(body)}\nnumba/module.py,,\n".encode())

    def test_verified_wrapper_removed_and_record_preserved(self):
        self.assertEqual(cli.run(self.stage,"cpu",True)[:2], (1,1))
        self.assertEqual(self.record.read_bytes(), b"numba/module.py,,\n")
        self.assertEqual(cli.run(self.stage,"cpu",False), (0,0,0))
        self.assertFalse(self.tool.exists())

    def test_changed_file_or_non_staging_target_is_rejected(self):
        initial = self.record.read_bytes()
        self.tool.write_bytes(b"edited")
        with self.assertRaises(ValueError):
            cli.run(self.stage,"cpu",True)
        (self.stage / "rvc-build.json").touch()
        with self.assertRaises(ValueError):
            cli.run(self.stage,"cpu",True)
        self.assertEqual(self.tool.read_bytes(), b"edited")
        self.assertEqual(self.record.read_bytes(), initial)
