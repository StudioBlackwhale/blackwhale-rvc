"""File conversion mode: switching, settings isolation and the conversion flow (fake engine)."""
import json
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import test_model_settings as fixtures
from PySide6.QtTest import QTest

import file_conversion
from file_conversion import (FileConversionController, FileJob, FileSettings, decode_audio, file_algorithm,
                             plan_targets, write_audio)
from design_tokens import FILE_TITLE, REALTIME_TITLE

main_window = fixtures.main_window
import file_mode


class FakeEngine:
    def __init__(self, fail_names=(), prepare_error=None):
        self.fail_names = set(fail_names)
        self.prepare_error = prepare_error
        self.calls = []
        self.released = False

    def prepare(self, settings):
        if self.prepare_error:
            raise self.prepare_error

    def convert(self, job, settings):
        try:
            self.prepare(settings)
        except Exception as exc:
            raise file_conversion.ModelPreparationError(str(exc)) from exc
        self.calls.append((job, settings))
        if Path(job.source).name in self.fail_names:
            raise file_conversion.FileConversionError("音声データが空か、壊れています。")
        Path(job.target).write_bytes(b"converted")
        return job.target

    def release(self):
        self.released = True


class PureHelperTests(unittest.TestCase):
    def test_fcpe_and_unknown_algorithms_fall_back_to_rmvpe(self):
        self.assertEqual(file_algorithm("fcpe"), "rmvpe")
        self.assertEqual(file_algorithm("bogus"), "rmvpe")
        for name in ("rmvpe", "pm", "harvest", "crepe"):
            self.assertEqual(file_algorithm(name), name)

    def test_targets_never_overwrite_existing_or_each_other(self):
        with fixtures.tempfile.TemporaryDirectory() as folder:
            existing = Path(folder) / "voice_A.wav"
            existing.write_bytes(b"x")
            targets = plan_targets(["/in/voice.wav", "/other/voice.flac", "/in/x:y.wav"], folder, "A", "wav")
            names = [Path(item).name for item in targets]
            self.assertEqual(names, ["voice_A (2).wav", "voice_A (3).wav", "x_y_A.wav"])
            self.assertTrue(all(Path(item).parent == Path(folder) for item in targets))

    def test_model_names_with_path_characters_are_made_safe(self):
        targets = plan_targets(["/in/a.wav"], "/out", 'つくよみ/ちゃん: "1"', "flac")
        self.assertEqual(Path(targets[0]).name, "a_つくよみ_ちゃん_ _1_.flac")

    def test_wav_is_decoded_to_mono_16k_and_written_atomically(self):
        import numpy as np
        import soundfile as sf
        with fixtures.tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "stereo.wav"
            stereo = np.stack([np.full(48000, 0.5), np.full(48000, -0.1)], axis=1).astype("float32")
            sf.write(str(source), stereo, 48000)
            audio = decode_audio(str(source), 16000)
            self.assertEqual(audio.dtype, np.float32)
            self.assertEqual(audio.shape, (16000,))
            self.assertAlmostEqual(float(np.median(audio)), 0.2, places=3)
            target = Path(folder) / "out" / "converted.wav"
            write_audio(target, (audio * 10000).astype("int16"), 40000, "wav")
            self.assertEqual(sorted(path.name for path in target.parent.iterdir()), ["converted.wav"])
            data, rate = sf.read(str(target), dtype="int16")
            self.assertEqual(rate, 40000)
            self.assertEqual(len(data), 16000)

    def test_empty_or_unreadable_audio_is_a_clear_error(self):
        with fixtures.tempfile.TemporaryDirectory() as folder:
            broken = Path(folder) / "broken.wav"
            broken.write_bytes(b"not audio")
            with self.assertRaises(file_conversion.FileConversionError):
                decode_audio(str(broken))


class EngineCallTests(unittest.TestCase):
    """The real engine's call into the RVC file pipeline, with the heavy models replaced."""

    def test_pipeline_receives_settings_in_order_and_output_uses_the_model_rate(self):
        import sys
        import types
        import numpy as np
        import soundfile as sf
        import scipy.signal  # noqa: F401  (patch.dict would otherwise drop it, and C modules load once)
        fake_module = types.ModuleType("infer.modules.vc.pipeline")
        fake_module.input_audio_path2wav = {}
        fake_module.cache_harvest_f0 = MagicMock()
        import infer.modules.vc as vc_package
        # `from infer.modules.vc import pipeline` reads the package attribute first, which an
        # earlier test may already have set to the real module; replace both.
        with fixtures.tempfile.TemporaryDirectory() as folder, \
                patch.dict(sys.modules, {"infer.modules.vc.pipeline": fake_module}), \
                patch.object(vc_package, "pipeline", fake_module, create=True):
            source = Path(folder) / "in.wav"
            sf.write(str(source), np.full(32000, 2.0, dtype="float32"), 32000)  # clipping input
            engine = file_conversion.FileConversionEngine()
            engine.prepare = lambda settings: None
            engine.hubert, engine.net_g, engine.target_sr, engine.if_f0, engine.version = "H", "G", 40000, 1, "v2"
            engine.pipeline = MagicMock()
            engine.pipeline.pipeline.return_value = np.zeros(40000, dtype="int16")
            settings = FileSettings(model_path="m.pth", index_path=str(Path(folder) / "missing.index"),
                                    pitch=12, f0method="fcpe", index_rate=0.5, rms_mix_rate=0.25,
                                    protect=0.2, filter_radius=4, resample_sr=0, output_format="wav")
            target = Path(folder) / "out.wav"
            with self.assertRaisesRegex(file_conversion.FileConversionError, "Index"):
                engine.convert(FileJob(str(source), str(target)), settings)
            engine.pipeline.pipeline.assert_not_called()
            self.assertFalse(target.exists())
            Path(settings.index_path).write_bytes(b"test index stub")
            engine.convert(FileJob(str(source), str(target)), settings)
            args = engine.pipeline.pipeline.call_args.args
            self.assertEqual(args[:3], ("H", "G", 0))
            self.assertEqual(args[3].shape, (16000,))
            self.assertLessEqual(float(np.abs(args[3]).max()), 0.95 + 1e-6)  # normalized like vc_single
            self.assertTrue(args[4].startswith(str(source) + "#"))
            self.assertEqual(args[5:], ([0, 0, 0], 12, "rmvpe", settings.index_path, 0.5, 1, 4, 40000, 0, 0.25, "v2", 0.2, None))
            self.assertNotIn(args[4], fake_module.input_audio_path2wav)
            fake_module.cache_harvest_f0.cache_clear.assert_called_once()
            self.assertEqual(sf.info(str(target)).samplerate, 40000)

    def test_resampled_output_rate_follows_the_pipeline_rule(self):
        import sys
        import types
        import numpy as np
        import soundfile as sf
        import scipy.signal  # noqa: F401  (patch.dict would otherwise drop it, and C modules load once)
        fake_module = types.ModuleType("infer.modules.vc.pipeline")
        fake_module.input_audio_path2wav = {}
        fake_module.cache_harvest_f0 = MagicMock()
        import infer.modules.vc as vc_package
        # `from infer.modules.vc import pipeline` reads the package attribute first, which an
        # earlier test may already have set to the real module; replace both.
        with fixtures.tempfile.TemporaryDirectory() as folder, \
                patch.dict(sys.modules, {"infer.modules.vc.pipeline": fake_module}), \
                patch.object(vc_package, "pipeline", fake_module, create=True):
            source = Path(folder) / "in.wav"
            sf.write(str(source), np.zeros(16000, dtype="float32") + 0.1, 16000)
            engine = file_conversion.FileConversionEngine()
            engine.prepare = lambda settings: None
            engine.hubert, engine.net_g, engine.target_sr = "H", "G", 40000
            engine.pipeline = MagicMock()
            engine.pipeline.pipeline.return_value = np.zeros(48000, dtype="int16")
            target = Path(folder) / "out.flac"
            engine.convert(FileJob(str(source), str(target)),
                           FileSettings(model_path="m", resample_sr=48000, output_format="flac"))
            self.assertEqual(sf.info(str(target)).samplerate, 48000)
            self.assertEqual(sf.info(str(target)).format, "FLAC")


class ControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = fixtures.QApplication.instance() or fixtures.QApplication([])

    def run_controller(self, controller, jobs, settings):
        events = []
        controller.started_file.connect(lambda *args: events.append(("start",) + args))
        controller.file_finished.connect(lambda *args: events.append(("file",) + args))
        controller.failed.connect(lambda *args: events.append(("failed",) + args))
        done = []
        controller.finished.connect(done.append)
        self.assertTrue(controller.start(jobs, settings))
        self.assertFalse(controller.start(jobs, settings))  # one run at a time
        for _ in range(1000):
            if done:
                break
            QTest.qWait(10)
        self.assertEqual(len(done), 1)
        self.assertFalse(controller.is_running)
        return events, done[0]

    def test_each_file_reports_success_or_failure_and_the_run_continues(self):
        with fixtures.tempfile.TemporaryDirectory() as folder:
            engine = FakeEngine(fail_names={"bad.wav"})
            controller = FileConversionController(engine=engine)
            jobs = [FileJob(str(Path(folder) / name), str(Path(folder) / ("out-" + name)))
                    for name in ("a.wav", "bad.wav", "c.wav")]
            events, cancelled = self.run_controller(controller, jobs, FileSettings(model_path="m.pth"))
            self.assertFalse(cancelled)
            files = [event for event in events if event[0] == "file"]
            self.assertEqual([(event[1], bool(event[2]), bool(event[3])) for event in files],
                             [(0, True, False), (1, False, True), (2, True, False)])
            self.assertTrue((Path(folder) / "out-c.wav").is_file())

    def test_cancel_stops_before_the_next_file(self):
        engine = FakeEngine()
        gate = threading.Event()
        original = engine.convert

        def slow(job, settings):
            # Do not silently complete the fake file when a loaded full suite
            # delays the GUI callback. Completion is gated by the cancel signal.
            if not gate.wait(10):
                raise TimeoutError("cancel callback was not delivered")
            return original(job, settings)
        engine.convert = slow
        with fixtures.tempfile.TemporaryDirectory() as folder:
            controller = FileConversionController(engine=engine)
            jobs = [FileJob(str(Path(folder) / f"{n}.wav"), str(Path(folder) / f"o{n}.wav")) for n in range(3)]
            controller.started_file.connect(lambda *args: (controller.cancel(), gate.set()))
            events, cancelled = self.run_controller(controller, jobs, FileSettings(model_path="m.pth"))
            self.assertTrue(cancelled)
            self.assertEqual(len(engine.calls), 1)

    def test_model_load_failure_is_reported_once(self):
        controller = FileConversionController(engine=FakeEngine(prepare_error=RuntimeError("no hubert")))
        events, cancelled = self.run_controller(controller, [FileJob("a.wav", "b.wav")], FileSettings(model_path="m"))
        self.assertEqual(events, [("start", 0, 1, "a.wav"), ("failed", "no hubert")])
        self.assertFalse(cancelled)

    def test_model_failure_can_be_followed_by_success_on_same_controller(self):
        engine = FakeEngine(prepare_error=RuntimeError("no hubert"))
        controller = FileConversionController(engine=engine)
        self.addCleanup(controller.shutdown)
        with fixtures.tempfile.TemporaryDirectory() as folder:
            jobs = [FileJob("a.wav", str(Path(folder) / "out.wav"))]
            _, cancelled = self.run_controller(controller, jobs, FileSettings(model_path="m"))
            self.assertFalse(cancelled)
            engine.prepare_error = None
            events, cancelled = self.run_controller(controller, jobs, FileSettings(model_path="m"))
            self.assertFalse(cancelled)
            self.assertTrue(any(event[0] == "file" and event[2] for event in events))

    def test_repeated_fast_model_failures_finish_once_per_run(self):
        controller = FileConversionController(engine=FakeEngine(prepare_error=RuntimeError("no hubert")))
        self.addCleanup(controller.shutdown)
        done, failed = [], []
        controller.finished.connect(done.append)
        controller.failed.connect(failed.append)
        for _ in range(12):
            self.run_controller(controller, [FileJob("a.wav", "unused.wav")], FileSettings(model_path="m"))
        QTest.qWait(20)
        self.assertEqual(done, [False] * 12)
        self.assertEqual(failed, ["no hubert"] * 12)

    def test_shutdown_waits_without_gui_event_delivery(self):
        engine = FakeEngine()
        entered, release = threading.Event(), threading.Event()
        original = engine.convert

        def slow(job, settings):
            entered.set()
            if not release.wait(2):
                raise TimeoutError("test worker was not released")
            return original(job, settings)

        engine.convert = slow
        controller = FileConversionController(engine=engine)
        self.addCleanup(controller.shutdown)
        with fixtures.tempfile.TemporaryDirectory() as folder:
            jobs = [FileJob("a.wav", str(Path(folder) / "out.wav")), FileJob("b.wav", "unused.wav")]
            self.assertTrue(controller.start(jobs, FileSettings(model_path="m")))
            self.assertTrue(entered.wait(2))
            controller.cancel()
            release.set()
            # No processEvents/qWait: shutdown must not depend on GUI callbacks.
            controller.shutdown()
            self.assertTrue(engine.released)
            self.assertEqual(len(engine.calls), 1)
            self.assertTrue(controller._thread is None or controller._thread.isFinished())
            QTest.qWait(20)
            self.assertFalse(controller.is_running)


class FileModeWindowTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.window = self.fixture.window
        self.controller = self.window.backend_controller
        self.dialogs = MagicMock()
        self.dialogs.return_value.exec.return_value = True
        for module in (main_window, file_mode):
            dialog_patch = patch.object(module, "AppMessageDialog", self.dialogs)
            dialog_patch.start()
            self.addCleanup(dialog_patch.stop)
        self.engine = FakeEngine()
        engine_patch = patch.object(file_mode, "FileConversionController",
                                    lambda parent: FileConversionController(parent, engine=self.engine))
        engine_patch.start()
        self.addCleanup(engine_patch.stop)
        self.folder = Path(self.fixture.root)
        self.model = self.folder / "a.pth"
        self.model.write_bytes(b"model")
        for preset in self.window.presets:
            preset["model_path"] = str(self.folder / Path(preset["model_path"]).name)

    def enter(self):
        self.assertTrue(self.window.enter_file_mode())
        return self.window

    def audio_files(self, *names):
        import numpy as np
        import soundfile as sf
        paths = []
        for name in names:
            path = self.folder / "in" / name
            path.parent.mkdir(exist_ok=True)
            sf.write(str(path), np.zeros(1600, dtype='float32'), 16000)
            paths.append(str(path))
        return paths

    def wait_checked(self):
        for _ in range(500):
            if not self.window.file_preflight.is_running:
                break
            QTest.qWait(10)
            time.sleep(.01)  # Let the Python media worker run while Qt events are pumped.
        self.assertFalse(self.window.file_preflight.is_running)
        self.assertTrue(all(item.error == '' for item in self.window._file_inspections.values()))

    def wait_idle(self):
        for _ in range(300):
            if not self.window.file_conversion.is_running:
                break
            QTest.qWait(10)
        QTest.qWait(20)
        self.assertFalse(self.window.file_conversion.is_running)

    def test_switch_changes_title_cards_and_disables_realtime_controls(self):
        window = self.window
        self.assertEqual(window.windowTitle(), REALTIME_TITLE)
        self.assertEqual(window.title_bar.file_button.text(), "リアルタイム")
        self.enter()
        self.assertEqual(window.windowTitle(), FILE_TITLE)
        self.assertEqual(FILE_TITLE, REALTIME_TITLE)
        self.assertTrue(FILE_TITLE.startswith("Blackwhale RVCv2 Client"))
        self.assertNotIn('v0.0.0', FILE_TITLE)
        self.assertEqual(window.title_bar.file_button.text(), "ファイル変換")
        self.assertFalse(window.title_bar.mini_button.isEnabled())
        self.assertIs(window.cards_grid.itemAtPosition(0, 1).widget(), window.file_card_frame)
        self.assertIs(window.cards_grid.itemAtPosition(1, 0).widget(), window.file_general_frame)
        self.assertIs(window.cards_grid.itemAtPosition(1, 1).widget(), window.file_card_frame)
        self.assertFalse(hasattr(window, 'file_performance_frame'))
        self.assertFalse(window.footer_action_button.isEnabled())
        self.assertTrue(window.save_settings_button.isEnabled())
        self.assertEqual([row.title for row in window._file_rows()],
                         ["ピッチ", "Index使用率", "音量バランス", "音高の平滑化", "子音・息の保護"])
        self.assertEqual(list(window.file_algorithm_radios), ["rmvpe", "pm", "harvest", "crepe"])
        self.engine.released = False
        self.assertTrue(window.leave_file_mode())
        self.assertTrue(self.engine.released)  # file models leave VRAM before realtime preload
        self.assertEqual(window.windowTitle(), REALTIME_TITLE)
        self.assertIs(window.cards_grid.itemAtPosition(0, 1).widget(), window.audio_card_frame)
        self.assertTrue(window.title_bar.mini_button.isEnabled())
        self.assertTrue(window.footer_action_button.isEnabled())

    def test_running_realtime_conversion_is_stopped_after_a_notice(self):
        self.controller.is_running = True
        self.controller.reset_mock()
        self.enter()
        self.assertEqual(self.dialogs.call_args.args[1],
                         "リアルタイム変換を停止して、ファイル変換モードに切り替えます。")
        self.controller.stop.assert_called_once()

    def test_realtime_start_and_mini_mode_are_ignored_in_file_mode(self):
        self.enter()
        self.controller.reset_mock()
        self.window.on_start_clicked()
        self.window._on_program_shortcut("convert")
        self.window._on_program_shortcut("passthrough")
        self.window.enter_mini_mode()
        self.controller.start.assert_not_called()
        self.controller.preload.assert_not_called()
        self.assertFalse(self.window.passthrough_button.isChecked())
        self.assertFalse(getattr(self.window, "_mini_mode", False))

    def test_saved_shared_values_seed_file_mode_but_algorithm_does_not(self):
        window = self.window
        pitch = next(row for row in window._model_slider_rows() if row.title == "ピッチ")
        pitch.set_value(5)
        window.algorithm_radios["harvest"].setChecked(True)
        window.on_save_preset_clicked()
        pitch.set_value(11)
        self.enter()
        self.assertEqual(window._file_row("ピッチ").value_box.value(), 5)
        self.assertTrue(window.file_algorithm_radios["rmvpe"].isChecked())
        self.assertNotIn('fcpe', window.file_algorithm_combo.toolTip())
        self.assertTrue(window.file_algorithm_note.isHidden())
        self.assertFalse(window._file_row("音高の平滑化").isEnabled())
        window.file_algorithm_radios["harvest"].click()
        self.assertTrue(window._file_row("音高の平滑化").isEnabled())

    def test_file_values_never_reach_realtime_or_model_settings(self):
        window = self.window
        before = window._collect_runtime_state()["parameters"]
        saved = json.loads(main_window.PRESETS_PATH.read_text(encoding="utf-8"))
        self.enter()
        window._file_row("ピッチ").set_value(-12)
        window._file_row("子音・息の保護").set_value(80)
        self.assertEqual(window._collect_runtime_state()["parameters"], before)
        self.assertEqual(json.loads(main_window.PRESETS_PATH.read_text(encoding="utf-8")), saved)
        self.controller.update.assert_not_called()

    def test_conversion_passes_file_settings_and_marks_each_file(self):
        window = self.enter()
        self.engine.fail_names = {"bad.wav"}
        window.add_files(self.audio_files("one.wav", "bad.wav"))
        export = self.folder / "export"
        window._set_file_export_dir(str(export))
        window._file_row("ピッチ").set_value(7)
        window._file_row("子音・息の保護").set_value(60)
        window.file_algorithm_radios["harvest"].click()
        window._file_row("音高の平滑化").set_value(2)
        window.file_format_combo.setCurrentIndex(1)
        window.file_rate_combo.setCurrentIndex(file_conversion.OUTPUT_SAMPLE_RATES.index(48000))
        self.wait_checked()
        window.on_file_convert_clicked()
        self.assertEqual(window.file_convert_button.text(), "キャンセル")
        self.assertFalse(window.title_bar.file_button.isEnabled())
        self.assertFalse(window.leave_file_mode())
        self.wait_idle()
        (job, settings), _ = self.engine.calls
        self.assertEqual(settings.model_path, str(self.model))
        self.assertEqual((settings.pitch, settings.protect, settings.f0method, settings.filter_radius),
                         (7, 0.2, "harvest", 5))
        self.assertEqual((settings.output_format, settings.resample_sr), ("flac", 48000))
        self.assertEqual(Path(job.target), export / "one_A.flac")
        self.assertEqual(job.source_stamp, file_conversion.fingerprint(job.source))
        self.assertEqual([window.file_list.item(i).data(file_mode.STATUS_ROLE) for i in range(2)],
                         ["done", "failed"])
        self.assertEqual(self.dialogs.call_args.args[0], "一部のファイルを変換できませんでした")
        self.assertEqual(window.footer_status_label.text(), "一部失敗")
        self.assertIn("選択", self.dialogs.call_args.args[1])
        self.assertNotIn("カーソル", self.dialogs.call_args.args[1])
        window.file_list.setCurrentRow(1)
        self.assertEqual(window.file_inspection_label.toolTip(), "音声データが空か、壊れています。")
        window.file_list.setCurrentRow(0)
        self.assertTrue(window.file_inspection_label.isHidden())
        self.assertTrue(window.title_bar.file_button.isEnabled())
        self.assertTrue(window.leave_file_mode())

    def test_all_failed_shows_translated_reason_and_retry_clears_it(self):
        from ui_i18n import set_tooltips_enabled, tr
        window = self.enter()
        window.show()
        self.engine.fail_names = {"bad.wav"}
        window.add_files(self.audio_files("bad.wav"))
        self.wait_checked()
        set_tooltips_enabled(False)
        self.addCleanup(set_tooltips_enabled, True)
        window.on_file_convert_clicked()
        self.wait_idle()
        self.assertEqual(self.dialogs.call_args.args[0], "ファイルを変換できませんでした")
        self.assertEqual(self.dialogs.call_args.args[1], "音声データが空か、壊れています。")
        self.assertEqual(window.footer_status_label.text(), "変換失敗")
        self.assertTrue(window.file_inspection_label.isVisible())
        self.assertEqual(window.file_inspection_label.text(), self.dialogs.call_args.args[1])
        window.language_combo.setCurrentIndex(1)
        self.addCleanup(main_window.set_language, 'ja_JP')
        self.assertEqual(window.footer_status_label.text(), "변환 실패")
        self.assertEqual(window.file_inspection_label.text(), tr("音声データが空か、壊れています。"))
        self.engine.fail_names.clear()
        window.on_file_convert_clicked()
        self.wait_idle()
        self.assertTrue(window.footer_status_label.text().startswith("✓"))
        self.assertTrue(window.file_inspection_label.isHidden())

    def test_cancellation_and_setup_failure_are_not_file_failures(self):
        window = self.enter()
        window._file_results = dict(done=0, failed=1, total=2)
        window._file_failure = ""
        self.dialogs.reset_mock()
        window._on_file_conversion_finished(True)
        self.assertEqual(window.footer_status_label.text(), "キャンセルしました")
        self.dialogs.assert_not_called()
        window._file_failure = "モデルファイルが見つかりません。"
        window._on_file_conversion_finished(False)
        self.assertEqual(window.footer_status_label.text(), "エラー")
        self.assertEqual(self.dialogs.call_args.args[0], "ファイル変換を開始できませんでした")

    def test_list_actions_leave_originals_and_explain_missing_destination(self):
        window = self.enter()
        paths = self.audio_files("one.wav", "two.wav")
        window.add_files(paths)
        self.wait_checked()
        self.assertTrue(window.file_inspection_label.isHidden())
        window._set_file_export_dir("")
        self.assertEqual(window.file_inspection_label.accessibleName(), "書き出し先を選択してください。")
        self.assertFalse(window.file_inspection_label.isHidden())
        window._set_file_export_dir(str(self.folder))
        self.assertTrue(window.file_inspection_label.isHidden())
        window.file_list.setCurrentRow(1)
        window.file_remove_button.click()
        self.assertEqual(window._file_paths(), paths[:1])
        window.file_clear_button.click()
        self.assertEqual(window._file_paths(), [])
        self.assertTrue(all(Path(p).is_file() for p in paths))
        self.assertTrue(window.file_inspection_label.isHidden())

    def test_missing_inputs_are_explained_before_starting(self):
        window = self.enter()
        window.on_file_convert_clicked()
        self.assertEqual(self.dialogs.call_args.args[1], "変換するファイルを追加してください。")
        window.add_files(self.audio_files("one.wav"))
        self.assertEqual(window._file_export_dir, str(self.folder / "in"))  # defaults to the source folder
        window.clear_selected_preset()
        window.on_file_convert_clicked()
        self.assertEqual(self.dialogs.call_args.args[1], "モデルを選択してください。")
        self.assertEqual(self.engine.calls, [])

    def test_duplicate_and_missing_files_are_not_added(self):
        window = self.enter()
        paths = self.audio_files("one.wav")
        self.assertEqual(window.add_files(paths + paths + [str(self.folder / "missing.wav")]), 1)
        self.assertEqual(window.file_list.count(), 1)

    def test_missing_encoder_keeps_saved_choice_until_user_replaces_it(self):
        formats = tuple(s for s in file_mode.audio_formats() if s.key != 'ogg')
        keys = tuple(s.key for s in formats)
        self.window.ui_state[file_mode.FILE_STATE_KEY] = {'output_format': 'ogg'}
        with patch.object(file_mode, 'OUTPUT_FORMATS', keys), \
                patch.object(file_mode, 'audio_formats', return_value=formats):
            window = self.enter()
            combo = window.file_format_combo
            self.assertEqual(window._file_output_format(), 'ogg')
            self.assertFalse(combo.model().item(combo.currentIndex()).isEnabled())
            window.file_rate_combo.setCurrentIndex(1)
            self.assertEqual(window._file_saved_state()['output_format'], 'ogg')
            window.add_files(self.audio_files('voice.wav'))
            self.assertFalse(window.file_convert_button.isEnabled())
            self.assertIn('ogg', window._file_problem())
            combo.setCurrentIndex(combo.findData('flac'))
            self.wait_checked()
            self.assertEqual(window._file_saved_state()['output_format'], 'flac')
            self.assertEqual(combo.findData('ogg'), -1)

    def test_output_preferences_survive_restart(self):
        window = self.enter()
        window._file_row("子音・息の保護").set_value(50)
        window.file_format_combo.setCurrentIndex(1)
        window._set_file_export_dir(str(self.folder))
        window._store_file_state()
        window.on_save_preset_clicked()
        restarted = self.fixture.create_window()
        self.assertTrue(restarted.enter_file_mode())
        self.assertEqual(restarted._file_row("子音・息の保護").value_box.value(), 50)
        self.assertEqual(restarted._file_output_format(), "flac")
        self.assertEqual(restarted._file_export_dir, str(self.folder))
        self.assertEqual(restarted.windowTitle(), FILE_TITLE)

    def test_language_change_keeps_the_file_mode_title(self):
        window = self.enter()
        self.addCleanup(fixtures.main_window.set_language, "ja_JP")
        window.language_combo.setCurrentIndex(1)
        self.assertEqual(window.windowTitle(), FILE_TITLE)
        self.assertEqual(window.title_bar.file_button.text(), "파일 변환")
        self.assertEqual(window.file_add_button.text(), "파일 추가")
        window.language_combo.setCurrentIndex(0)
        self.assertEqual(window.title_bar.file_button.text(), "ファイル変換")

    def test_closing_waits_for_the_running_file(self):
        window = self.enter()
        window.add_files(self.audio_files("one.wav"))
        self.wait_checked()
        window.on_file_convert_clicked()
        window.close()
        thread = window.file_conversion._thread
        self.assertTrue(thread is None or thread.isFinished())
        self.assertTrue(self.engine.released)


if __name__ == "__main__":
    unittest.main()
