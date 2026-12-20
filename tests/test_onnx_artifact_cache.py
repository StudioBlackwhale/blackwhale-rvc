import errno
import json
from concurrent.futures import CancelledError, ThreadPoolExecutor
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from infer.modules.onnx import artifact_cache as cache


class CacheTests(unittest.TestCase):
    def setUp(self):
        parent = tempfile.TemporaryDirectory()
        self.addCleanup(parent.cleanup)
        self.root = Path(parent.name)
        self.key = dict(model="m", exporter="a", opset=18, precision="fp32", runtime="1")
        self.built = 0

    def build(self, scratch, folder):
        self.built += 1
        (scratch / "private.npz").write_bytes(b"input")
        for name in cache.FILES:
            (folder / name).write_bytes(name.encode())

    def verify(self, scratch, folder):
        for name in cache.FILES:
            self.assertEqual((folder / name).read_bytes(), name.encode())

    def run_cache(self, **overrides):
        args = dict(root=self.root, identity=self.key, build=self.build, verify=self.verify)
        args.update(overrides)
        return cache.prepare(**args)

    def test_reuse_and_identity(self):
        folder, hit = self.run_cache()
        self.assertFalse(hit)
        self.assertEqual({f.name for f in folder.iterdir()}, set(cache.FILES))
        self.assertEqual(self.run_cache(), (folder, True))
        for field in self.key:
            other, hit = self.run_cache(identity={**self.key, field: "changed"})
            self.assertFalse(hit)
            self.assertNotEqual(folder, other)
        self.assertEqual(self.run_cache(), (folder, True))

    def test_missing_corrupt_or_extra_file_rebuilds(self):
        folder, _ = self.run_cache()
        for name in cache.FILES:
            for missing in (True, False):
                path = folder / name
                if missing:
                    path.unlink()
                else:
                    path.write_bytes(b"x" * path.stat().st_size)
                folder, hit = self.run_cache()
                self.assertFalse(hit)
                self.verify(None, folder)
        (folder / "unexpected").touch()
        self.assertFalse(self.run_cache()[1])

    def test_corrupt_pointer_cannot_escape_cache(self):
        folder, _ = self.run_cache()
        marker = folder.parent / "current.json"
        record = json.loads(marker.read_text(encoding="utf-8"))
        for value in ("{", "[]", json.dumps({**record, "generation": "../" + folder.name})):
            marker.write_text(value, encoding="utf-8")
            self.assertFalse(self.run_cache()[1])
        self.verify(None, folder)

    def test_cancel_before_lock_and_after_export(self):
        event = threading.Event()
        event.set()
        with self.assertRaises(CancelledError):
            self.run_cache(cancel=event.is_set)
        self.assertEqual(self.built, 0)
        event.clear()

        def abort(work, folder):
            self.build(work, folder)
            event.set()

        with self.assertRaises(CancelledError):
            self.run_cache(build=abort, cancel=event.is_set, verify=lambda *_: self.fail())
        self.assertFalse(list(self.root.rglob("current.json")))
        self.assertFalse(self.run_cache()[1])

    def test_failed_refresh_and_low_space_keep_active_set(self):
        good, _ = self.run_cache()

        def failed(*_):
            raise RuntimeError("reload failed")

        with self.assertRaises(RuntimeError):
            self.run_cache(verify=failed, refresh=True)
        with patch.object(cache.os, "replace", side_effect=OSError(errno.ENOSPC, "full")):
            with self.assertRaises(OSError):
                self.run_cache(refresh=True)
        self.assertEqual(self.run_cache(), (good, True))
        next_folder, hit = self.run_cache(refresh=True)
        self.assertFalse(hit)
        self.assertNotEqual(good, next_folder)
        self.verify(None, good)

    def test_incomplete_or_mutated_payload_never_published(self):
        def partial(work, folder):
            (folder / cache.FILES[0]).touch()

        def changed(work, folder):
            (folder / cache.FILES[-1]).write_bytes(b"x")

        with self.assertRaises(ValueError):
            self.run_cache(build=partial)
        with self.assertRaises(ValueError):
            self.run_cache(verify=changed)
        self.assertFalse(list(self.root.rglob("current.json")))

    def test_concurrent_requests_build_once_and_wait_can_cancel(self):
        entered = threading.Event()
        resume = threading.Event()

        def blocked(work, folder):
            entered.set()
            self.assertTrue(resume.wait(10))
            self.build(work, folder)

        with ThreadPoolExecutor(max_workers=3) as pool:
            first = pool.submit(self.run_cache, build=blocked)
            try:
                self.assertTrue(entered.wait(5))
                other = pool.submit(self.run_cache)
                attempts = iter([False, False, True])
                cancel = pool.submit(self.run_cache, cancel=lambda: next(attempts, True))
                with self.assertRaises(CancelledError):
                    cancel.result(timeout=5)
            finally:
                resume.set()
            folder, _ = first.result()
            self.assertEqual(other.result(), (folder, True))
        self.assertEqual(self.built, 1)


if __name__ == "__main__":
    unittest.main()
