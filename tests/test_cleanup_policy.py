"""Uninstall and launch regressions with disposable inputs only."""
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools import clean_uninstall as cleanup

ROOT = Path(__file__).resolve().parents[1]


class CleanPolicyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / 'app'
        self.data = self.base / 'profile' / 'NewRVCv2 Realtime Client'
        self.put(self.root / 'tools/clean_uninstall.py')
        self.put(self.root / 'user-data-location.txt', str(self.data))
        self.put(self.data / 'ui_state.json')

    @staticmethod
    def put(path, text='fixture'):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def test_removes_only_known_files(self):
        unknown = [self.put(self.data / p) for p in (
            'prompts.json', 'my-notes.txt', 'NewRVCv2-personal.lock', 'notes.log',
            'mine.tmp', 'notes.pyc', 'logs/session.log', 'logs/installer-1.log',
            'backups/contacts.json', 'backups/deleted/custom.json',
            'backups/cable-names-notes.json', 'recovery-20261216-222222-1a2b3c4d/prompts.json',
        )]
        unknown.extend(self.put(self.root / p) for p in (
            'configs/extra/my-model.json', 'configs/v1/notes.json', 'configs/inuse/x.json',
            'configs/v2/40k.json', 'configs/personal.json', 'user/__pycache__/notes.pyc',
        ))
        owned = [self.put(self.data / p) for p in (
            'compute.json', 'presets.json', 'ui_state.json', 'settings-restore-journal.json',
            'chatterbox_options.json',
            'logs/realtime_backend.log', 'logs/installer-20261217-101010.log',
            'logs/audio-failure-' + 'b' * 32 + '.json',
            'backups/cable-names-20261217-080822-fdfdbfff.json',
            'backups/20261216T081122191919Z-01234567.json',
            'backups/deleted/20261216T081122191919Z-01234567-89abcdef.json',
            'recovery-20261216-222222-1a2b3c4d/0-presets.json',
        )]
        owned.extend(self.put(self.root / p) for p in (
            '.env', 'configs/inuse/config.json', 'configs/config.json',
            'configs/v1/40k.json', 'configs/inuse/v2/48k.json',
        ))
        backup = self.put(self.base / 'app.upgrade-4.0/settings/sample/.env')
        cleanup.clean(self.root, self.data)
        self.assertEqual([], [str(p) for p in unknown + [backup] if not p.exists()])
        self.assertEqual([], [str(p) for p in owned if p.exists()])

    def graph(self, graph='synth-v2-f0-file', revision=1, *, refresh=False):
        from infer.modules.onnx import artifact_cache
        files = (('encoder.onnx', 'encoder.onnx.data') if graph == 'hubert-v1-v2'
                 else artifact_cache.FILES)

        def build(work, folder):
            (folder / files[0]).write_bytes(b'graph')
            (folder / files[1]).write_bytes(f'synthetic weights {revision}'.encode())

        identity = {'schema': 2, 'graph': graph, 'revision': revision}
        folder, _ = artifact_cache.prepare(self.data / 'cache' / 'winml', identity,
                                           build, lambda *_: None, files=files, refresh=refresh)
        return folder

    def test_explicit_cleanup_removes_verified_graphs_and_tts_numba_cache(self):
        self.graph()
        self.graph('synth-v2-f0-realtime')
        self.graph('hubert-v1-v2')
        self.put(self.data / 'cache/tts/cache/numba/pkg/module.func-12.py314.nbi')
        self.put(self.data / 'cache/tts/cache/numba/pkg/module.func-12.py314.1.nbc')
        (self.data / 'cache/tts/cache/huggingface/hub').mkdir(parents=True)
        cleanup.clean(self.root, self.data)
        self.assertFalse(self.data.exists())

    def test_keep_models_unknown_files_and_unverified_graphs(self):
        valid = self.graph()
        altered = self.graph(revision=2)
        self.put(altered / 'synth.onnx')
        unknown = self.graph('not-a-blackwhale-graph', revision=3)
        misplaced = self.graph('hubert-v1-v2')
        misplaced = misplaced.parent.rename(misplaced.parent.with_name('a' * 64)) / misplaced.name
        stale = valid.parent / ('3' * 32)
        extras = [self.put(valid / 'notes.txt'), self.put(stale / 'synth.onnx'),
                  self.put(self.data / 'cache/tts/cache/numba/pkg/source.pth'),
                  self.put(self.data / 'cache/tts/cache/numba/pkg/private.nbi'),
                  self.put(self.data / 'cache/tts/cache/huggingface/hub/user.json'),
                  self.put(self.data / 'cache/tts/cache/torch/user.pt'),
                  self.put(self.data / 'cache/tts/voice.wav')]
        keep = extras + [next(p for p in folder.iterdir() if p.name.endswith('.onnx'))
                         for folder in (unknown, altered, misplaced)]
        cleanup.clean(self.root, self.data)
        self.assertTrue(all(p.is_file() for p in keep))
        self.assertFalse((valid / 'synth.onnx').exists())

    def test_reject_redirected_or_malformed_cache_metadata(self):
        import json
        folder = self.graph()
        marker = folder.parent / 'current.json'
        record = json.loads(marker.read_text(encoding='utf-8'))
        for change in ({'generation': '../other'}, {'identity': {}},
                       {'sha256': {'../../user.pth': '0' * 64}}):
            self.put(marker, json.dumps({**record, **change}))
            cleanup.clean(self.root, self.data)
            self.assertTrue((folder / 'synth.onnx').exists())
            self.assertTrue(marker.exists())

    def test_keep_linked_graph_and_tts_cache(self):
        folder = self.graph()
        tts = self.put(self.data / 'cache/tts/cache/numba/pkg/module.func-12.py314.nbi')
        linked = cleanup.linked
        for path in [folder.parent, folder, folder / 'synth.onnx.data']:
            with patch.object(cleanup, 'linked',
                              side_effect=lambda p: p in (path, self.data / 'cache/tts') or linked(p)):
                cleanup.clean(self.root, self.data)
                self.assertTrue(tts.exists())
                self.assertTrue((folder / 'synth.onnx').exists())

    def test_keep_graph_with_unaccounted_hard_link(self):
        folder = self.graph()
        external = self.base / 'backup'
        try:
            os.link(folder / 'synth.onnx.data', external)
        except OSError as error:
            self.skipTest(f'Hard links unavailable: {error}')
        cleanup.clean(self.root, self.data)
        self.assertTrue(external.samefile(folder / 'synth.onnx.data'))
        self.assertTrue((folder.parent / 'current.json').is_file())

    def historical_graph(self, current, *, share=False):
        # Construct a separate published generation from synthetic bytes.
        import json
        old = current.parent / ('a' * 32)
        old.mkdir()
        pointer = current.parent / 'current.json'
        record = json.loads(pointer.read_bytes())
        for name in record['sha256']:
            src, dst = current / name, old / name
            if share and name.endswith('.data'):
                try:
                    os.link(src, dst)
                except OSError as error:
                    self.skipTest(f'Hard links unavailable: {error}')
            else:
                dst.write_bytes(src.read_bytes())
        marker = current.parent / (old.name + '.json')
        self.put(marker, json.dumps({**record, 'generation': old.name}))
        return old, marker

    def test_remove_verified_history_and_shared_weights_across_buckets(self):
        self.historical_graph(self.graph(), share=True)
        other = self.graph('synth-v2-f0-realtime')
        self.historical_graph(other, share=True)
        self.historical_graph(self.graph('hubert-v1-v2'))
        (other.parent.parent / '.cache-use.lock').touch()
        cleanup.clean(self.root, self.data)
        self.assertFalse(self.data.exists())

    def test_same_generation_in_both_pointers_counts_each_path_once(self):
        current = self.graph()
        self.put(current.parent / (current.name + '.json'),
                 (current.parent / 'current.json').read_text(encoding='utf-8'))
        cleanup.clean(self.root, self.data)
        self.assertFalse(self.data.exists())

    def test_preserve_renamed_history_corrupt_weights_and_foreign_links(self):
        misplaced, marker = self.historical_graph(self.graph())
        renamed = marker.rename(marker.with_name('b' * 32 + '.json'))
        altered, record = self.historical_graph(self.graph(revision=2))
        self.put(altered / 'synth.onnx.data', 'private data')
        linked, history = self.historical_graph(self.graph(revision=3))
        external = self.base / 'copy'
        try:
            os.link(linked / 'synth.onnx.data', external)
        except OSError as error:
            self.skipTest(f'Hard links unavailable: {error}')
        cleanup.clean(self.root, self.data)
        for old, metadata in ((misplaced, renamed), (altered, record), (linked, history)):
            self.assertTrue(metadata.is_file())
            self.assertTrue((old / 'synth.onnx.data').is_file())
            self.assertFalse((old.parent / 'current.json').exists())
        self.assertTrue(external.samefile(linked / 'synth.onnx.data'))

    def test_unsafe_cache_lock_or_history_marker_never_followed(self):
        current = self.graph()
        old, marker = self.historical_graph(current)
        lock = self.put(current.parent.parent / '.cache-use.lock', 'unexpected')
        cleanup.clean(self.root, self.data)
        self.assertEqual(lock.read_bytes(), b'unexpected')
        self.assertTrue(current.exists())
        lock.write_bytes(b'')
        linked = cleanup.linked
        for protected in (lock, marker):
            with patch.object(cleanup, 'linked', side_effect=lambda p: p == protected or linked(p)):
                cleanup.clean(self.root, self.data)
                self.assertTrue(marker.exists())
                self.assertTrue(old.exists())
                self.assertEqual(current.exists(), protected == lock)

    def test_busy_cache_skips_deletion_until_released(self):
        current = self.graph()
        old, marker = self.historical_graph(current)
        root = current.parent.parent
        lock = root / '.cache-use.lock'
        with lock.open('a+b') as handle:
            handle.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            cleanup.clean(self.root, self.data)
            self.assertTrue(lock.is_file())
            self.assertTrue(current.is_dir())
            self.assertTrue(old.is_dir())
            self.assertTrue(marker.is_file())
        cleanup.clean(self.root, self.data)
        self.assertFalse(root.exists())

    def test_published_history_remains_until_all_readers_release(self):
        from infer.modules.onnx import graph_cache_guard as guard
        old = self.graph()
        root = old.parent.parent
        new = self.graph(refresh=True)
        archive = old.with_suffix('.json')
        self.assertTrue(archive.is_file())
        with guard.access(root):
            with guard.access(root):
                cleanup.remove_graph_cache(root)
                self.assertTrue(archive.exists())
            cleanup.remove_graph_cache(root)
            self.assertTrue(old.exists())
            self.assertTrue(new.exists())
        cleanup.remove_graph_cache(root)
        self.assertFalse(root.exists())

    def test_ambiguous_history_record_is_not_an_inventory(self):
        old, marker = self.historical_graph(self.graph())
        text = marker.read_text(encoding='utf-8')
        self.put(marker, '{"generation":"unknown",' + text[1:])
        cleanup.clean(self.root, self.data)
        self.assertTrue(old.exists())
        self.assertTrue(marker.exists())

    def test_invoking_profile_must_match_installation_and_user(self):
        marker = self.root / 'user-data-location.txt'
        other = self.base / 'another' / self.data.name
        with patch.dict(os.environ, LOCALAPPDATA=str(self.data.parent)):
            self.assertTrue(cleanup.current_user_matches(self.root, self.data))
            self.assertFalse(cleanup.current_user_matches(self.root, other))
            marker.write_text(str(other), encoding='utf-8')
            self.assertFalse(cleanup.current_user_matches(self.root, self.data))
            self.assertFalse(cleanup.current_user_matches(self.root, other))
            marker.unlink()
            self.assertFalse(cleanup.current_user_matches(self.root, self.data))
        self.assertTrue((self.data / 'ui_state.json').exists())

    def test_worker_requires_matching_pointer_before_removing_state(self):
        probe = self.root / 'tools/clean_uninstall.py'
        probe.write_bytes((ROOT / 'tools/clean_uninstall.py').read_bytes())
        cmd = [str(Path(sys.base_prefix) / ('python.exe' if os.name == 'nt' else 'bin/python')),
               '-I', '-B', str(probe), '--root', str(self.root), '--data', str(self.data)]
        if not Path(cmd[0]).is_file():
            self.skipTest('A standalone interpreter is required')
        env = dict(os.environ, LOCALAPPDATA=str(self.data.parent))
        if os.name == 'nt':
            env['TEMP'] = env['TMP'] = str(self.base)
        marker = self.root / 'user-data-location.txt'
        marker.write_text(str(self.base / 'other' / self.data.name), encoding='utf-8')
        unknown = self.put(self.data / 'memo.json', 'keep')
        state = self.data / 'ui_state.json'
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        rejected = subprocess.run(cmd, env=env, cwd=self.root, capture_output=True, timeout=30, creationflags=flags)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertTrue(state.exists())
        marker.write_text(str(self.data), encoding='utf-8')
        allowed = subprocess.run(cmd, env=env, cwd=self.root, capture_output=True, timeout=30, creationflags=flags)
        self.assertEqual(allowed.returncode, 0, allowed.stderr)
        self.assertFalse(state.exists())
        self.assertEqual(unknown.read_bytes(), b'keep')

    def test_do_not_follow_config_links(self):
        note = self.put(self.root / 'configs/inuse/v1/32k.json')
        linked = cleanup.linked
        with patch.object(cleanup, 'linked', side_effect=lambda p: p.name == 'inuse' or linked(p)):
            cleanup.clean(self.root, self.data)
        self.assertTrue(note.exists())

    def test_disable_bytecode_in_both_embedded_launchers(self):
        for name in ('packaging/Launcher.cs', 'tools/DevLauncher.cs'):
            source = (ROOT / name).read_text(encoding='utf-8-sig')
            self.assertIn('executable, "-E", "-s", "-B"', source)


if __name__ == '__main__':
    unittest.main()
