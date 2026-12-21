"""Use real isolated Python subprocesses and a temporary directory, without models."""
from concurrent.futures import CancelledError
from pathlib import Path
import sys
import tempfile
import unittest

from infer.modules.onnx.worker_process import run_worker, WorkerFailure


class WorkerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name).resolve() / "로컬 임시"
        self.work.mkdir()

    def worker(self, code, cancel=lambda: False):
        return run_worker([sys.executable, "-I", "-B", "-c", code, str(self.work)],
                          self.work, "synthesis check", cancel)

    def test_child_temp_is_private(self):
        self.worker("import sys,os,tempfile; from pathlib import Path; "
                    "p=Path(sys.argv[1]); assert Path(tempfile.gettempdir())==p; "
                    "assert Path(os.environ['TEMP'])==Path(os.environ['TMP'])==p; "
                    "assert os.environ['HF_HUB_OFFLINE']=='1'")
        self.assertEqual(list(self.work.iterdir()), [])

    def test_failure_class_and_cause_without_command_or_user_input(self):
        with self.assertRaises(WorkerFailure) as error:
            self.worker("import sys; print('x'*200000,file=sys.stderr); "
                        "raise RuntimeError('out of memory private text '+sys.argv[1])")
        self.assertIn("RuntimeError (out of memory)", str(error.exception))
        self.assertNotIn("private", str(error.exception))
        self.assertNotIn(str(self.work), str(error.exception))
        self.assertEqual(list(self.work.iterdir()), [])

    def test_cancel_after_launch_reaps_child(self):
        calls = iter([False, True])
        with self.assertRaises(CancelledError):
            self.worker("import time; time.sleep(10)", lambda: next(calls))
        self.assertEqual(list(self.work.iterdir()), [])
