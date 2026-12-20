import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from configs import compute_backend as cb
from rvc_ui_layout_prototype import app_environment
from rvc_ui_layout_prototype.winml_selection import selected_windows_ml


class TestWindowsMLSelection(unittest.TestCase):
    def setUp(self):
        self.profile = SimpleNamespace(development=True, cache_root=Path.cwd() / "scratch")
        for ctx in (patch.dict(os.environ, {cb.ENV_BACKEND: cb.WINDOWS_ML}),
                    patch.object(app_environment, "PROFILE", self.profile)):
            ctx.start()
            self.addCleanup(ctx.stop)
        os.environ.pop(cb.ENV_BLOCKED, None)

    def test_resolves_only_explicit_winml(self):
        with patch.object(cb, "winml_device_id") as pick:
            for mode in (cb.CUDA, cb.CPU, cb.AUTO):
                os.environ[cb.ENV_BACKEND] = mode
                self.assertIsNone(selected_windows_ml())
            pick.assert_not_called()

    def test_missing_adapter_cannot_select_diagnostic_mode(self):
        for value in (None, True, -1):
            with patch.object(cb, "winml_device_id", return_value=value):
                with self.assertRaises(cb.ComputeUnavailableError):
                    selected_windows_ml()

    def test_isolated_cache_per_profile(self):
        with patch.object(cb, "winml_device_id", return_value=1):
            backend = selected_windows_ml()
            self.assertEqual(backend.device_id, 1)
            self.assertEqual(backend.cache_root, (self.profile.cache_root / "winml").resolve())
            self.profile.cache_root = None
            with self.assertRaises(cb.ComputeUnavailableError):
                selected_windows_ml()
            self.profile.development = False
            folder = Path.cwd() / "private"
            self.profile.data_directory = lambda fallback: folder
            backend = selected_windows_ml()
            self.assertEqual(backend.cache_root, (folder / "cache" / "winml").resolve())

    def test_broken_native_runtime_offers_the_existing_device_recovery(self):
        import sys
        from infer.modules.onnx.winml_session import device_info, open_session
        for module in (None, SimpleNamespace()):
            with patch.dict(sys.modules, {"onnxruntime": module}):
                for call in (lambda: open_session("voice.onnx", 0), lambda: device_info(0)):
                    with self.assertRaises(cb.ComputeUnavailableError) as caught:
                        call()
                    cb.record_device_failure(caught.exception)
                    self.assertTrue(cb.take_failure())
                    os.environ.pop(cb.ENV_BLOCKED, None)

    def test_onnx_module_must_match_its_distribution(self):
        import sys
        from unittest.mock import Mock
        from infer.modules.onnx import winml_session

        ort = Mock(__version__="1.30.1")
        with patch.dict(sys.modules, {"onnxruntime": ort}), \
                patch.object(winml_session, "ort_distribution_version", return_value="1.32.0"):
            with self.assertRaisesRegex(cb.ComputeUnavailableError, "version"):
                winml_session.open_session("voice.onnx", 0)
            ort.InferenceSession.assert_not_called()

    def test_blocked_gpu_does_not_start(self):
        os.environ[cb.ENV_BLOCKED] = cb.UNAVAILABLE
        with self.assertRaises(cb.ComputeUnavailableError):
            selected_windows_ml()

    def test_hubert_worker_receives_workspace_even_when_launcher_changes_cwd(self):
        from infer.modules.onnx import hubert_runtime
        import tempfile
        with tempfile.TemporaryDirectory() as tmp, patch.object(hubert_runtime.subprocess, "Popen") as create:
            workspace = Path(tmp).resolve() / "분리된 캐시"
            (workspace / "graph").mkdir(parents=True)
            process = create.return_value.__enter__.return_value
            process.poll.return_value = process.returncode = 0
            for stage, device, suffix in (("export", None, []), ("verify", 0, ["0"])):
                hubert_runtime._worker(workspace, stage, Path(tmp), device, lambda: False)
                command = create.call_args.args[0]
                self.assertEqual(command[4:], [stage, str(Path(tmp)), str(workspace), *suffix])
