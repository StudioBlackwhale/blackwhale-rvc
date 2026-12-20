"""Offline native staging tests on tiny stand-ins. No compiler or registered GPU needed."""
import base64
import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

SCRIPT = Path(__file__).resolve().parents[1] / "packaging" / "stage_native.py"
SPEC = importlib.util.spec_from_file_location("stage_native", SCRIPT)
native = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(native)


class NativeStagingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.runtime = self.root / "runtime"
        site = self.runtime / "Lib/site-packages"
        self.capi = site / "onnxruntime/capi"
        self.capi.mkdir(parents=True)
        self.record = site / "onnxruntime-1.dist-info/RECORD"
        self.record.parent.mkdir()
        self.other = site / "dpdfnet-1.dist-info/RECORD"
        self.other.parent.mkdir()
        self.archive = self.root / "offline.zip"
        self.vendor = self.runtime / "vendor-ep"
        self.bridge = self.capi / "onnxruntime_providers_shared.dll"
        self.lock = {"onnxruntime": "1", "dpdfnet": "1", "files": {}, "components": {}}
        self.raw = b'"quoted,path",untouched,42\r\n'
        for name in sorted(native.ORT_FILES):
            data = name.encode()
            self.lock["files"][name] = hashlib.sha256(data).hexdigest()
            (self.capi / name).write_bytes(data)
            self.raw += self.row("onnxruntime/capi/" + name, data)
        self.record.write_bytes(self.raw)
        self.other.write_bytes(b"dpdfnet/__init__.py,,\n")
        with ZipFile(self.archive, "w") as z:
            for name in ("amd/plugin.dll", "amd/notices/LICENSE", "intel/gpu.dll"):
                self.lock["components"][name] = hashlib.sha256(name.encode()).hexdigest()
                z.writestr(name, name)

    @staticmethod
    def row(path, data):
        encoded = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")
        return f"{path},sha256={encoded},{len(data)}\r\n".encode()

    def prepare(self):
        native.prepare(self.runtime, self.archive, self.lock)

    def unchanged(self):
        self.assertEqual(self.record.read_bytes(), self.raw)
        self.assertFalse(self.vendor.exists())

    def test_round_trip_uses_original_bridge_and_record(self):
        self.prepare()
        native.verify(self.runtime, self.lock)
        self.assertEqual(self.bridge.read_bytes(), self.bridge.name.encode())
        self.assertEqual(self.record.read_bytes(), self.raw)
        with self.assertRaises(FileExistsError):
            self.prepare()
        native.verify(self.runtime, self.lock)

    def add_generated(self):
        (self.capi.parents[1] / "bin").mkdir()
        result = {}
        for rec, name in ((self.record, "bin/onnxruntime_test.exe"),
                          (self.other, "bin/dpdfnet.exe"),
                          (self.record, "onnxruntime-1.dist-info/uv_cache.json")):
            path = self.capi.parents[1] / name
            data = name.encode()
            path.write_bytes(data)
            rec.write_bytes(rec.read_bytes() + self.row(name, data))
            result[path] = rec
        return result

    def test_generated_entries_removed_but_other_record_rows_stay(self):
        files = self.add_generated()
        self.prepare()
        for path, rec in files.items():
            self.assertFalse(path.exists())
            self.assertNotIn(path.name.encode(), rec.read_bytes())
        self.assertIn(b'"quoted,path",untouched,42', self.record.read_bytes())
        self.assertIn(b"dpdfnet/__init__.py", self.other.read_bytes())
        native.verify(self.runtime, self.lock)

    def test_generated_entry_ownership_required(self):
        files = self.add_generated()
        path = next(iter(files))
        path.write_bytes(b"unexpected")
        with self.assertRaisesRegex(ValueError, "Invalid RECORD"):
            self.prepare()
        self.assertEqual(path.read_bytes(), b"unexpected")
        self.assertFalse(self.vendor.exists())

    def test_unexpected_directml_or_other_provider_dll_rejected(self):
        for name in ("DirectML.dll", "onnxruntime_providers_cuda.dll"):
            with self.subTest(name=name):
                (self.capi / name).touch()
                with self.assertRaisesRegex(ValueError, "Unexpected ONNX Runtime files"):
                    self.prepare()
                (self.capi / name).unlink()
                self.unchanged()

    def test_untrusted_zip_member_is_never_extracted(self):
        with ZipFile(self.archive, "a") as z:
            z.writestr("../outside", "bad")
        with self.assertRaises(ValueError):
            self.prepare()
        self.unchanged()

    def test_wrong_bridge_is_rejected(self):
        self.bridge.write_bytes(b"wrong revision")
        with self.assertRaises(ValueError):
            self.prepare()
        self.unchanged()

    def test_active_app_is_rejected(self):
        (self.root / "rvc-build.json").write_bytes(b"{}")
        with self.assertRaises(ValueError):
            self.prepare()
        self.unchanged()

    def test_final_check_failure_restores_original_layout(self):
        files = self.add_generated()
        before = {p: p.read_bytes() for p in (*files, self.record, self.other)}
        with patch.object(native, "verify", side_effect=RuntimeError("late failure")):
            with self.assertRaises(RuntimeError):
                self.prepare()
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content)
        self.assertFalse(self.vendor.exists())

    def test_modified_vendor_module_is_detected(self):
        self.prepare()
        (self.vendor / "intel/gpu.dll").write_bytes(b"mismatch")
        with self.assertRaises(ValueError):
            native.verify(self.runtime, self.lock)

    def test_missing_notice_is_detected(self):
        self.prepare()
        (self.vendor / "amd/notices/LICENSE").unlink()
        with self.assertRaises(ValueError):
            native.verify(self.runtime, self.lock)

    def test_duplicate_record_blocks_staging(self):
        self.raw += self.raw.splitlines(keepends=True)[1]
        self.record.write_bytes(self.raw)
        with self.assertRaises(ValueError):
            self.prepare()
        self.unchanged()

    def test_lock_matches_runtime_pins_and_driver_boundaries(self):
        lock = native.load_lock()
        self.assertIn("amd/migraphx_gpu.dll", lock["components"])
        self.assertIn("intel/onnxruntime_providers_openvino_plugin.dll", lock["components"])
        for name in ("amdhip64_7.dll", "amdmlss.dll", "DirectML.dll", "hip-backend.dll"):
            self.assertNotIn("amd/" + name, lock["components"])


if __name__ == "__main__":
    unittest.main()
