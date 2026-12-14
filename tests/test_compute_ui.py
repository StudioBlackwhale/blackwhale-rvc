"""[BETA] Processing device: settings dialog, restart flow and what DirectML hides."""
from contextlib import ExitStack
import importlib.util
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import test_model_settings as fixtures  # sets up the import path and offscreen Qt

from PySide6.QtWidgets import QDialog

from configs import compute_backend as cb
import compute_dialog
from compute_dialog import ComputeDialog
from desktop_integration import TrayController
import main_window
from program_settings import ProgramSettingsDialog
from realtime_backend import RealtimeSettings
import ui_i18n

ROOT = Path(__file__).resolve().parents[1]
GB = 1 << 30
NVIDIA = cb.Adapter("NVIDIA GeForce RTX 4070", cb.VENDOR_NVIDIA, 12 * GB, False)
RADEON = cb.Adapter("AMD Radeon RX 7800 XT", cb.VENDOR_AMD, 16 * GB, False)
INTEL = cb.Adapter("Intel(R) UHD Graphics 770", cb.VENDOR_INTEL, 128 << 20, False)


def _load_entry_point():
    spec = importlib.util.spec_from_file_location("compute_ui_app", ROOT / "rvc_ui_layout_prototype" / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


entry = _load_entry_point()


class WindowCase(unittest.TestCase):
    """A real main window from the shared fixture, without inheriting that fixture's tests."""
    environment = {}

    def setUp(self):
        patcher = patch.dict(os.environ, self.environment)
        patcher.start()
        self.addCleanup(patcher.stop)
        # Tests elsewhere that run the real entry point publish a decision for the whole process.
        for name in (cb.ENV_BACKEND, cb.ENV_GPU, cb.ENV_FORCE_FP32, cb.ENV_RUNTIME, cb.ENV_HOP,
                     cb.ENV_ACTUAL, cb.ENV_BLOCKED, cb.ENV_DML_ORT_DEVICE):
            if name not in self.environment:
                os.environ.pop(name, None)
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.window, self.app, self.tempdir = self.fixture.window, self.fixture.app, self.fixture.tempdir


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "app"
        self.data = Path(self.temp.name) / "data"
        self.root.mkdir()
        self.data.mkdir()
        self.dialogs = []
        self.addCleanup(lambda: [dialog.deleteLater() for dialog in self.dialogs])

    def install_dml_runtime(self):
        (self.root / cb.DML_RUNTIME).mkdir()
        (self.root / cb.DML_RUNTIME / "python39.dll").touch()

    def dialog(self, adapters):
        dialog = ComputeDialog(self.root, self.data, adapters=adapters)
        self.dialogs.append(dialog)
        dialog.show()
        self.app.processEvents()
        return dialog

    def choose(self, dialog, mode):
        dialog.mode_combo.setCurrentIndex(dialog._mode_index(mode))
        self.app.processEvents()

    def confirm(self, accepted):
        return patch.object(compute_dialog.AppMessageDialog, "exec",
                            lambda dialog: QDialog.Accepted if accepted else QDialog.Rejected)

    def test_directml_cannot_be_chosen_without_its_runtime(self):
        dialog = self.dialog([RADEON])
        item = dialog.mode_combo.model().item(dialog._mode_index(cb.DIRECTML))
        self.assertFalse(item.isEnabled())
        self.assertEqual(dialog._backend(), cb.CPU)
        self.assertIn("DirectML", dialog.hint.text())

    def test_gpu_list_and_fp32_follow_the_backend(self):
        self.install_dml_runtime()
        dialog = self.dialog([INTEL, RADEON, NVIDIA])
        gpus = lambda: [dialog.gpu_combo.itemText(i) for i in range(1, dialog.gpu_combo.count())]
        self.assertEqual((dialog._backend(), gpus()), (cb.CUDA, [NVIDIA.name]))  # automatic, NVIDIA present
        self.assertTrue(dialog.fp32_check.isVisible())
        self.assertTrue(dialog.fp32_hint.isVisible())
        self.assertEqual(dialog.fp32_hint.text(), dialog.fp32_check.toolTip())
        option_gap = dialog.fp32_hint.y() - (dialog.fp32_check.y() + dialog.fp32_check.height())
        general_gap = dialog.hint.y() - (dialog.fp32_hint.y() + dialog.fp32_hint.height())
        self.assertGreaterEqual(option_gap, 0)
        self.assertLess(option_gap, general_gap)
        self.choose(dialog, cb.DIRECTML)
        self.assertEqual(gpus(), [INTEL.name, RADEON.name, NVIDIA.name])
        self.assertFalse(dialog.fp32_check.isVisible())  # FP16 does not exist there: hidden, not disabled
        self.assertFalse(dialog.fp32_label.isVisible())
        self.assertFalse(dialog.fp32_hint.isVisible())
        self.assertTrue(dialog.hint.isVisible())
        self.choose(dialog, cb.CPU)
        self.assertFalse(dialog.gpu_combo.isVisible())
        self.assertFalse(dialog.fp32_hint.isVisible())
        self.assertIsNone(dialog.value().gpu)
        self.choose(dialog, cb.CUDA)
        self.assertTrue(dialog.fp32_hint.isVisible())

    def test_unchanged_closes_without_asking_or_saving(self):
        dialog = self.dialog([NVIDIA])
        with patch.object(compute_dialog.AppMessageDialog, "exec", side_effect=AssertionError("asked")):
            dialog.accept()
        self.assertFalse(dialog.restart_requested)
        self.assertFalse((self.data / cb.PREFERENCE_FILE).exists())

    def test_declined_restart_saves_nothing_and_stays_open(self):
        dialog = self.dialog([NVIDIA])
        dialog.fp32_check.setChecked(True)
        with self.confirm(False):
            dialog.accept()
        self.assertTrue(dialog.isVisible())
        self.assertFalse(dialog.restart_requested)
        self.assertEqual(cb.load_preference(self.data), cb.DEFAULT_PREFERENCE)

    def test_confirmed_change_is_saved_and_requests_a_restart(self):
        self.install_dml_runtime()
        dialog = self.dialog([INTEL, RADEON])
        self.choose(dialog, cb.DIRECTML)
        dialog.gpu_combo.setCurrentIndex(2)
        with self.confirm(True):
            dialog.accept()
        self.assertTrue(dialog.restart_requested)
        self.assertEqual(cb.load_preference(self.data),
                         cb.Preference(cb.DIRECTML, {"name": RADEON.name, "ordinal": 0}, False))

    def test_saved_choice_is_shown_again(self):
        self.install_dml_runtime()
        cb.save_preference(self.data, cb.Preference(cb.DIRECTML, {"name": RADEON.name, "ordinal": 0}, True))
        dialog = self.dialog([INTEL, RADEON])
        self.assertEqual(dialog.value(), cb.load_preference(self.data))
        self.assertEqual(dialog.gpu_combo.currentText(), RADEON.name)

    def test_missing_saved_gpu_is_not_rewritten_to_automatic(self):
        self.install_dml_runtime()
        original = cb.Preference(cb.DIRECTML, {'name': RADEON.name, 'ordinal': 0}, False)
        cb.save_preference(self.data, original)
        dialog = self.dialog([INTEL])
        self.assertEqual(dialog.value(), original)
        self.assertFalse(dialog.gpu_combo.model().item(dialog.gpu_combo.currentIndex()).isEnabled())

    def test_mode_switch_resets_a_gpu_the_new_mode_cannot_use(self):
        self.install_dml_runtime()
        dialog = self.dialog([RADEON, NVIDIA])
        self.choose(dialog, cb.DIRECTML)
        dialog.gpu_combo.setCurrentIndex(1)  # the Radeon: DirectML only
        self.choose(dialog, cb.CUDA)
        self.assertEqual(dialog.gpu_combo.currentIndex(), 0)
        self.assertIsNone(dialog.value().gpu)
        self.assertNotIn('使用不可', [dialog.gpu_combo.itemText(i) for i in range(dialog.gpu_combo.count())][-1])
        self.choose(dialog, cb.DIRECTML)
        dialog.gpu_combo.setCurrentIndex(2)  # the NVIDIA: both modes can use it
        self.choose(dialog, cb.CUDA)
        self.assertEqual(dialog.value().gpu, {"name": NVIDIA.name, "ordinal": 0})

    def test_every_new_text_is_translated(self):
        self.addCleanup(ui_i18n.set_language, "ja_JP")
        sources = [text for _, text in compute_dialog.MODE_LABELS if text != "CPU"]
        sources += [compute_dialog.RESTART_TITLE, compute_dialog.RESTART_MESSAGE, "デバイス設定（ベータ）",
                    "処理方式", "使用するGPU", "FP32を強制", "変更", "変更は再起動後に適用されます。",
                    entry.COMPUTE_FALLBACK_MESSAGE, compute_dialog.CPU_RECOVERY,
                    cb.UNSUPPORTED_CREPE, cb.UNAVAILABLE, cb.VOCODER_NOTICE,
                    '処理デバイスエラー', '使用不可', 'アルゴリズムを選択']
        for language in ("ko_KR", "en_US", "zh_CN", "zh_TW"):
            ui_i18n.set_language(language)
            for source in sources:
                self.assertTrue(ui_i18n._catalog.get(source), (language, source))


class SettingsFlowTests(WindowCase):
    def setUp(self):
        super().setUp()
        self.data = Path(self.tempdir.name) / "data"
        self.data.mkdir()
        patcher = patch.object(main_window, "APP_DATA_DIR", self.data)
        patcher.start()
        self.addCleanup(patcher.stop)

    def settings(self):
        dialog = ProgramSettingsDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_general_tab_has_the_row_outside_the_ordinary_values(self):
        dialog = self.settings()
        self.assertTrue(dialog.tabs.widget(0).isAncestorOf(dialog.compute_button))
        self.assertEqual(dialog.compute_summary.text(), ui_i18n.tr("自動"))
        before = dialog._values()
        cb.save_preference(self.data, cb.Preference(cb.CPU, None, False))
        dialog._refresh_compute_summary()
        self.assertEqual(dialog.compute_summary.text(), "CPU")
        self.assertEqual(dialog._values(), before)  # never part of the unsaved-changes check

    def test_closing_the_device_dialog_without_a_change_keeps_settings_open(self):
        dialog = self.settings()
        fake = MagicMock(restart_requested=False)
        with patch.object(compute_dialog, "ComputeDialog", return_value=fake), \
                patch.object(dialog, "accept") as accept:
            dialog._open_compute_settings()
        accept.assert_not_called()
        self.assertFalse(dialog.compute_restart_requested)

    def test_confirmed_change_saves_the_other_settings_then_restarts(self):
        events = []
        self.window.tray_controller = SimpleNamespace(
            restart_application=lambda: events.append("restart") or True)

        def run(dialog):
            fake = MagicMock(restart_requested=True)
            with patch.object(compute_dialog, "ComputeDialog", return_value=fake):
                dialog._open_compute_settings()
            events.append("settings closed")
            return QDialog.Accepted

        with patch.object(ProgramSettingsDialog, "exec", run), \
                patch.object(self.window, "apply_program_preferences") as apply:
            self.window.open_program_settings()
        apply.assert_called_once()
        self.assertEqual(events, ["settings closed", "restart"])

    def test_ordinary_close_never_restarts(self):
        self.window.tray_controller = MagicMock()
        with patch.object(ProgramSettingsDialog, "exec", lambda dialog: QDialog.Rejected):
            self.window.open_program_settings()
        self.window.tray_controller.restart_application.assert_not_called()


class RestartTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        self.addCleanup(cb.take_failure)

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_tray_restart_is_refused_under_a_dialog_and_undone_when_quit_is_refused(self):
        tray = MagicMock()
        tray._exiting = False
        tray.restart_requested = tray.compute_restart_requested = False
        tray.app.activeModalWidget.return_value = object()
        self.assertFalse(TrayController.restart_application(tray))
        tray.quit.assert_not_called()
        tray.app.activeModalWidget.return_value = None
        self.assertFalse(TrayController.restart_application(tray))  # a conversion was kept
        self.assertFalse(tray.restart_requested or tray.compute_restart_requested)
        tray.quit.side_effect = lambda: setattr(tray, "_exiting", True)
        self.assertTrue(TrayController.restart_application(tray))
        self.assertTrue(tray.restart_requested and tray.compute_restart_requested)

    def test_startup_claims_single_instance_before_switching_runtime(self):
        plan = cb.StartupPlan(cb.DEFAULT_PREFERENCE, cb.DIRECTML, cb.DML_RUNTIME, True)
        with patch.object(entry.compute_backend, "plan_startup", return_value=plan), \
                patch.object(entry.compute_backend, "relaunch") as launch, \
                patch.object(entry.compute_backend, "apply_environment") as publish, \
                patch.object(entry, "QApplication"), patch.object(entry, "set_process_identity"), \
                patch.object(entry, "SingleInstance") as instance:
            self.assertEqual(entry.main(), 0)
        launch.assert_called_once_with(Path(entry.CURRENT_DIR).parent, cb.DML_RUNTIME, hop=True,
                                       data_dir=entry.APP_DATA_DIR)
        publish.assert_not_called()
        instance.return_value.acquire.assert_called_once()
        self.assertTrue(instance.return_value.close.called)

    def test_duplicate_launch_does_not_touch_the_crash_marker(self):
        with patch.object(entry, 'QApplication'), patch.object(entry, 'set_process_identity'), \
                patch.object(entry, 'SingleInstance') as instance, \
                patch.object(entry, 'select_compute_runtime') as select:
            instance.return_value.acquire.return_value = False
            self.assertEqual(entry.main(), 0)
        select.assert_not_called()

    def test_failed_child_launch_never_opens_an_unlocked_ui(self):
        plan = cb.StartupPlan(cb.DEFAULT_PREFERENCE, cb.DIRECTML, cb.DML_RUNTIME, True)
        released = MagicMock()
        with patch.object(cb, 'plan_startup', return_value=plan), \
                patch.object(cb, 'relaunch', side_effect=OSError('missing executable')), \
                self.assertLogs(level='ERROR'), self.assertRaises(RuntimeError):
            entry.select_compute_runtime('root', released)
        released.assert_called_once()

    def test_startup_publishes_the_decision_when_already_in_the_right_runtime(self):
        plan = cb.StartupPlan(cb.DEFAULT_PREFERENCE, cb.CUDA, cb.DEFAULT_RUNTIME, False)
        with patch.object(entry.compute_backend, "plan_startup", return_value=plan), \
                patch.object(entry.compute_backend, "relaunch") as launch, \
                patch.object(entry.compute_backend, "apply_environment") as publish:
            self.assertEqual(entry.select_compute_runtime("root"), (False, False))
        publish.assert_called_once_with(plan)
        launch.assert_not_called()

    def test_an_unfinished_directml_start_is_reported_to_the_caller(self):
        plan = cb.StartupPlan(cb.DEFAULT_PREFERENCE, cb.CUDA, cb.DEFAULT_RUNTIME, False, True)
        with patch.object(entry.compute_backend, "plan_startup", return_value=plan), \
                patch.object(entry.compute_backend, "relaunch") as launch, \
                patch.object(entry.compute_backend, "apply_environment") as publish:
            self.assertEqual(entry.select_compute_runtime("root"), (False, True))
        publish.assert_called_once_with(plan)
        launch.assert_not_called()

    def test_a_failure_in_the_beta_code_never_blocks_startup(self):
        with patch.object(entry.compute_backend, "plan_startup", side_effect=RuntimeError("broken")), \
                self.assertLogs(level="ERROR"):
            self.assertEqual(entry.select_compute_runtime("root"), (False, True))

    def test_relaunch_uses_the_runtime_of_the_saved_choice(self):
        with patch.object(entry.compute_backend, "wanted_runtime", return_value=cb.DML_RUNTIME) as wanted, \
                patch.object(entry.compute_backend, "relaunch") as launch:
            entry.relaunch_for_compute("root")
        root = Path("root").resolve()
        wanted.assert_called_once_with(root, entry.APP_DATA_DIR)
        launch.assert_called_once_with(root, cb.DML_RUNTIME, data_dir=entry.APP_DATA_DIR)

    def lifecycle(self, compute, fallback=False):
        events = []
        with ExitStack() as stack:
            for name in ("set_process_identity", "configure_platform", "set_window_identity", "QFontDatabase", "tune_font"):
                stack.enter_context(patch.object(entry, name))
            stack.enter_context(patch.object(entry, "select_compute_runtime", return_value=(False, fallback)))
            messages = stack.enter_context(patch.object(entry, "QMessageBox"))
            messages.question.side_effect = lambda *args: events.append("told") or messages.No
            stack.enter_context(patch.object(entry.compute_backend, "clear_start",
                                             side_effect=lambda folder: events.append("start-finished")))
            stack.enter_context(patch.object(entry, "PROFILE", SimpleNamespace(development=False)))
            stack.enter_context(patch.object(entry, "seed_language", create=True))
            stack.enter_context(patch("installation_defaults.seed_language"))
            stack.enter_context(patch("distribution_setup.finish_pending_audio", return_value=""))
            stack.enter_context(patch.object(entry, "QApplication")).return_value.exec.return_value = 0
            stack.enter_context(patch.object(entry, "UI_STATE_PATH")).read_text.return_value = "{}"
            stack.enter_context(patch.object(entry, "MainWindow")).side_effect = \
                lambda: events.append("window") or MagicMock()
            instance = stack.enter_context(patch.object(entry, "SingleInstance")).return_value
            instance.acquire.return_value = True
            instance.close.side_effect = lambda: events.append("lock-released")
            tray = stack.enter_context(patch.object(entry, "TrayController")).return_value
            tray.restart_requested = True
            tray.compute_restart_requested = compute
            stack.enter_context(patch.object(entry, "relaunch_for_compute",
                                             side_effect=lambda root: events.append("compute")))
            stack.enter_context(patch.object(entry, "relaunch_development",
                                             side_effect=lambda root: events.append("development")))
            entry.main()
        return events

    def test_release_restarts_for_a_device_change_after_the_lock_is_released(self):
        self.assertEqual(self.lifecycle(True), ["window", "start-finished", "lock-released", "compute"])
        self.assertEqual(self.lifecycle(False), ["window", "start-finished", "lock-released", "development"])

    def test_a_fallback_start_tells_the_user_before_the_window(self):
        self.assertEqual(self.lifecycle(False, fallback=True)[:3], ["told", "window", "start-finished"])


class DirectMLHidesWhatItCannotDo(WindowCase):
    environment = {cb.ENV_BACKEND: cb.DIRECTML}

    def test_controls_are_hidden_not_disabled(self):
        window = self.window
        window.show()
        self.app.processEvents()
        self.assertFalse(window.vocoder_check.isVisible())
        self.assertTrue(window.output_noise_check.isVisible())
        self.assertEqual(window.algorithm_combo.findText("crepe"), -1)
        self.assertTrue(window.algorithm_radios["crepe"].isHidden())
        self.assertTrue(window.integrated_fade_check.isVisible())  # the neighbour stays
        self.assertTrue(window.dpdfnet_toggle.isVisible())

    def test_saved_values_are_kept_but_do_not_reach_the_engine(self):
        window = self.window
        window.algorithm_radios["crepe"].setChecked(True)
        window.vocoder_check.setChecked(True)
        window.output_noise_check.setChecked(True)
        self.assertEqual(window.algorithm_combo.currentIndex(), -1)  # explicit choice required
        state = window._collect_runtime_state()
        self.assertEqual((state["algorithm"], state["vocoder"], state["output_noise_cancel"]), ("crepe", True, True))
        model = Path(self.tempdir.name) / "m.pth"
        model.touch()
        state.update(model_path=str(model), audio_input="Test mic", audio_output="Test speaker")
        with self.assertRaisesRegex(ValueError, 'DirectML'):
            RealtimeSettings.from_state(state)
        state['algorithm'] = 'rmvpe'
        settings = RealtimeSettings.from_state(state)
        self.assertEqual((settings.f0method, settings.use_pv, settings.output_noise_reduce), ("rmvpe", False, True))

    def test_file_mode_has_no_crepe_either(self):
        from file_conversion import file_algorithm
        self.assertEqual(file_algorithm("crepe"), "crepe")
        self.window._ensure_file_mode_widgets()
        self.assertEqual(self.window.file_algorithm_combo.findText("crepe"), -1)
        self.assertTrue(self.window.file_algorithm_radios["crepe"].isHidden())


class OtherBackendsShowEverything(WindowCase):
    def test_nothing_is_hidden_and_settings_pass_through(self):
        for backend in (None, cb.CUDA, cb.CPU):
            with self.subTest(backend=backend), patch.dict(os.environ, {cb.ENV_BACKEND: backend or ""}):
                window = self.fixture.create_window()
                window.show()
                self.app.processEvents()
                self.assertTrue(window.vocoder_check.isVisible())
                self.assertTrue(window.output_noise_check.isVisible())
                self.assertGreaterEqual(window.algorithm_combo.findText("crepe"), 0)
                from file_conversion import file_algorithm
                self.assertEqual(file_algorithm("crepe"), "crepe")
                window.hide()


if __name__ == "__main__":
    unittest.main()
