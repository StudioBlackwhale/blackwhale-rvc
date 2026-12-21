"""Temporary helper allowlist and pinned-baseline checks. No installer execution."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


FILE = Path(__file__).resolve().parents[1] / "packaging/build_upgrade_inputs.py"
spec = importlib.util.spec_from_file_location("build_upgrade_inputs", FILE)
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class UpgradeInputsTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.root = Path(home.name)
        self.stage = self.root / "stage"
        self.scripts = self.root / "dev"
        self.output = self.root / "build"
        self.old = self.root / "3.1.3.json"
        self.new = self.root / "4.0.json"
        self.old.write_bytes(b"sample old")
        (self.stage / "runtime").mkdir(parents=True)
        self.scripts.mkdir()
        for name in builder.SCRIPTS:
            if name.endswith('.json'):
                (self.scripts / name).write_bytes((FILE.parent / name).read_bytes())
            else:
                (self.scripts / name).write_text("pass", encoding="ascii")
        self.rows = []
        for name in (".env", "BlackwhaleRVC.exe", *("runtime/" + n for n in builder.RUNTIME)):
            payload = name.encode("ascii")
            (self.stage / name).write_bytes(payload)
            self.rows.append(dict(path=name, size=len(payload), sha256=hashlib.sha256(payload).hexdigest()))
        self.new.write_text(json.dumps(self.rows), encoding="utf-8")
        for name, value in (("__file__", str(self.scripts / FILE.name)),
                            ("BASELINE_SHA256", builder._digest(self.old))):
            change = patch.object(builder, name, value)
            change.start()
            self.addCleanup(change.stop)

    def build(self):
        return builder.build(self.stage, self.old, self.new, self.output)

    def test_extract_only_private_inputs_from_fixed_names(self):
        (self.stage / "runtime/python314._pth").write_text("import site\n", encoding="ascii")
        count = self.build()
        self.assertEqual((self.output / "python314._pth").read_text().splitlines(), ["python314.zip", "."])
        self.assertEqual(self.old.read_bytes(), (self.output / "previous.json").read_bytes())
        self.assertEqual(self.new.read_bytes(), (self.output / "current.json").read_bytes())
        lines = (self.output / "files.iss").read_text().splitlines()
        self.assertEqual(count, len(lines) - 1)
        self.assertEqual(count, len(builder.RUNTIME) + len(builder.SCRIPTS) + 3)
        self.assertEqual(lines[0], f"#define BWUpgradeFileCount {count}")
        for line in lines[1:]:
            self.assertIn(r'DestDir: "{tmp}\bw-migration"; Flags: dontcopy noencryption', line)
            self.assertNotIn("site-packages", line)
            self.assertNotIn("*", line)
        with self.assertRaises(FileExistsError):
            self.build()

    def test_other_previous_version_or_modified_manifest_rejected(self):
        self.old.write_bytes(b"modified")
        with self.assertRaisesRegex(ValueError, "Unrecognized"):
            self.build()
        self.assertFalse(self.output.exists())

    def test_mismatched_python_files_rejected(self):
        path = self.stage / "runtime/python314.zip"
        path.write_bytes(b"x" * path.stat().st_size)
        with self.assertRaisesRegex(ValueError, "differs"):
            self.build()
        self.assertFalse(self.output.exists())

    def test_no_dual_runtime_or_ambiguous_paths(self):
        for bad in ("runtime-dml/python312.dll", "runtime/python39.dll", "Runtime/PYTHON.EXE",
                    "../stray.py", "D:/file", "runtime//x.py"):
            with self.subTest(path=bad):
                extra = dict(self.rows[0], path=bad)
                self.new.write_text(json.dumps(self.rows + [extra]), encoding="utf-8")
                with self.assertRaises(ValueError):
                    self.build()
                self.assertFalse(self.output.exists())

    def test_unknown_release_table_rejected(self):
        (self.scripts / "legacy-releases.json").write_text("{}", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "Unrecognized legacy release catalog"):
            self.build()
        self.assertFalse(self.output.exists())

    def test_missing_runtime_file_in_manifest(self):
        self.new.write_text(json.dumps(self.rows[:-1]), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "differs"):
            self.build()

    def test_no_helper_written_to_payload_or_source(self):
        for folder in (self.stage, self.scripts):
            self.output = folder / "temp"
            with self.assertRaisesRegex(ValueError, "independent"):
                self.build()
            self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
