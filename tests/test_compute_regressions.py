"""Review regressions: no silent setting changes, device substitution or missing payloads."""
import json
import os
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

GPU = {'name': 'AMD Radeon RX', 'ordinal': 0}


class PreservedSettings(WindowCase):
    environment = {cb.ENV_BACKEND: cb.WINDOWS_ML}

    def test_running_model_selection_is_restored_when_new_preset_requires_crepe(self):
        controller = self.window.backend_controller
        controller.engine.settings = SimpleNamespace(model_path='a.pth')
        self.window._on_backend_started()
        controller.is_running = True
        controller.update.side_effect = lambda state: self.window._on_backend_error(cb.UNSUPPORTED_WINML)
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
        self.assertEqual(self.window.file_algorithm_combo.currentText(), 'crepe')
        self.window.on_save_preset_clicked()
        disk = json.loads(main_window.PRESETS_PATH.read_text(encoding='utf-8'))
        saved = next(item for item in disk if item['id'] == preset['id'])
        self.assertEqual(saved['file_settings']['values']['algorithm'], 'crepe')
        self.assertEqual(self.window._file_problem(), cb.UNSUPPORTED_WINML)
        self.assertFalse(self.window.file_convert_button.isEnabled())

    def test_cpu_recovery_declined_preserves_preference_and_stays_blocked(self):
        data = Path(self.tempdir.name)
        original = cb.Preference(cb.WINDOWS_ML, GPU, True)
        cb.save_preference(data, original)
        cb.block_compute('simulated ONNX GPU device failure')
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
        cb.save_preference(data, cb.Preference(cb.WINDOWS_ML, GPU, True))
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
        os.environ[cb.ENV_BACKEND] = cb.WINDOWS_ML
        for error in (ValueError('bad checkpoint'), RuntimeError('PortAudioError -9997')):
            cb.record_device_failure(error)
            self.assertIsNone(cb.take_failure())
        cb.record_device_failure(RuntimeError('DXGI_ERROR_DEVICE_REMOVED'))
        self.assertIsNotNone(cb.take_failure())
        self.assertEqual(cb.actual_backend(), 'unavailable')

    def test_onnx_maps_duplicate_cards_and_software_indices(self):
        adapter = cb.Adapter('GPU', cb.VENDOR_AMD, 8 << 30, False)
        soft = cb.Adapter('GPU', 0, 0, True)
        self.assertEqual(cb.match_device(['GPU\0'], {'name': 'GPU', 'ordinal': 0}), 0)
        gpu = {'name': 'GPU', 'ordinal': 1}
        prefs = cb.Preference(cb.WINDOWS_ML, gpu, False)
        cb.apply_environment(cb.StartupPlan(prefs, cb.WINDOWS_ML, winml_device=2))
        with patch.object(cb, 'enumerate_adapters', return_value=[soft, adapter, adapter]):
            self.assertEqual(cb.winml_device_id(), 2)
        with patch.object(cb, 'enumerate_adapters', return_value=[soft, adapter]), \
                self.assertRaises(cb.ComputeUnavailableError):
            cb.winml_device_id()
        self.assertIsNotNone(cb.take_failure())

    def test_rmvpe_session_uses_selected_gpu_and_disables_silent_fallback(self):
        from infer.modules.onnx import winml_backend as backend, winml_session
        import infer.lib.rmvpe as rmvpe
        import onnxruntime as ort
        device = dict(LUID='gpu-two', provider='OpenVINOExecutionProvider', version='1.9')
        selected = MagicMock()
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(rmvpe, 'MelSpectrogram', return_value=MagicMock()), \
                patch('infer.modules.onnx.hubert_runtime.prepare_hubert') as encoder, \
                patch.object(backend, 'device_info', return_value=device), \
                patch.object(winml_session, 'device_info', return_value=device), \
                patch.object(winml_session.vendor_ep, 'resolve', return_value=(device, selected, {})), \
                patch.object(backend, '_probe_pitch') as probe, \
                patch.object(ort, 'SessionOptions') as opts, \
                patch.object(ort, 'InferenceSession') as create:
            root = Path(folder).resolve()
            ml = backend.WindowsML(root / 'cache', device_id=2)
            (root / 'assets/rmvpe').mkdir(parents=True)
            (root / 'assets/rmvpe/rmvpe.onnx').touch()
            create.return_value.get_providers.return_value = [device['provider'], 'CPUExecutionProvider']
            enc, pitch = ml.prepare_shared(root / 'assets')
            try:
                self.assertIs(enc, encoder.return_value)
                self.assertEqual(Path(create.call_args.args[0]), root / 'assets/rmvpe/rmvpe.onnx')
                self.assertNotIn('providers', create.call_args.kwargs)
                self.assertFalse(create.call_args.kwargs['enable_fallback'])
                probe.assert_called_once()
                opts.return_value.add_provider_for_devices.assert_called_once_with([selected], {})
                create.return_value.disable_fallback.assert_called_once()
                self.assertIs(pitch._pitch.model, pitch.session)
            finally:
                pitch.close()
                enc.close()
            create.return_value.get_providers.return_value = ['CPUExecutionProvider']
            with self.assertRaises(cb.ComputeUnavailableError):
                ml.prepare_shared(root / 'assets')

    def test_restart_clears_automatic_graph_decision_but_preserves_user_override(self):
        from tools import cuda_graph
        inherited = {'RVC_CUDA_GRAPH': '0', 'RVC_CUDA_GRAPH_AUTO': '0', 'BLACKWHALE_RUNTIME': 'dml'}
        env = cb.launch_environment(inherited)
        self.assertNotIn('RVC_CUDA_GRAPH', env)
        with patch.dict(os.environ, env, clear=True), patch.object(cuda_graph, '_probe_result', None), \
                patch.object(cuda_graph, 'detect_cuda_graph_support', return_value=True) as detect:
            self.assertTrue(cuda_graph.configure_cuda_graph('cuda:0'))
            detect.assert_called_once()
        self.assertEqual(cb.launch_environment({'RVC_CUDA_GRAPH': '0'}),
                         {'RVC_CUDA_GRAPH': '0'})


class PayloadRegressions(unittest.TestCase):
    def test_unified_read_rejects_legacy_runtime_and_stray_wheel(self):
        from test_payload_manifest import make_runtime, manifest
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            site = make_runtime(root)
            old = root / 'runtime-dml'
            old.mkdir()
            with self.assertRaises(RuntimeError):
                manifest.runtime_packages(root, 'unified')
            old.rmdir()
            (site / 'torch_directml').mkdir()
            with self.assertRaises(RuntimeError):
                manifest.runtime_packages(root, 'unified')

    def test_manifest_reads_the_unified_payload_not_the_host(self):
        from test_payload_manifest import make_runtime, manifest

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            make_runtime(root)
            packages = manifest.runtime_packages(root, 'unified')
            self.assertEqual({p['runtime'] for p in packages}, {'runtime'})
            versions = {p['name']: p['version'] for p in packages}
            self.assertEqual(versions['torch'], manifest.PINS['runtime']['torch'])
            self.assertEqual(versions['onnxruntime'], manifest.PINS['runtime']['onnxruntime'])
            self.assertEqual(versions['dpdfnet'], manifest.PINS['runtime']['dpdfnet'])
            with self.assertRaisesRegex(RuntimeError, 'Required runtime file missing'):
                manifest.runtime_packages(root / 'missing', 'unified')


if __name__ == '__main__':
    unittest.main()
