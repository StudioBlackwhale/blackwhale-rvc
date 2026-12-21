"""Exercise graph publication with synthetic bytes, never real sessions or model files."""
import errno
import json
import os
from concurrent.futures import CancelledError
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from infer.modules.onnx import artifact_cache as cache


class CacheStorageTests(unittest.TestCase):
    def setUp(self):
        parent = tempfile.TemporaryDirectory()
        self.addCleanup(parent.cleanup)
        self.root = Path(parent.name)
        self.weights = b"offline weights"
        self.files = cache.FILES

    def require_links(self):
        a, b = self.root / "a", self.root / "b"
        a.touch()
        try:
            os.link(a, b)
        except OSError as error:
            self.skipTest(f"Volume does not support hard links: {error}")

    def prepare(self, revision, *, cancel=lambda: False, verify=None, refresh=False):
        graph, data = self.files
        key = {"graph": graph, "revision": revision}

        def build(work, folder):
            (folder / graph).write_bytes(str(revision).encode())
            (folder / data).write_bytes(self.weights)

        def check(work, folder):
            self.assertEqual((folder / graph).read_bytes(), str(revision).encode())
            self.assertEqual((folder / data).read_bytes(), self.weights)

        return cache.prepare(self.root, key, build, verify or check, cancel=cancel,
                             refresh=refresh, files=self.files)

    def test_distinct_graphs_share_verified_weights_only(self):
        self.require_links()
        for files in (cache.FILES, ("encoder.onnx", "encoder.onnx.data")):
            with self.subTest(files=files):
                self.files = files
                graph, data = files
                old, _ = self.prepare(1)
                marker = old.parent / "current.json"
                previous = marker.read_bytes()
                with (old / data).open("rb") as reader:
                    new, hit = self.prepare(2)
                    self.assertFalse(hit)
                    self.assertEqual(reader.read(), self.weights)
                    self.assertEqual(marker.read_bytes(), previous)
                    self.assertNotEqual(old.parent, new.parent)
                    self.assertFalse((old / graph).samefile(new / graph))
                    self.assertTrue((old / data).samefile(new / data))
                self.assertEqual(self.prepare(1), (old, True))
                self.assertEqual(self.prepare(2), (new, True))
                self.weights = b"updated weights"
                other, _ = self.prepare(3)
                self.assertFalse((old / data).samefile(other / data))
                self.weights = b"offline weights"

    def test_unavailable_link_keeps_independent_verified_file(self):
        old, _ = self.prepare(1)
        with patch.object(cache.os, "link", side_effect=OSError(errno.EPERM, "no links")):
            new, _ = self.prepare(2)
        data = self.files[1]
        self.assertFalse((old / data).samefile(new / data))
        self.assertEqual((new / data).read_bytes(), self.weights)
        self.assertEqual(self.prepare(1), (old, True))

    def test_corrupt_shared_sibling_cannot_poison_the_next_graph(self):
        from infer.modules.onnx import graph_cache_policy as policy

        self.require_links()

        def prepare(revision):
            key = {"schema": 2, "graph": "synth-v2-f0-file", "revision": revision}

            def build(work, folder):
                (folder / "synth.onnx").write_bytes(b"graph")
                (folder / "synth.onnx.data").write_bytes(b"weights")

            return cache.prepare(self.root, key, build, lambda *_: None)[0]

        first, second = prepare(1), prepare(2)
        self.assertTrue((first / "synth.onnx.data").samefile(second / "synth.onnx.data"))
        (second / "synth.onnx").write_bytes(b"error")
        fresh = prepare(3)
        self.assertFalse((fresh / "synth.onnx.data").samefile(first / "synth.onnx.data"))
        self.assertEqual(policy.prune(self.root, manual=True), 12)
        self.assertFalse(fresh.exists())
        self.assertTrue(first.exists() and second.exists())

    def test_corrupt_graph_cannot_make_a_rebuilt_copy_unevictable(self):
        from infer.modules.onnx import graph_cache_policy as policy

        self.require_links()
        key = {"schema": 2, "graph": "synth-v2-f0-file", "revision": 1}

        def build(work, folder):
            (folder / "synth.onnx").write_bytes(b"graph")
            (folder / "synth.onnx.data").write_bytes(b"weights")

        def prepare():
            return cache.prepare(self.root, key, build, lambda *_: None)

        damaged, _ = prepare()
        (damaged / "synth.onnx").write_bytes(b"error")
        repaired, reused = prepare()
        self.assertFalse(reused)
        self.assertEqual(prepare(), (repaired, True))
        self.assertEqual(policy.prune(self.root, manual=True), 12)
        self.assertTrue(damaged.is_dir())
        self.assertFalse(repaired.exists())

    def test_corrupt_weight_does_not_poison_new_export(self):
        old, _ = self.prepare(1)
        data = self.files[1]
        (old / data).write_bytes(b"x" * len(self.weights))
        new, _ = self.prepare(2)
        self.assertEqual((new / data).read_bytes(), self.weights)
        self.assertFalse((old / data).samefile(new / data))
        self.assertEqual((old / data).read_bytes(), b"x" * len(self.weights))

    def test_legacy_and_unrecognized_cache_entries_are_not_link_sources(self):
        old, _ = self.prepare(1)
        marker = old.parent / "current.json"
        record = json.loads(marker.read_text(encoding="utf-8"))
        legacy = {key: record[key] for key in ("generation", "identity", "sha256")}
        marker.write_text(json.dumps(legacy), encoding="utf-8")
        self.assertEqual(self.prepare(1), (old, True))
        with patch.object(cache.os, "link", side_effect=AssertionError("legacy cache")):
            self.prepare(2)
        marker.write_text(json.dumps(dict(record, generation="../not-a-graph")), encoding="utf-8")
        with patch.object(cache.os, "link", side_effect=AssertionError("unexpected graph files")):
            second, _ = self.prepare(2)
            (second / "user.txt").write_text("preserve", encoding="utf-8")
            self.prepare(3)
            self.assertEqual((second / "user.txt").read_text(encoding="utf-8"), "preserve")

    def test_refresh_failure_preserves_readers_and_discards_unpublished_generation(self):
        old, _ = self.prepare(1)
        record = old.parent / "current.json"
        before = record.read_bytes()
        replace = os.replace

        def full(src, dst):
            if Path(dst) == record:
                raise OSError(errno.ENOSPC, "simulated full volume")
            return replace(src, dst)

        with patch.object(cache.os, "replace", side_effect=full):
            with self.assertRaises(OSError):
                self.prepare(1, refresh=True)
        self.assertEqual(record.read_bytes(), before)
        self.assertEqual([p for p in old.parent.iterdir() if p.is_dir()], [old])
        self.assertEqual(self.prepare(1), (old, True))

    def test_cancel_during_sharing_does_not_publish_or_change_previous_generation(self):
        self.require_links()
        old, _ = self.prepare(1)
        link = os.link
        calls = []

        def linked(src, dst, **kwargs):
            link(src, dst, **kwargs)
            calls.append(dst)

        with patch.object(cache.os, "link", side_effect=linked):
            with self.assertRaises(CancelledError):
                self.prepare(2, cancel=lambda: bool(calls))
        self.assertEqual(self.prepare(1), (old, True))
        self.assertEqual((old / self.files[1]).stat().st_nlink, 1)
        self.assertEqual(len(list(self.root.rglob("current.json"))), 1)

    def test_verification_checks_private_bytes_before_any_link(self):
        old, _ = self.prepare(1)
        data = self.files[1]

        def fail(_, folder):
            self.assertFalse((old / data).samefile(folder / data))
            (folder / data).write_bytes(b"alteration")

        with self.assertRaises(ValueError):
            self.prepare(2, verify=fail)
        self.assertEqual((old / data).read_bytes(), self.weights)
        self.assertEqual(self.prepare(1), (old, True))

    def test_read_only_donor_is_never_linked_into_scratch(self):
        old, _ = self.prepare(1)
        with patch.object(cache.os, "access", return_value=False), \
                patch.object(cache.os, "link", side_effect=AssertionError("read-only donor")):
            new, _ = self.prepare(2)
        name = self.files[1]
        self.assertFalse((new / name).samefile(old / name))
        self.assertEqual((old / name).read_bytes(), self.weights)

    def test_error_after_replace_must_not_delete_published_graph(self):
        old, _ = self.prepare(1)
        pointer = old.parent / "current.json"
        replace = os.replace

        def complete_then_error(src, dst):
            replace(src, dst)
            if Path(dst) == pointer:
                raise OSError(errno.EIO, "failure reported after rename")

        with patch.object(cache.os, "replace", side_effect=complete_then_error):
            with self.assertRaises(OSError):
                self.prepare(1, refresh=True)
        new, hit = self.prepare(1)
        self.assertTrue(hit)
        self.assertNotEqual(old, new)
        self.assertEqual((old / self.files[1]).read_bytes(), self.weights)
