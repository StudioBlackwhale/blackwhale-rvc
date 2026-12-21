"""Reader lifetime, profile boundaries and graph retirement on disposable fixtures."""
from concurrent.futures import CancelledError
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest

from infer.modules.onnx import artifact_cache as store, graph_cache_guard as guard
from infer.modules.onnx import graph_cache_policy as policy
from rvc_ui_layout_prototype import app_environment, onnx_cache_control as controls


class GraphGuardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / 'winml'
        self.profile = SimpleNamespace(development=True, cache_root=self.base)
        self.enterContext(patch.object(app_environment, 'PROFILE', self.profile))

    def make(self, version=1, *, refresh=False):
        def build(work, target):
            with self.assertRaises(controls.CacheBusy):
                controls.clear_cache()
            for name in store.FILES:
                (target / name).write_bytes(name.encode())

        key = {'schema': 2, 'graph': 'synth-v2-f0-file', 'version': version}
        return store.prepare(self.root, key, build, lambda *_: None, refresh=refresh)[0]

    def test_start_empty_does_not_create_directory(self):
        self.assertEqual(controls.cache_size(), 0)
        self.assertEqual(controls.clear_cache(), 0)
        self.assertFalse(self.root.exists())
        self.profile.cache_root = None
        with self.assertRaises(OSError):
            controls.clear_cache()

    def test_touch_on_reuse_and_archive_old_metadata(self):
        first = self.make()
        marker = first.parent / 'current.json'
        original = json.loads(marker.read_text(encoding='utf-8'))
        os.utime(marker, (1, 1))
        self.assertEqual(first, self.make())
        self.assertGreater(marker.stat().st_mtime, 1)
        second = self.make(refresh=True)
        self.assertNotEqual(first, second)
        self.assertEqual(json.loads(first.with_suffix('.json').read_text(encoding='utf-8')), original)
        used = controls.cache_size()
        self.assertGreater(used, 0)
        self.assertEqual(controls.clear_cache(), used)
        self.assertFalse(first.exists() or second.exists())
        self.assertEqual(controls.cache_size(), 0)

    def test_lock_extends_past_export_and_session_close(self):
        from infer.modules.onnx.winml_backend import WindowsML
        from tools import prepare_onnx_cache

        directory = self.make()
        model = self.base / 'source.pth'
        model.write_bytes(b'local test model')
        session = Mock()
        session.get_inputs.return_value = [SimpleNamespace(name=name) for name in
                                           ('phone', 'lengths', 'pitch', 'sid', 'noise', 'harmonic')]

        def check_locked(*_):
            with self.assertRaises(guard.CacheBusy):
                controls.clear_cache()
            return session

        session.close.side_effect = check_locked
        with patch('infer.modules.onnx.winml_voice.load_source', return_value=(None, 40000, 192)), \
                patch.object(prepare_onnx_cache, 'prepare_synth',
                             return_value=(directory / store.FILES[0], True)), \
                patch('infer.modules.onnx.winml_backend.open_session', side_effect=check_locked):
            voice = WindowsML(self.root, None).prepare_file(model)
        check_locked()
        voice.close()
        self.assertGreater(controls.clear_cache(), 0)
        self.assertTrue(model.exists())

    def test_cross_process_reader_and_exclusive_cleanup(self):
        self.make()
        script = """
import sys
sys.path.insert(0, sys.argv[1])
from infer.modules.onnx import graph_cache_guard as guard
try:
    with guard.access(sys.argv[2], exclusive=True):
        pass
except guard.CacheBusy:
    sys.exit(21)
"""
        def check(code):
            result = subprocess.run([sys.executable, '-I', '-B', '-c', script,
                                     str(Path(__file__).resolve().parents[1]), str(self.root)], timeout=25)
            self.assertEqual(result.returncode, code)

        with guard.access(self.root), guard.access(self.root):
            check(21)
        check(0)

    def test_cancelled_reader_and_failed_preparation_release_the_lock(self):
        with guard.access(self.root, exclusive=True):
            with self.assertRaises(CancelledError):
                with guard.access(self.root, cancel=iter([False, True]).__next__):
                    self.fail('exclusive lock was ignored')
        with self.assertRaises(ValueError):
            with guard.session_access(self.root):
                raise ValueError('simulated failure')
        with guard.access(self.root, exclusive=True):
            pass

    def test_automatic_cleanup_runs_after_last_reader(self):
        oldest = self.make(1)
        fresh = self.make(2)
        os.utime(oldest.parent / 'current.json', (2, 2))
        used = controls.cache_size()
        with guard.session_access(self.root) as attach:
            holder = attach(SimpleNamespace())
        threads = []
        def start(thread):
            threads.append(thread)
            start_thread(thread)
        start_thread = threading.Thread.start
        original = policy.prune
        with patch.object(guard, '_managed', {self.root}), \
                patch.object(policy, 'prune', side_effect=lambda path, manual, cancel:
                             original(path, limit=used - 1, manual=manual, cancel=cancel)), \
                patch.object(threading.Thread, 'start', start):
            guard.request_cleanup(self.root)
            threads[-1].join(10)
            self.assertTrue(oldest.exists())
            guard.release(holder)
            threads[-1].join(10)
        self.assertFalse(oldest.exists())
        self.assertTrue(fresh.is_dir())
        self.assertLess(controls.cache_size(), used)

    def test_foreign_lock_is_not_truncated_or_reused(self):
        self.make()
        lock = self.root / '.cache-use.lock'
        lock.write_bytes(b'foreign')
        with self.assertRaises(OSError):
            controls.clear_cache()
        self.assertEqual(lock.read_bytes(), b'foreign')
        self.assertGreater(controls.cache_size(), 0)
