"""The public Chatterbox payload must work without developer-specific paths."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from rvc_ui_layout_prototype import app_environment as app
import tts_bridge as bridge


class ChatterboxBundleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / '한글 app'
        self.model = self.root / 'assets/chatterbox'
        self.exe = self.root / 'runtime/python.exe'
        self.module = self.root / 'runtime/Lib/site-packages/chatterbox/mtl_tts.py'
        site = self.root / 'runtime/Lib/site-packages'
        self.libraries = [site / name for name in bridge.CHATTERBOX_DEPENDENCIES]
        for item in (self.exe, *self.libraries):
            item.parent.mkdir(parents=True, exist_ok=True)
            item.write_bytes(b'a')
        japanese = {name: int(size > 0) for name, size in bridge.CHATTERBOX_JAPANESE_FILES.items()}
        for name, size in japanese.items():
            path = site / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'a' * size)
            self.libraries.append(path)
        self.model.mkdir(parents=True)
        self.weights = {name: 1 for name in bridge.CHATTERBOX_WEIGHTS}
        for name in self.weights:
            (self.model / name).parent.mkdir(exist_ok=True)
            (self.model / name).write_bytes(b'a')
        for guard in (patch.object(bridge, 'ROOT', self.root),
                      patch.object(bridge, 'CHATTERBOX_JAPANESE_FILES', japanese),
                      patch.object(bridge, 'CHATTERBOX_WEIGHTS', self.weights),
                      patch.object(app, 'PROFILE', app.InstallationProfile()),
                      patch.dict('os.environ', {'LOCALAPPDATA': str(self.base / 'local')})):
            guard.start()
            self.addCleanup(guard.stop)

    def test_no_marker_required_and_no_cache_in_program_files(self):
        self.assertTrue(bridge.bundled_chatterbox())
        root, python, model = bridge.runtime_paths('chatterbox')
        self.assertEqual((self.exe, self.model), (python, model))
        self.assertTrue(root.is_relative_to(self.base / 'local'))
        self.assertFalse((self.root / 'rvc-build.json').exists())
        env = bridge.child_environment(root, self.base / 'job')
        self.assertEqual(env['HF_HUB_OFFLINE'], '1')
        self.assertTrue(Path(env['HF_HOME']).is_relative_to(root))

    def test_truncated_japanese_dictionary_needs_repair(self):
        dic = next(p for p in self.libraries if p.name == 'system.dic')
        dic.write_bytes(b'')
        with self.assertRaises(bridge.SynthesisError):
            bridge.runtime_paths('chatterbox')

    def test_release_never_falls_back_to_other_engines(self):
        for key in ('melo', 'qwen', 'qwen17'):
            with self.subTest(key=key), self.assertRaises(bridge.SynthesisError):
                bridge.runtime_paths(key)

    def test_incomplete_install_reports_repair(self):
        for item in [self.exe, *self.libraries, *(self.model / n for n in self.weights)]:
            with self.subTest(file=item):
                original = item.read_bytes()
                item.unlink()
                self.assertTrue(bridge.bundled_chatterbox())
                with self.assertRaises(bridge.SynthesisError) as raised:
                    bridge.runtime_paths('chatterbox')
                self.assertEqual(str(raised.exception), bridge.BUNDLE_INCOMPLETE)
                item.write_bytes(original)

    def test_missing_addon_and_development_have_separate_repairs(self):
        marker = self.root / bridge.ADDON_UNINSTALL
        marker.mkdir()
        self.model.rename(self.base / 'missing-model')
        self.module.parent.rename(self.base / 'missing-library')
        self.assertTrue(bridge.bundled_chatterbox())
        with self.assertRaises(bridge.SynthesisError) as caught:
            bridge.runtime_paths('chatterbox')
        self.assertEqual(str(caught.exception), bridge.ADDON_INCOMPLETE)
        with patch.object(app, 'PROFILE', app.InstallationProfile(development=True)):
            with self.assertRaises(bridge.SynthesisError) as caught:
                bridge.runtime_paths('chatterbox')
            self.assertEqual(str(caught.exception), bridge.DEV_INCOMPLETE)

    def test_child_import_failure_reports_bundle_not_user_text(self):
        import threading
        from tts_runner import run_worker
        request = dict(engine='chatterbox', text='private message', language='ko')
        with patch('tts_runner.synthesize', side_effect=ModuleNotFoundError('private path')):
            status = run_worker(request, 'hidden.wav')
        with patch('tts_bridge.synthesis_device', return_value={'backend': 'cpu'}), \
                patch('tts_bridge.subprocess.Popen') as popen:
            child = popen.return_value.__enter__.return_value
            child.poll.return_value = child.returncode = status
            for code, expected in ((status, bridge.BUNDLE_INCOMPLETE),
                                   (bridge.DEVICE_ERROR, bridge.DEVICE_UNAVAILABLE),
                                   (bridge.GPU_MEMORY_ERROR, bridge.GPU_OUT_OF_MEMORY),
                                   (1, bridge.FAILED)):
                child.returncode = child.poll.return_value = code
                with self.assertRaises(bridge.SynthesisError) as caught:
                    bridge.synthesize(request, self.base, threading.Event())
                self.assertEqual(str(caught.exception), expected)

    def test_cuda_failures_use_only_opaque_codes(self):
        import torch
        from tts_runner import run_worker
        for error, code in (
            (torch.OutOfMemoryError('private path'), bridge.GPU_MEMORY_ERROR),
            (RuntimeError('CUDA out of memory. private text'), bridge.GPU_MEMORY_ERROR),
            (RuntimeError('CUDA error: out of memory'), bridge.GPU_MEMORY_ERROR),
            (RuntimeError('CUDA error: no kernel image is available'), bridge.DEVICE_ERROR),
            (RuntimeError('cuBLAS error: CUBLAS_STATUS_NOT_INITIALIZED'), bridge.DEVICE_ERROR),
        ):
            with self.subTest(error=error), patch('tts_runner.synthesize', side_effect=error):
                self.assertEqual(run_worker({}, 'hidden.wav'), code)
        with patch('tts_runner.synthesize', side_effect=RuntimeError('invalid input')):
            with self.assertRaises(RuntimeError):
                run_worker({}, 'hidden.wav')

    def test_missing_model_file_and_missing_output_are_distinct(self):
        from tts_runner import run_worker
        for path in (self.model/'absent', self.base/'outside'):
            with patch('tts_runner.synthesize', side_effect=FileNotFoundError(2, 'missing', str(path))):
                request = {'model': str(self.model)}
                if path.parent == self.model:
                    self.assertEqual(run_worker(request, 'hidden.wav'), bridge.BUNDLE_ERROR)
                else:
                    with self.assertRaises(FileNotFoundError):
                        run_worker(request, 'hidden.wav')

    def test_truncated_weight_is_rejected(self):
        (self.model / 's3gen.pt').write_bytes(b'')
        with self.assertRaises(bridge.SynthesisError):
            bridge.runtime_paths('chatterbox')

    def test_development_reuses_snapshot_but_not_old_interpreter(self):
        configured = self.base / 'configured'
        self.model.rename(configured)
        cache = self.base / 'devcache'
        marker = dict(channel='development', tts_runtime=dict(models=dict(chatterbox=str(configured))))
        (self.root / 'rvc-build.json').write_text(json.dumps(marker), encoding='utf-8')
        with patch.object(app, 'PROFILE', app.InstallationProfile(True, self.base / 'user', cache)):
            root, python, model = bridge.runtime_paths('chatterbox')
            self.assertEqual((self.exe, configured), (python, model))
            self.assertTrue(root.is_relative_to(cache))

    def test_existing_development_without_bundle_keeps_external_worker(self):
        external = self.base / 'old'
        python = external / 'chatterbox/Scripts/python.exe'
        python.parent.mkdir(parents=True)
        python.touch()
        configured = self.base / 'configured'
        self.model.rename(configured)
        self.module.parent.rename(self.base / 'unbundled')
        marker = dict(channel='development', tts_runtime=dict(root=str(external), models=dict(chatterbox=str(configured))))
        (self.root / 'rvc-build.json').write_text(json.dumps(marker), encoding='utf-8')
        self.assertFalse(bridge.bundled_chatterbox())
        self.assertEqual(bridge.runtime_paths('chatterbox'), (external, python, configured))
