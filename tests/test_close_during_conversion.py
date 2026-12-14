"""Closing the app during file conversion: confirm, then drop the file at the next inference segment."""
import inspect
import sys
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import test_model_settings as fixtures
import test_desktop_integration as tray_tests
import file_conversion
from file_conversion import FileConversionAborted, FileConversionController, FileJob, FileSettings
from test_file_mode import FakeEngine

main_window = fixtures.main_window


class SegmentedEngine(FakeEngine):
    """Converts in `segments` steps and calls abort_check between them, like the RVC pipeline."""

    def __init__(self, segments=50, step=0.02):
        super().__init__()
        self.segments, self.step = segments, step
        self.abort_check = None
        self.entered = threading.Event()
        self.done_segments = 0

    def convert(self, job, settings):
        self.entered.set()
        for _ in range(self.segments):
            if self.abort_check is not None:
                self.abort_check()
            time.sleep(self.step)
            self.done_segments += 1
        return super().convert(job, settings)


class ControllerTests(unittest.TestCase):
    def run_jobs(self, engine, folder):
        controller = FileConversionController(engine=engine)
        self.addCleanup(controller.shutdown)
        jobs = [FileJob("a.wav", str(Path(folder) / "a_out.wav")), FileJob("b.wav", str(Path(folder) / "b_out.wav"))]
        self.assertTrue(controller.start(jobs, FileSettings(model_path="m")))
        self.assertTrue(engine.entered.wait(2))
        return controller, jobs

    def test_shutdown_drops_the_current_file_within_a_segment(self):
        engine = SegmentedEngine(segments=500)  # ~10 s if it were not stopped
        with fixtures.tempfile.TemporaryDirectory() as folder:
            controller, jobs = self.run_jobs(engine, folder)
            started = time.perf_counter()
            controller.shutdown()
            self.assertLess(time.perf_counter() - started, 2.0)
            self.assertLess(engine.done_segments, 500)
            self.assertFalse(Path(jobs[0].target).exists())  # nothing half-written
            self.assertFalse(Path(jobs[1].target).exists())
            self.assertTrue(engine.released)
            self.assertIsNone(engine.abort_check)

    def test_stop_button_still_finishes_the_current_file(self):
        engine = SegmentedEngine(segments=10)
        with fixtures.tempfile.TemporaryDirectory() as folder:
            controller, jobs = self.run_jobs(engine, folder)
            controller.cancel()
            self.assertTrue(controller.wait(3000))
            self.assertEqual(engine.done_segments, 10)
            self.assertTrue(Path(jobs[0].target).exists())
            self.assertFalse(Path(jobs[1].target).exists())


class EngineTests(unittest.TestCase):
    def test_hook_is_wired_into_the_file_pipeline_and_cleared(self):
        import numpy as np
        fake_module = types.ModuleType("infer.modules.vc.pipeline")
        fake_module.input_audio_path2wav = {}
        fake_module.cache_harvest_f0 = MagicMock()
        import infer.modules.vc as vc_package
        engine = file_conversion.FileConversionEngine()
        engine.prepare = lambda settings: None
        engine.hubert, engine.net_g, engine.target_sr, engine.if_f0, engine.version = "H", "G", 40000, 1, "v2"
        seen = []

        class Pipeline:
            segment_hook = None

            def pipeline(self, *args, **kwargs):
                for _ in range(3):
                    seen.append(self.segment_hook)
                    self.segment_hook()
                return np.zeros(10, dtype="float32")

        engine.pipeline = Pipeline()
        calls = []

        def abort_after_two():
            calls.append(1)
            if len(calls) > 2:
                raise FileConversionAborted()
        engine.abort_check = abort_after_two
        with patch.dict(sys.modules, {"infer.modules.vc.pipeline": fake_module}), \
                patch.object(vc_package, "pipeline", fake_module, create=True):
            with self.assertRaises(FileConversionAborted):
                engine._infer_audio(np.zeros(16000, dtype="float32"), "in.wav", FileSettings(model_path="m"))
        self.assertTrue(all(hook is abort_after_two for hook in seen))
        self.assertIsNone(engine.pipeline.segment_hook)

    def test_rvc_file_pipeline_checks_between_segments(self):
        try:
            from infer.modules.vc.pipeline import Pipeline
        except ImportError as exc:  # librosa etc. are only in the Windows runtime
            self.skipTest(str(exc))
        source = inspect.getsource(Pipeline.pipeline)
        self.assertEqual(source.count("self.segment_hook()"), 2)  # every split segment and the tail
        self.assertIn("self.segment_hook = None", inspect.getsource(Pipeline.__init__))


class AbortPointTests(unittest.TestCase):
    """Quit signal reaches reading, the last segment and saving (file_media helpers mocked)."""

    def setUp(self):
        import numpy as np
        self.np = np
        self.folder = fixtures.tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.engine = file_conversion.FileConversionEngine()
        self.event = threading.Event()

        def check():
            if self.event.is_set():
                raise FileConversionAborted()
        self.engine.abort_event, self.engine.abort_check = self.event, check
        self.calls = []
        patches = {
            "fingerprint": lambda path: "stamp",
            "validate_destination": lambda *a, **k: None,
            "decode_audio": lambda path, sr=16000, cancel=None: np.zeros(16000, dtype="float32"),
            "write_audio": lambda *a, **k: self.calls.append(("recovery", a[0])),
        }
        for name, value in patches.items():
            p = patch.object(file_conversion, name, value)
            p.start()
            self.addCleanup(p.stop)

    def info(self, tracks=1, video=()):
        return types.SimpleNamespace(video_codecs=video, stamp="stamp", duration=1.0,
                                     tracks=[types.SimpleNamespace(ordinal=i) for i in range(tracks)])

    def use(self, preflight=None, decode=None, write=None):
        def default_preflight(path, *args, cancel=None):
            self.calls.append(("preflight", cancel))
            return types.SimpleNamespace(error="", info=self.current_info, track=0)

        def default_decode(path, track=0, rate=16000, preview=False, cancel=None):
            self.calls.append(("decode", track, cancel))
            return self.np.zeros(rate, dtype="float32")

        def default_write(target, *args, cancel=None):
            self.calls.append(("write", target, cancel))
            Path(target).write_bytes(b"x")
        for name, value in (("preflight", preflight or default_preflight), ("decode", decode or default_decode),
                            ("write_result", write or default_write)):
            p = patch.object(file_conversion, name, value)
            p.start()
            self.addCleanup(p.stop)

    def job(self, track=0):
        return FileJob("in.mkv", str(Path(self.folder.name) / "out.wav"), audio_track=track)

    def test_quit_during_the_last_segment_drops_the_result(self):
        self.current_info = self.info()
        self.use()

        def infer(audio, source, settings):
            self.event.set()  # the user confirmed quitting while the last segment ran
            return self.np.zeros(100, dtype="float32"), 40000
        self.engine._infer_audio = infer
        with self.assertRaises(FileConversionAborted):
            self.engine.convert(self.job(), FileSettings(model_path="m"))
        self.assertEqual([c for c in self.calls if c[0] in ("write", "recovery")], [])

    def test_quit_signal_is_passed_to_reading_and_saving(self):
        self.current_info = self.info(video=("h264",))
        self.use()
        self.engine._infer_audio = lambda audio, source, settings: (self.np.zeros(100, dtype="float32"), 40000)
        self.engine.convert(self.job(), FileSettings(model_path="m"))
        self.assertEqual([c[-1] for c in self.calls], [self.event] * 3)  # preflight, decode, write

    def test_media_cancel_while_reading_is_an_abort_without_recovery(self):
        self.current_info = self.info(video=("h264",))

        def decode(path, track=0, rate=16000, preview=False, cancel=None):
            self.assertIs(cancel, self.event)
            raise file_conversion.MediaCancelled()
        self.use(decode=decode)
        with self.assertRaises(FileConversionAborted):
            self.engine.convert(self.job(), FileSettings(model_path="m"))
        self.assertNotIn("recovery", [c[0] for c in self.calls])

    def test_all_tracks_stop_reading_after_the_quit(self):
        self.current_info = self.info(tracks=4, video=("h264",))

        def decode(path, track=0, rate=16000, preview=False, cancel=None):
            self.calls.append(("decode", track))
            self.event.set()
            return self.np.zeros(rate, dtype="float32")
        self.use(decode=decode)
        self.engine.prepare = MagicMock()
        with self.assertRaises(FileConversionAborted):
            self.engine.convert(self.job("all"), FileSettings(model_path="m"))
        self.assertEqual([c for c in self.calls if c[0] == "decode"], [("decode", 0)])
        self.engine.prepare.assert_not_called()

    def test_all_tracks_quit_while_saving_removes_saved_tracks(self):
        self.current_info = self.info(tracks=3)
        saved = []

        def write(target, *args, cancel=None):
            Path(target).write_bytes(b"x")
            saved.append(target)
            self.event.set()  # quit right after the first track was saved
        self.use(write=write)
        self.engine._infer_audio = lambda audio, source, settings: (self.np.zeros(100, dtype="float32"), 40000)
        with self.assertRaises(FileConversionAborted):
            self.engine.convert(self.job("all"), FileSettings(model_path="m"))
        self.assertEqual(len(saved), 1)
        self.assertFalse(Path(saved[0]).exists())
        self.assertNotIn("recovery", [c[0] for c in self.calls])
        self.assertEqual([p.name for p in Path(self.folder.name).iterdir()], [])  # temp folder gone too


class ConfirmTests(tray_tests.TrayTests):
    """Reuses the tray fixture; only the tests below run for this class."""

    def converting(self):
        self.window.file_conversion = MagicMock(is_running=True)

    def answer(self, value):
        asked = []
        p = patch.object(main_window.AppMessageDialog, "exec", lambda dialog: asked.append(dialog.windowTitle()) or value)
        p.start()
        self.addCleanup(p.stop)
        return asked

    def test_nothing_converting_asks_nothing(self):
        asked = self.answer(1)
        self.assertTrue(self.window.confirm_quit_during_file_conversion())
        self.assertEqual(asked, [])

    def test_quit_from_tray_can_be_refused(self):
        self.converting()
        asked = self.answer(0)
        with patch.object(self.app, "quit") as quit_app:
            self.controller.quit()
        quit_app.assert_not_called()
        self.assertEqual(asked, ["ファイル変換中"])
        self.window.file_conversion.shutdown.assert_not_called()
        self.backend.shutdown.assert_not_called()

    def test_quit_from_tray_after_yes_shuts_down(self):
        self.converting()
        asked = self.answer(1)
        with patch.object(self.app, "quit") as quit_app:
            self.controller.quit()
        quit_app.assert_called_once()
        self.assertEqual(asked, ["ファイル変換中"])  # asked once, not again by the close event
        self.window.file_conversion.shutdown.assert_called_once()

    def test_window_close_without_tray_can_be_refused(self):
        self.tray_class.isSystemTrayAvailable.return_value = False
        self.converting()
        self.answer(0)
        self.assertFalse(self.window.close())
        self.assertTrue(self.window.isVisible())
        self.window.file_conversion.shutdown.assert_not_called()
        self.answer(1)
        self.assertTrue(self.window.close())
        self.window.file_conversion.shutdown.assert_called_once()

    def test_refused_restart_does_not_restart_on_a_later_quit(self):
        import rvc_ui_layout_prototype.app_environment as environment
        from types import SimpleNamespace
        self.window.removeEventFilter(self.controller)
        with patch.object(environment, 'PROFILE', SimpleNamespace(development=True)):
            dev = tray_tests.desktop.TrayController(self.window)
        self.addCleanup(dev.shutdown)
        self.converting()
        self.answer(0)
        with patch.object(self.app, "quit") as quit_app:
            dev.restart()
        quit_app.assert_not_called()
        self.assertFalse(dev.restart_requested)

    def test_quit_from_the_tray_shows_the_window_before_asking(self):
        self.converting()
        self.window.close()  # hidden to the tray
        self.assertFalse(self.window.isVisible())
        visible = []
        p = patch.object(main_window.AppMessageDialog, "exec", lambda dialog: visible.append(self.window.isVisible()) or 0)
        p.start()
        self.addCleanup(p.stop)
        with patch.object(self.app, "quit"):
            self.controller.quit()
        self.assertEqual(visible, [True])

    def test_close_to_tray_keeps_converting_without_asking(self):
        self.converting()
        asked = self.answer(0)
        self.assertFalse(self.window.close())  # hidden to the tray
        self.assertEqual(asked, [])
        self.window.file_conversion.shutdown.assert_not_called()


# Do not run the inherited tray tests twice.
for _name in [n for n in dir(tray_tests.TrayTests) if n.startswith("test_")]:
    if _name not in ConfirmTests.__dict__:
        setattr(ConfirmTests, _name, None)


if __name__ == "__main__":
    unittest.main()
