"""Cache policy tests use tiny synthetic files, never the application cache."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from infer.modules.onnx import graph_cache_policy as policy


class GraphCachePolicyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "graphs"

    def link(self, source, target):
        try:
            os.link(source, target)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"Hard links unavailable: {exc}")

    def graph(self, tag, *, used=0, revision=1, retired=False, encoder=False,
              realtime=False, donor=None):
        graph = "synth-v2-f0-realtime" if realtime else "synth-v2-f0-file"
        identity = {"schema": 2, "graph": "hubert-v1-v2" if encoder else graph, "tag": tag}
        key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        bucket = self.root / key
        bucket.mkdir(parents=True, exist_ok=True)
        (bucket / "prepare.lock").touch()
        generation = f"{revision:032x}"
        folder = bucket / generation
        folder.mkdir()
        name = "encoder.onnx" if encoder else "synth.onnx"
        data = name + ".data"
        (folder / name).write_bytes(b"graph")
        if donor:
            self.link(donor / data, folder / data)
        else:
            (folder / data).write_bytes(b"weights")
        hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.iterdir()}
        marker = bucket / (generation + ".json" if retired else "current.json")
        record = {"identity": identity, "generation": generation, "sha256": hashes, "weight_layout": 1}
        marker.write_text(json.dumps(record), encoding="utf-8")
        os.utime(marker, (1600000000 + used,) * 2)
        return folder

    def test_cancel_scan_and_cancel_before_removal_preserve_generation(self):
        from concurrent.futures import CancelledError
        folder = self.graph("voice")
        with self.assertRaises(CancelledError):
            policy.cache_size(self.root, cancel=lambda: True)
        stop = False
        original = policy._verified

        def stop_after_hash(*args):
            nonlocal stop
            ok = original(*args)
            stop = True
            return ok

        with patch.object(policy, "_verified", side_effect=stop_after_hash):
            with self.assertRaises(CancelledError):
                policy.prune(self.root, manual=True, cancel=lambda: stop)
        self.assertTrue((folder / "synth.onnx.data").exists())
        self.assertEqual(policy.cache_size(self.root), 12)

    def test_measurement_and_under_budget_prune_do_not_read_payload(self):
        self.assertEqual(policy.DEFAULT_LIMIT, 5 * 1024 ** 3)
        self.assertEqual(policy.cache_size(self.root), 0)
        self.assertEqual(policy.prune(self.root), 0)
        self.assertFalse(self.root.exists())
        self.graph("shared", encoder=True)
        self.graph("voice")
        with patch.object(hashlib, "file_digest", side_effect=AssertionError):
            self.assertEqual(policy.cache_size(self.root), 24)
            self.assertEqual(policy.prune(self.root, limit=24), 0)

    def test_retired_then_least_recently_used_stop_at_budget(self):
        older = self.graph("old", used=3)
        recent = self.graph("new", used=8)
        retired = self.graph("new", used=10, revision=2, retired=True)
        unmarked = self.graph("new", used=1, revision=3, retired=True)
        unmarked.with_suffix(".json").unlink()
        self.assertEqual(policy.prune(self.root, limit=24), 12)
        self.assertFalse(retired.exists())
        self.assertFalse(retired.with_suffix(".json").exists())
        self.assertTrue(older.exists())
        self.assertEqual(policy.prune(self.root, limit=12), 12)
        self.assertFalse(older.parent.exists())
        self.assertTrue(recent.exists())
        self.assertTrue(unmarked.exists())

    def test_over_budget_only_reads_the_eviction_candidate(self):
        oldest = self.graph("old", used=1)
        self.graph("keep", used=5)
        self.graph("hubert", encoder=True, used=0)
        with patch.object(hashlib, "file_digest", wraps=hashlib.file_digest) as digest:
            self.assertEqual(policy.prune(self.root, limit=24), 12)
            self.assertEqual(digest.call_count, 2)
            self.assertTrue(all(Path(c.args[0].name).parent == oldest for c in digest.call_args_list))

    def test_protected_generations_and_most_recent_valid_encoder_survive(self):
        active = self.graph("active")
        old = self.graph("old", used=1, encoder=True)
        keep = self.graph("keep", used=2, encoder=True)
        invalid = self.graph("damaged", used=3, encoder=True)
        (invalid / "encoder.onnx").write_bytes(b"wrong")
        self.assertEqual(policy.prune(self.root, limit=0, protect=(active,)), 12)
        self.assertFalse(old.exists())
        self.assertEqual(policy.prune(self.root, manual=True, protect=[active]), 0)
        self.assertTrue(active.exists())
        self.assertTrue(keep.exists())
        self.assertTrue(invalid.exists())
        self.assertEqual(policy.prune(self.root, manual=True), 12)
        self.assertFalse(active.exists())
        self.assertTrue(keep.exists())

    def test_shared_sidecar_counted_once_and_only_freed_on_last_link(self):
        older = self.graph("model", used=1)
        recent = self.graph("model", used=2, realtime=True, donor=older)
        self.assertEqual(policy.cache_size(self.root), 17)
        self.assertEqual(policy.prune(self.root, limit=12), 5)
        self.assertFalse(older.exists())
        self.assertEqual((recent / "synth.onnx.data").read_bytes(), b"weights")
        self.assertEqual(policy.cache_size(self.root), 12)
        self.assertEqual(policy.prune(self.root, manual=True), 12)
        self.assertEqual(policy.cache_size(self.root), 0)

    def test_shared_sidecar_verified_only_once(self):
        first = self.graph("a")
        self.graph("b", donor=first)
        with patch.object(hashlib, "file_digest", wraps=hashlib.file_digest) as digest:
            self.assertEqual(policy.prune(self.root, manual=True), 17)
            self.assertEqual(digest.call_count, 3)

    def test_damaged_co_owner_disqualifies_whole_group(self):
        first = self.graph("first")
        other = self.graph("other", donor=first)
        (other / "synth.onnx").write_bytes(b"wrong")
        self.assertEqual(policy.prune(self.root, manual=True), 0)
        self.assertTrue(first.exists())
        self.assertTrue(other.exists())

    def test_read_only_graph_does_not_lose_sidecar(self):
        folder = self.graph("read-only")
        graph = folder / "synth.onnx"
        graph.chmod(0o444)
        try:
            self.assertEqual(policy.prune(self.root, manual=True), 0)
            self.assertTrue((folder / "synth.onnx.data").exists())
        finally:
            graph.chmod(0o644)

    def test_external_links_are_never_deleted(self):
        for name in ("synth.onnx", "synth.onnx.data", "current.json", "prepare.lock"):
            folder = self.graph(name)
            source = (folder if "onnx" in name else folder.parent) / name
            self.link(source, self.base / name)
        self.assertEqual(policy.cache_size(self.root), 0)
        self.assertEqual(policy.prune(self.root, manual=True), 0)
        self.assertEqual(len(list(self.root.rglob("synth.onnx"))), 4)

    def test_unknown_or_untrusted_files_remain_intact(self):
        folders = [self.graph(n) for n in range(8)]
        (folders[0] / "private.pth").write_bytes(b"user")
        (folders[1].parent / "prepare.lock").write_bytes(b"busy")
        (folders[2].parent / "current.json").write_bytes(b"{")
        (folders[3] / "synth.onnx.data").write_bytes(b"altered")
        for folder, field, value in (
            (folders[4], "generation", "../outside"), (folders[5], "identity", {}),
            (folders[6], "weight_layout", 99), (folders[7], "foreign", True),
        ):
            pointer = folder.parent / "current.json"
            record = json.loads(pointer.read_text())
            record[field] = value
            pointer.write_text(json.dumps(record), encoding="utf-8")
        before = set(self.root.rglob("*"))
        self.assertEqual(policy.prune(self.root, manual=True), 0)
        self.assertEqual(set(self.root.rglob("*")), before)

    def test_duplicate_marker_does_not_turn_current_into_a_retired_graph(self):
        folder = self.graph("live")
        pointer = folder.parent / "current.json"
        folder.with_suffix(".json").write_bytes(pointer.read_bytes())
        self.assertEqual(policy.cache_size(self.root), 12)
        self.assertEqual(policy.prune(self.root, manual=True, protect=(folder,)), 0)
        self.assertTrue(folder.exists())

    def test_renamed_bucket_has_no_authority(self):
        folder = self.graph("forged")
        folder.parent.rename(self.root / ("0" * 64))
        self.assertEqual(policy.prune(self.root, manual=True), 0)

    def test_junction_or_symlink_ancestors_are_not_followed(self):
        folder = self.graph("outside")
        alias = self.base / "alias"
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(self.root), str(alias))
            self.addCleanup(alias.rmdir)
        else:
            alias.symlink_to(self.root, target_is_directory=True)
        self.assertEqual(policy.cache_size(alias), 0)
        self.assertEqual(policy.prune(alias, manual=True), 0)
        self.assertTrue(folder.exists())

    def test_artifact_cache_publication_and_retirement(self):
        from infer.modules.onnx.artifact_cache import prepare

        identity = {"schema": 2, "graph": "synth-v2-f0-file", "model": "example"}

        def build(_work, payload):
            (payload / "synth.onnx").write_bytes(b"graph")
            (payload / "synth.onnx.data").write_bytes(b"weights")

        def verify(_work, payload):
            self.assertEqual((payload / "synth.onnx").read_bytes(), b"graph")

        first, _ = prepare(self.root, identity, build, verify)
        second, _ = prepare(self.root, identity, build, verify, refresh=True)
        self.assertTrue(first.with_suffix(".json").exists())
        before = policy.cache_size(self.root)
        self.assertIn(before, (17, 24))  # Prepared weights may or may not be linked.
        self.assertEqual(policy.prune(self.root, limit=12, protect=[second]), before - 12)
        self.assertFalse(first.exists())
        self.assertEqual(prepare(self.root, identity, build, verify), (second, True))
        self.assertEqual(policy.prune(self.root, manual=True), 12)

    @unittest.skipUnless(os.name == "nt", "Windows file sharing")
    def test_open_graph_or_pointer_keeps_its_sidecar_until_retry(self):
        folder = self.graph("busy")
        pointer = folder.parent / "current.json"
        for path in (folder / "synth.onnx", pointer):
            with self.subTest(path=path.name), path.open("rb"):
                self.assertEqual(policy.prune(self.root, manual=True), 0)
                self.assertTrue((folder / "synth.onnx.data").exists())
            self.assertEqual(policy.cache_size(self.root), 12)
        self.assertEqual(policy.prune(self.root, manual=True), 12)

    def test_busy_files_do_not_count_as_reclaimed(self):
        folder = self.graph("busy")
        with patch.object(Path, "unlink", side_effect=PermissionError):
            self.assertEqual(policy.prune(self.root, manual=True), 0)
        self.assertTrue(folder.exists())
        self.assertEqual(policy.cache_size(self.root), 12)

    def test_changed_metadata_during_hash_check_aborts_deletion(self):
        folder = self.graph("changed")
        pointer = folder.parent / "current.json"
        original = hashlib.file_digest

        def touch(stream, algorithm):
            os.utime(pointer, (1700000000, 1700000000))
            return original(stream, algorithm)

        with patch.object(hashlib, "file_digest", side_effect=touch):
            self.assertEqual(policy.prune(self.root, manual=True), 0)
        self.assertTrue(folder.exists())


if __name__ == "__main__":
    unittest.main()
