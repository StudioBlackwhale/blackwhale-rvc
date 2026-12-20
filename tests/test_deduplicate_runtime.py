"""Exercise only synthetic, temporary files. Windows shell integration is checked separately."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / "packaging" / "deduplicate_runtime.py"
spec = importlib.util.spec_from_file_location("runtime_links", SOURCE)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


class LinkTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.top = Path(temp.name).resolve()
        self.runtime = self.top / "한글 시험" / "runtime"
        self.journal = self.top / "recovery.json"
        self.paths = []
        groups = []
        for index, (_, _, names) in enumerate(tool.GROUPS):
            payload = bytes([index + 10]) * 29
            groups.append((hashlib.sha256(payload).hexdigest(), len(payload), names))
            for name in names:
                f = self.runtime / name
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(payload)
                self.paths.append(f)
        self.enterContext(patch.object(tool, "GROUPS", tuple(groups)))
        self.idle = self.enterContext(patch.object(tool, "_idle"))

    def action(self, which):
        return tool.run(which, self.runtime, self.journal)

    def test_lifecycle(self):
        stamps = [p.stat().st_mtime_ns for p in self.paths]
        before = [p.read_bytes() for p in self.paths]
        outside = self.runtime / "presets.json"
        outside.write_bytes(before[0])
        self.assertEqual(self.action("plan")["eligible_bytes"], 145)
        self.assertFalse(self.journal.exists())
        self.action("apply")
        self.action("apply")
        self.assertEqual(self.action("verify")["linked_files"], 5)
        self.assertEqual([p.stat().st_nlink for p in self.paths], [5] * 5 + [2] * 2)
        self.assertEqual(outside.stat().st_nlink, 1)
        self.action("restore")
        self.assertEqual(self.action("verify")["shared_bytes"], 0)
        self.assertEqual([p.stat().st_mtime_ns for p in self.paths], stamps)
        self.assertEqual([p.read_bytes() for p in self.paths], before)
        self.assertTrue(all(p.stat().st_nlink == 1 for p in self.paths))

    def test_cancelled_operations(self):
        real = os.replace
        def fail(src, dst):
            if dst == self.paths[2]:
                raise InterruptedError
            return real(src, dst)

        for phase in ("apply", "restore"):
            with patch.object(os, "replace", side_effect=fail):
                with self.assertRaises(InterruptedError):
                    self.action(phase)
            with self.assertRaises(ValueError):
                self.action("verify")
            self.assertEqual(self.action("plan")["pending"], 1)
            self.action(phase)
        self.assertEqual(self.action("verify")["phase"], "restored")

    def test_rollback_of_interrupted_apply(self):
        with patch.object(tool, "_replace", side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.action("apply")
        self.assertEqual(self.action("restore")["phase"], "restored")

    def test_busy(self):
        self.idle.side_effect = RuntimeError("busy")
        with self.assertRaises(RuntimeError):
            self.action("apply")
        self.assertFalse(self.journal.exists())

    def test_wrong_content_stops_before_first_group(self):
        self.paths[-1].write_bytes(b"x" * 29)
        with self.assertRaises(ValueError):
            self.action("apply")
        self.assertFalse(self.journal.exists())
        self.assertEqual(self.paths[0].stat().st_nlink, 1)

    def test_external_alias(self):
        os.link(self.paths[1], self.top / "outside")
        with self.assertRaises(ValueError):
            self.action("apply")

    def test_do_not_follow_redirects(self):
        source = self.paths[0]
        other = self.top / "outside"
        source.rename(other)
        try:
            source.symlink_to(other)
        except OSError:
            fake = patch.object(tool.stat, "S_ISLNK", return_value=True)
            with fake, self.assertRaises(ValueError):
                self.action("plan")
        else:
            with self.assertRaises(ValueError):
                self.action("apply")

    def test_modified_copy_refuses_restoration(self):
        self.action("apply")
        self.paths[-1].write_bytes(b"X" * 29)
        for action in ("restore", "verify"):
            with self.assertRaises(ValueError):
                self.action(action)
        self.assertEqual(self.paths[-1].read_bytes(), b"X" * 29)

    def test_external_journal_only(self):
        for jp in (self.runtime / "x.json", self.runtime.parent / "settings.json", self.top / "no.txt"):
            with self.assertRaises(ValueError):
                tool.run("plan", self.runtime, jp)
        self.assertFalse(self.journal.exists())

    def test_invalid_journal(self):
        self.action("apply")
        state = json.loads(self.journal.read_text(encoding="utf8"))
        state["token"] = "../unsafe"
        self.journal.write_text(json.dumps(state), encoding="utf8")
        with self.assertRaises(ValueError):
            self.action("restore")
        self.assertTrue(self.paths[0].samefile(self.paths[1]))


if __name__ == "__main__":
    unittest.main()
