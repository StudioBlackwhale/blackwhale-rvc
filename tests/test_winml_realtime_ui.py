"""The UI resolves Windows ML only while preparing on its worker, without audio devices."""
from dataclasses import replace
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication

import block_benchmark as bench
import realtime_backend as rb
from configs import compute_backend as cb
from rvc_ui_layout_prototype import winml_selection as selection


class RealtimeWindowsMLUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        env = patch.dict(os.environ, {cb.ENV_BACKEND: cb.WINDOWS_ML})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(cb.ENV_BLOCKED, None)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        model = root / "모델.pth"
        model.touch()
        self.state = dict(model_path=str(model), audio_input="In", audio_output="Out")
        self.settings = rb.RealtimeSettings.from_state(self.state)
        self.device = SimpleNamespace(device_id=2, cache_root=root, prepare_shared=Mock())
        self.lookup_threads = []

        def resolve():
            self.lookup_threads.append(threading.get_ident())
            return self.device

        self.selected = self.stub(selection, "selected_windows_ml", side_effect=resolve)
        diagnostics = Mock()
        diagnostics.bind.side_effect = lambda f, request: f
        self.stub(rb, "get_diagnostics", return_value=diagnostics)
        self.controller = rb.RealtimeBackendController()
        self.controller._metrics_timer.stop()
        self.addCleanup(self.controller.deleteLater)
        self.engine = self.controller.engine
        self.stub(rb, "_load_runtime_modules")
        self.stub(rb, "Config", return_value=SimpleNamespace(device="cpu", is_half=False, use_jit=False))
        self.stub(self.engine, "update_devices")
        self.stub(self.engine, "set_devices")
        self.stub(self.engine, "start_stream", side_effect=AssertionError("No real audio"))
        self.stub(rb, "torch", new=None)
        self.addCleanup(self.controller.shutdown, 3)
        self.completed = []
        self.errors = []
        self.controller.preloaded.connect(lambda: self.completed.append("prepared"))
        self.controller.preload_error.connect(self.errors.append)
        self.controller.error.connect(self.errors.append)

    def stub(self, target, name, **kwargs):
        handle = patch.object(target, name, **kwargs)
        self.addCleanup(handle.stop)
        return handle.start()

    def wait(self):
        self.controller._thread.join(5)
        self.assertFalse(self.controller._thread.is_alive())
        self.app.processEvents()

    def test_preload_resolves_device_on_worker_and_shows_current_stage(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        binding = Mock()
        def load(device, assets, settings, config, timing, *, cancel, progress):
            self.assertIs(device, self.device)
            progress("hubert/export")
            entered.set()
            self.assertTrue(release.wait(4))
            return binding
        with patch("infer.modules.onnx.realtime_binding.prepare_binding", side_effect=load), \
                patch.object(self.engine, "_prepare_vc", return_value=True) as ready:
            self.selected.assert_not_called()
            self.controller.preload(self.state)
            self.assertTrue(entered.wait(3))
            self.controller.refresh_processing_status()
            self.assertIn("HuBERT", self.controller._last_processing_status[1])
            release.set()
            self.wait()
        self.assertEqual(len(self.lookup_threads), 1)
        self.assertNotEqual(self.lookup_threads[0], threading.get_ident())
        self.assertEqual(self.completed, ["prepared"])
        self.assertEqual(self.errors, [])
        self.assertEqual(self.controller._last_processing_status, ("idle", "", False))
        ready.assert_called_once()
        self.assertTrue(self.controller.release_model())
        binding.close.assert_called_once()

    def test_stop_during_warmup_retires_graph_without_stale_success(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        binding = Mock()
        def warmup(*a):
            entered.set()
            self.assertTrue(release.wait(4))
            return True
        with patch("infer.modules.onnx.realtime_binding.prepare_binding", return_value=binding), \
                patch.object(self.engine, "_prepare_vc", side_effect=warmup):
            self.controller.preload(self.state)
            self.assertTrue(entered.wait(3))
            self.controller.stop()
            release.set()
            self.wait()
        self.assertFalse(self.completed or self.errors)
        binding.close.assert_called_once()
        self.assertIsNone(self.engine._winml_binding)

    def test_missing_selection_never_falls_back_and_worker_finishes(self):
        self.selected.side_effect = None
        self.selected.return_value = None
        self.controller.preload(self.state)
        self.wait()
        self.assertTrue(self.errors)
        self.assertFalse(self.controller._model_worker_active or self.controller.is_preloading)
        rb._load_runtime_modules.assert_not_called()
        self.assertFalse(self.completed)

    def test_gpu_changed_after_preload_never_reuses_session(self):
        self.engine._windows_ml = self.device
        binding = Mock()
        binding.synth.session.device = {"LUID": "old"}
        self.engine._winml_binding = binding
        with patch("infer.modules.onnx.winml_session.device_info", return_value={"LUID": "new"}):
            self.controller.preload(self.state)
            self.wait()
        self.assertTrue(self.errors)
        binding.close.assert_called_once()
        rb._load_runtime_modules.assert_not_called()

    def test_unsupported_algorithm_preserves_selection_and_never_prepares(self):
        self.state["algorithm"] = "harvest"
        self.controller.start(self.state)
        self.assertTrue(self.errors)
        self.assertEqual(self.state["algorithm"], "harvest")
        self.assertFalse(self.controller._model_worker_active)
        self.selected.assert_not_called()

    def test_formant_replaces_inflight_graph_and_queues_warmup_on_every_backend(self):
        new = replace(self.settings, formant=.75)
        self.assertNotEqual(rb._load_signature(self.settings), rb._load_signature(new))
        self.assertFalse(rb._settings_need_restart(self.settings, replace(new, formant=self.settings.formant, pitch=3)))
        with patch.object(type(self.engine), "is_running", True), \
                patch.object(rb.RealtimeSettings, "from_state", return_value=new), \
                patch.object(self.engine, "update_settings") as update:
            self.engine.settings = self.settings
            self.controller.update({})
            self.assertIs(self.controller._pending_restart_settings, new)
            self.assertTrue(self.controller._restart_timer.isActive())
            update.assert_not_called()
        for mode in (cb.CPU, cb.CUDA):
            os.environ[cb.ENV_BACKEND] = mode
            self.assertTrue(rb._settings_need_restart(self.settings, new))
            self.assertNotEqual(rb._load_signature(self.settings), rb._load_signature(new))

    def test_benchmark_uses_one_private_synth_directory_and_preserves_shared_cache(self):
        measure = bench.BlockBenchmark(self.settings)
        engine = measure.engine
        engine._windows_ml = self.device
        shared = self.device.cache_root / "shared.onnx"
        shared.touch()
        first = engine._winml_graph_backend()
        self.assertEqual(first.cache_root.parent, self.device.cache_root)
        self.assertIs(first.prepare_shared, self.device.prepare_shared)
        (first.cache_root / "graph").touch()
        engine._drop_winml_binding()
        self.assertFalse(first.cache_root.exists())
        second = engine._winml_graph_backend()
        measure.close()
        self.assertFalse(second.cache_root.exists())
        self.assertTrue(shared.exists())
