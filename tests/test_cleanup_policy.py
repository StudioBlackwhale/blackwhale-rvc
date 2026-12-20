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

    def graph(self, graph='synth-v2-f0-file', revision=1):
        from infer.modules.onnx import artifact_cache
        files = (('encoder.onnx', 'encoder.onnx.data') if graph == 'hubert-v1-v2'
                 else artifact_cache.FILES)

        def build(work, folder):
            (folder / files[0]).write_bytes(b'graph')
            (folder / files[1]).write_bytes(f'synthetic weights {revision}'.encode())

        identity = {'schema': 2, 'graph': graph, 'revision': revision}
        folder, _ = artifact_cache.prepare(self.data / 'cache' / 'winml', identity,
                                           build, lambda *_: None, files=files)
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
