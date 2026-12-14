"""Review regressions: no silent setting changes, device substitution or missing payloads."""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from test_compute_ui import WindowCase
from configs import compute_backend as cb
import compute_dialog
import main_window
from PySide6.QtWidgets import QDialog, QApplication

ROOT = Path(__file__).resolve().parents[1]


class PreservedSettings(WindowCase):
    environment = {cb.ENV_BACKEND: cb.DIRECTML}

    def test_running_model_selection_is_restored_when_new_preset_requires_crepe(self):
        controller = self.window.backend_controller
        controller.engine.settings = SimpleNamespace(model_path='a.pth')
        self.window._on_backend_started()
        controller.is_running = True
        controller.update.side_effect = lambda state: self.window._on_backend_error(cb.UNSUPPORTED_CREPE)
        self.window.presets[1]['settings'] = {'version': 2, 'values': {'algorithm': 'crepe'}}
        self.window.select_preset('b')
        self.assertEqual(self.window.selected_preset_id, 'a')
        self.assertEqual(self.window.presets[1]['settings']['values']['algorithm'], 'crepe')

    def test_unrelated_save_preserves_file_crepe_on_disk(self):
        preset = self.window._selected_preset()
        preset['file_settings'] = {'version': 1, 'values': {'algorithm': 'crepe', 'parameters': {}}}
        self.window._ensure_file_mode_widgets()
        self.window._file_mode = True
        self.window._sync_file_settings_from_model()
        self.assertEqual(self.window.file_algorithm_combo.currentIndex(), -1)
        self.window.on_save_preset_clicked()
        disk = json.loads(main_window.PRESETS_PATH.read_text(encoding='utf-8'))
        saved = next(item for item in disk if item['id'] == preset['id'])
        self.assertEqual(saved['file_settings']['values']['algorithm'], 'crepe')
        self.assertEqual(self.window._file_problem(), cb.UNSUPPORTED_CREPE)

    def test_cpu_recovery_declined_preserves_preference_and_stays_blocked(self):
        data = Path(self.tempdir.name)
        original = cb.Preference(cb.DIRECTML, None, True)
        cb.save_preference(data, original)
        cb.block_compute('simulated DirectML device failure')
        self.addCleanup(cb.take_failure)
        with patch.object(main_window, 'APP_DATA_DIR', data), \
                patch.object(QApplication, 'activeModalWidget', return_value=None), \
                patch.object(compute_dialog.AppMessageDialog, 'exec', return_value=QDialog.Rejected), \
                patch.object(self.window, 'restart_for_compute') as restart:
            compute_dialog.offer_cpu_recovery(self.window, 'simulated failure')
        restart.assert_not_called()
        self.assertEqual(cb.load_preference(data), original)
        with self.assertRaises(cb.ComputeUnavailableError):
            cb.ensure_available()

    def test_cpu_recovery_requires_acceptance_and_preserves_precision_preference(self):
        data = Path(self.tempdir.name)
        cb.save_preference(data, cb.Preference(cb.DIRECTML, None, True))
        with patch.object(main_window, 'APP_DATA_DIR', data), \
                patch.object(QApplication, 'activeModalWidget', return_value=None), \
                patch.object(compute_dialog.AppMessageDialog, 'exec', return_value=QDialog.Accepted), \
                patch.object(self.window, 'restart_for_compute') as restart:
            compute_dialog.offer_cpu_recovery(self.window, 'simulated failure')
        restart.assert_called_once()
        self.assertEqual(cb.load_preference(data), cb.Preference(cb.CPU, None, True))


class DeviceRegressions(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(cb.take_failure)
        os.environ.pop(cb.ENV_BLOCKED, None)

    def test_error_classification_does_not_offer_cpu_for_audio_or_bad_model(self):
        os.environ[cb.ENV_BACKEND] = cb.DIRECTML
        for error in (ValueError('bad checkpoint'), RuntimeError('PortAudioError -9997')):
            cb.record_device_failure(error)
            self.assertIsNone(cb.take_failure())
        cb.record_device_failure(RuntimeError('DXGI_ERROR_DEVICE_REMOVED'))
        self.assertIsNotNone(cb.take_failure())
        self.assertEqual(cb.actual_backend(), 'unavailable')

    def test_onnx_maps_duplicate_cards_and_software_indices(self):
        a = cb.Adapter('GPU', cb.VENDOR_AMD, 8 << 30, False)
        soft = cb.Adapter('Software', 0, 0, True)
        self.assertEqual(cb.directml_onnx_index(['GPU', 'GPU'], 1, [soft, a, a]), 2)
        self.assertEqual(cb.directml_onnx_index(['GPU\0'], 0, [a]), 0)
        self.assertEqual(cb.match_device(['GPU\0'], {'name': 'GPU', 'ordinal': 0}), 0)
        with self.assertRaises(ValueError):
            cb.directml_onnx_index(['GPU', 'GPU'], 1, [a])

    def test_rmvpe_session_uses_selected_gpu_and_disables_silent_fallback(self):
        import infer.lib.rmvpe as rmvpe
        import onnxruntime as ort
        os.environ[cb.ENV_DML_ORT_DEVICE] = '2'
        with patch.object(rmvpe, 'MelSpectrogram', return_value=MagicMock()), \
                patch.object(rmvpe.os.path, 'isfile', return_value=True), \
                patch.object(ort, 'get_available_providers', return_value=['DmlExecutionProvider']), \
                patch.object(ort, 'InferenceSession') as session:
            session.return_value.get_providers.return_value = ['DmlExecutionProvider', 'CPUExecutionProvider']
            rmvpe.RMVPE('unused.pt', is_half=False, device='privateuseone:1')
        self.assertEqual(session.call_args.kwargs['providers'], [('DmlExecutionProvider', {'device_id': 2})])
        session.return_value.disable_fallback.assert_called_once()

    def test_restart_clears_automatic_graph_decision_but_preserves_user_override(self):
        from tools import cuda_graph
        inherited = {'RVC_CUDA_GRAPH': '0', 'RVC_CUDA_GRAPH_AUTO': '0', cb.ENV_RUNTIME: 'dml'}
        env = cb.launch_environment(cb.DEFAULT_RUNTIME, inherited)
        self.assertNotIn('RVC_CUDA_GRAPH', env)
        with patch.dict(os.environ, env, clear=True), patch.object(cuda_graph, '_probe_result', None), \
                patch.object(cuda_graph, 'detect_cuda_graph_support', return_value=True) as detect:
            self.assertTrue(cuda_graph.configure_cuda_graph('cuda:0'))
            detect.assert_called_once()
        self.assertEqual(cb.launch_environment(cb.DEFAULT_RUNTIME, {'RVC_CUDA_GRAPH': '0'}),
                         {'RVC_CUDA_GRAPH': '0'})


class PayloadRegressions(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'win32', 'PowerShell build compatibility patch')
    def test_python39_wheel_patch_is_narrow_and_idempotent(self):
        with tempfile.TemporaryDirectory() as folder:
            site = Path(folder) / 'Lib/site-packages'
            package = site / 'torch_directml'
            package.mkdir(parents=True)
            metadata = site / 'torch_directml-0.2.5.dev240914.dist-info/METADATA'
            metadata.parent.mkdir()
            metadata.write_text('Version: 0.2.5.dev240914\n', encoding='utf-8')
            source = ('class Example:\n    @staticmethod\n    def default_device(): return 0\n'
                      '    @staticmethod\n    def has_float64_support(device_id = default_device()): return device_id\n'
                      '    @staticmethod\n    def gpu_memory(device_id = default_device(), mb_per_tile = 1): return device_id\n')
            path = package / '__init__.py'
            path.write_text(source, encoding='utf-8')
            for _ in range(2):
                subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
                                str(ROOT / 'packaging/patch_dml_python39.ps1'), '-Runtime', folder],
                               check=True, capture_output=True)
            fixed = path.read_text(encoding='utf-8')
            self.assertEqual(fixed, source.replace('device_id = default_device()',
                                                  'device_id = default_device.__func__()'))
            namespace = {}
            exec(compile(fixed, str(path), 'exec'), namespace)
            self.assertEqual(namespace['Example'].gpu_memory(), 0)

    def test_manifest_reads_both_payload_runtimes_not_the_host(self):
        spec = importlib.util.spec_from_file_location('test_payload_manifest', ROOT / 'packaging/payload_manifest.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for runtime, version in (('runtime', '2.8.0'), ('runtime-dml', '2.4.1')):
                info = root / runtime / 'Lib/site-packages' / ('torch-' + version + '.dist-info')
                info.mkdir(parents=True)
                (info / 'METADATA').write_text('Name: torch\nVersion: ' + version + '\n', encoding='utf-8')
            self.assertEqual([(p['runtime'], p['version']) for p in module.runtime_packages(root)],
                             [('runtime', '2.8.0'), ('runtime-dml', '2.4.1')])
            with self.assertRaises(RuntimeError):
                module.runtime_packages(root / 'missing')


if __name__ == '__main__':
    unittest.main()
