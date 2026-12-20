"""File-mode ONNX GPU selection, stage feedback and cancellation without hardware."""
from concurrent.futures import CancelledError
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, get_ident
import unittest
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication

from configs import compute_backend as cb
from file_conversion import FileConversionController, FileConversionEngine, FileJob, FileSettings
from file_mode import FileModeActions
from rvc_ui_layout_prototype import winml_selection


class FileDeviceUI(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "model.pth"
        path.touch()
        self.settings = FileSettings(str(path), pitch=14, index_rate=.25, dpdfnet_enabled=True)
        self.job = FileJob("in.wav", "out.wav")
        self.backend = Mock()
        self.voice, self.pitch, self.encoder = Mock(sample_rate=48000), Mock(), Mock()
        for component in (self.voice, self.pitch, self.encoder):
            component.session.device = {"LUID": "fixture"}
        self.backend.prepare_shared.return_value = self.encoder, self.pitch
        self.backend.prepare_file.return_value = self.voice
        self.enterContext(patch.dict(os.environ, {cb.ENV_BACKEND: cb.WINDOWS_ML, cb.ENV_BLOCKED: ""}))
        self.picker = self.enterContext(patch.object(winml_selection, "selected_windows_ml",
                                                     return_value=self.backend))

    def test_no_windows_ml_probe_for_cpu_or_cuda(self):
        for backend in (cb.CPU, cb.CUDA):
            with patch.dict(os.environ, {cb.ENV_BACKEND: backend}):
                engine = FileConversionEngine()
                engine._ensure_runtime = Mock()
                engine._ensure_hubert = Mock()
                engine._ensure_model = Mock()
                engine.prepare(self.settings)
                engine._ensure_model.assert_called_once_with(self.settings.model_path)
        self.picker.assert_not_called()

    def test_explicit_injection_keeps_its_device(self):
        engine = FileConversionEngine(windows_ml=self.backend)
        with patch.object(engine, "_prepare_windows_ml") as prepare:
            engine.prepare(self.settings)
        prepare.assert_called_once_with(self.settings)
        self.picker.assert_not_called()

    def test_reused_file_voice_revalidates_gpu_and_releases_all_stale_sessions(self):
        self.backend.device_id = 0
        engine = FileConversionEngine()
        with patch("infer.modules.vc.pipeline.Pipeline"), patch(
                "infer.modules.onnx.winml_session.device_info",
                side_effect=[{"LUID": "fixture"}, {"LUID": "replaced"}]) as info:
            engine.prepare(self.settings)
            engine.prepare(self.settings)
            with self.assertRaises(cb.ComputeUnavailableError):
                engine.prepare(self.settings)
        self.assertEqual(info.call_count, 2)
        self.assertEqual(self.picker.call_count, 3)
        self.backend.prepare_file.assert_called_once()
        for component in (self.encoder, self.pitch, self.voice):
            component.close.assert_called_once()
        self.assertIsNone(engine.model_key)
        self.assertIsNone(engine.windows_ml)
        self.assertIsNone(engine.hubert)

    def test_missing_adapter_after_preparation_closes_previous_voice(self):
        engine = FileConversionEngine()
        with patch("infer.modules.vc.pipeline.Pipeline"):
            engine.prepare(self.settings)
            self.picker.side_effect = cb.ComputeUnavailableError("disconnected")
            with self.assertRaises(cb.ComputeUnavailableError):
                engine.prepare(self.settings)
        for component in (self.encoder, self.pitch, self.voice):
            component.close.assert_called_once()
        self.assertIsNone(engine.net_g)

    def test_missing_device_never_loads_the_default_backend(self):
        self.picker.return_value = None
        controller = FileConversionController()
        self.picker.assert_not_called()
        with patch.object(controller.engine, "_ensure_runtime") as load:
            with self.assertRaises(cb.ComputeUnavailableError):
                controller.engine.prepare(self.settings)
            load.assert_not_called()

    def test_unsupported_algorithm_preserves_saved_choice(self):
        screen = Mock()
        screen._file_algorithm.return_value = "harvest"
        self.assertEqual(FileModeActions._file_model_problem(screen), cb.UNSUPPORTED_WINML)
        with self.assertRaisesRegex(ValueError, "RMVPE"):
            FileConversionEngine().prepare(FileSettings("m.pth", f0method="harvest"))
        self.picker.assert_not_called()
        screen._selected_preset.assert_not_called()
        self.assertEqual(screen._file_algorithm(), "harvest")

    def test_prepare_can_be_cancelled_on_worker_and_retried(self):
        app = QApplication.instance() or QApplication([])
        controller = FileConversionController()
        self.addCleanup(controller.shutdown)
        engine = controller.engine
        stages, errors, finished, workers = [], [], [], []
        controller.preparing.connect(stages.append)
        controller.failed.connect(errors.append)
        controller.finished.connect(finished.append)
        entered, resume = Event(), Event()

        def select():
            workers.append(get_ident())
            return self.backend

        def wait_for_cancel(assets, *, cancel, progress):
            progress("hubert/export")
            entered.set()
            if not resume.wait(5) or not cancel():
                raise RuntimeError("preparation did not receive the stop event")
            raise CancelledError()

        def convert(job, settings):
            engine.prepare(settings)
            return job.target

        self.picker.side_effect = select
        self.backend.prepare_shared.side_effect = wait_for_cancel
        engine.convert = convert
        self.picker.assert_not_called()
        with patch("infer.modules.vc.pipeline.Pipeline"):
            self.assertTrue(controller.start([self.job], self.settings))
            try:
                self.assertTrue(entered.wait(5))
                controller.cancel()
            finally:
                resume.set()
            self.assertTrue(controller.wait(5000))
            for _ in range(3):
                app.processEvents()
            self.assertEqual(finished, [True])
            self.assertEqual(stages, ["hubert", ""])
            self.assertIsNone(engine.prepare_stage)
            self.assertIsNone(engine.prepare_cancel)
            self.assertIsNone(engine.model_key)
            self.assertNotEqual(workers, [get_ident()])
            self.backend.prepare_shared.side_effect = None
            self.assertTrue(controller.start([self.job], self.settings))
            self.assertTrue(controller.wait(5000))
            for _ in range(3):
                app.processEvents()
            self.assertEqual(finished, [True, False])
            self.assertEqual(errors, [])
            self.assertIs(engine.net_g, self.voice)
            self.assertEqual(len(workers), 2)
            self.assertNotIn(get_ident(), workers)
            self.assertEqual((self.settings.pitch, self.settings.index_rate), (14, .25))

    def test_preparation_stage_replaces_count_then_resumes_progress(self):
        screen = Mock(_file_shutting_down=False, _text_mode=False, _file_current=1,
                      _file_results=dict(total=3, done=0, failed=0), _conversion_percent=5)
        screen._show_conversion_progress.side_effect = lambda: FileModeActions._show_conversion_progress(screen)
        FileModeActions._on_conversion_preparing(screen, "rmvpe")
        self.assertIn("RMVPE", screen.file_progress_label.setText.call_args.args[0])
        FileModeActions._on_conversion_preparing(screen, "")
        self.assertIn("1 / 3", screen.file_progress_label.setText.call_args.args[0])
