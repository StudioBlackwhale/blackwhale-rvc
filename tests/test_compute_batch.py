"""Batch conversion can continue after a bad file but not a blocked device."""
import os
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from configs import compute_backend
from file_conversion import FileConversionWorker, FileJob, FileSettings


class BatchDeviceFailureTests(unittest.TestCase):
    def run_batch(self, backend, error):
        engine = SimpleNamespace(convert=Mock(side_effect=[error, "second.wav"]))
        worker = FileConversionWorker(
            engine, [FileJob("a.wav", "first.wav"), FileJob("b.wav", "second.wav")],
            FileSettings(model_path="m.pth"), threading.Event())
        started, finished, completed = [], [], []
        worker.started_file.connect(lambda i, total, src: started.append(i))
        worker.file_finished.connect(lambda i, dst, msg: finished.append((i, dst)))
        worker.completed.connect(completed.append)
        env = {compute_backend.ENV_BACKEND: backend, compute_backend.ENV_BLOCKED: ""}
        with patch.dict(os.environ, env), patch.object(compute_backend, "_pending_failure", None):
            with self.assertLogs("file_conversion", level="ERROR"):
                worker.run()
            pending = compute_backend.take_failure()
        self.assertEqual(completed, [False])
        self.assertEqual(engine.convert.call_count, len(started))
        return started, finished, pending

    def test_stop_before_decoding_next_input_on_device_failure(self):
        for backend, text in ((compute_backend.CUDA, "CUDA out of memory"),
                              (compute_backend.WINDOWS_ML, "AMDGPUExecutionProvider failure"),
                              (compute_backend.WINDOWS_ML, "OpenVINOExecutionProvider failure")):
            with self.subTest(backend=backend, error=text):
                started, finished, pending = self.run_batch(backend, RuntimeError(text))
                self.assertEqual(started, [0])
                self.assertEqual(finished, [(0, "")])
                self.assertTrue(pending)

    def test_bad_input_does_not_cancel_remaining_files(self):
        started, finished, pending = self.run_batch(compute_backend.CUDA, RuntimeError("decode failed"))
        self.assertEqual(started, [0, 1])
        self.assertEqual(finished, [(0, ""), (1, "second.wav")])
        self.assertFalse(pending)
