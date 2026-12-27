"""Processing device selection, ONNX GPU feature limits and restart flow."""
from contextlib import ExitStack
import importlib.util
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import test_model_settings as fixtures  # sets up the import path and offscreen Qt

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QPushButton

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
        for name in (cb.ENV_BACKEND, cb.ENV_GPU, cb.ENV_FORCE_FP32, cb.ENV_DPDFNET_CUDA,
                     cb.ENV_ACTUAL, cb.ENV_BLOCKED, cb.ENV_WINML_DEVICE):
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

        self.winml = self.enterContext(patch.object(cb, "winml_available", return_value=True))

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

    def test_cpu_runtime_disables_cuda_and_preserves_other_gpu_choices(self):
        lib = self.root / "runtime/Lib/site-packages/torch/lib"
        lib.mkdir(parents=True)
        (lib / "torch_cpu.dll").touch()
        with patch.object(compute_dialog, "_cuda_names", side_effect=AssertionError("probed CUDA")):
            dialog = self.dialog([NVIDIA, NVIDIA, INTEL, RADEON])
        index = dialog._mode_index(cb.CUDA)
        self.assertFalse(dialog.mode_combo.model().item(index).isEnabled())
        self.assertEqual(dialog.mode_combo.itemData(index, Qt.ToolTipRole), ui_i18n.tr(compute_dialog.NO_CUDA_HINT))
        self.assertFalse(dialog.dpdfnet_cuda_check.isVisible())
        self.assertFalse(dialog.fp32_check.isVisible())
        self.assertEqual([label for label, _ in dialog._gpu_choices()], [INTEL.name, RADEON.name])
        self.assertEqual(dialog._backend(), cb.WINDOWS_ML)
        self.choose(dialog, cb.CPU)
        self.choose(dialog, cb.AUTO)
        self.assertEqual(dialog._backend(), cb.WINDOWS_ML)
        self.assertFalse(dialog._needs_restart())
        plain = self.dialog([NVIDIA])
        self.assertEqual(plain._backend(), cb.CPU)
        self.assertFalse(plain.gpu_combo.isVisible())
        self.assertFalse(plain.dpdfnet_cuda_check.isVisible())
        self.assertIn("CUDA", plain.mode_combo.toolTip())

    def test_cpu_runtime_allows_recovery_from_saved_cuda_without_resetting_flags(self):
        lib = self.root / "runtime/Lib/site-packages/torch/lib"
        lib.mkdir(parents=True)
        (lib / "torch_cpu.dll").touch()
        saved = cb.Preference(cb.CUDA, {"name": NVIDIA.name, "ordinal": 0}, True, True)
        cb.save_preference(self.data, saved)
        dialog = self.dialog([NVIDIA])
        self.assertFalse(dialog.fp32_check.isVisible())
        self.assertFalse(dialog.dpdfnet_cuda_check.isVisible())
        self.assertFalse(dialog.gpu_combo.isEnabled())
        self.assertEqual(dialog.value(), saved)
        self.assertIn("CUDA", dialog.hint.text())
        self.choose(dialog, cb.AUTO)
        self.assertEqual(dialog.value(), cb.Preference(cb.AUTO, None, True, True))
        self.assertEqual(dialog._backend(), cb.CPU)
        dialog.reject()
        self.assertEqual(cb.load_preference(self.data), saved)

    def test_windows_ml_offered_without_a_second_runtime(self):
        for gpu in (RADEON, INTEL):
            with self.subTest(gpu=gpu.name):
                dialog = self.dialog([gpu])
                self.assertTrue(dialog.mode_combo.model().item(dialog._mode_index(cb.WINDOWS_ML)).isEnabled())
                self.assertEqual(dialog._backend(), cb.WINDOWS_ML)
                self.assertEqual(dialog.value(), cb.DEFAULT_PREFERENCE)
                for vendor in ("CUDA", "MIGraphX", "OpenVINO"):
                    self.assertIn(vendor, dialog.mode_combo.toolTip())
                self.assertNotIn("Windows ML", dialog.mode_combo.toolTip())
                self.assertIn("RMVPE", dialog.hint.text())
                self.assertNotIn("DirectML", " ".join(dialog.mode_combo.itemText(i)
                                                      for i in range(dialog.mode_combo.count())))

    def test_windows_ml_is_disabled_on_nvidia_and_unsupported_adapters(self):
        for adapter in (NVIDIA, RADEON._replace(software=True), INTEL._replace(vendor_id=0)):
            with self.subTest(adapter=adapter):
                dialog = self.dialog([adapter])
                index = dialog._mode_index(cb.WINDOWS_ML)
                self.assertFalse(dialog.mode_combo.model().item(index).isEnabled())
                self.assertEqual(dialog._backend(), cb.CUDA if adapter == NVIDIA else cb.CPU)
                self.choose(dialog, cb.WINDOWS_ML)
                self.assertEqual(dialog.gpu_combo.count(), 0)

    def test_windows_ml_saved_nvidia_uses_cuda_without_editing_the_preference(self):
        saved = {"name": NVIDIA.name, "ordinal": 0}
        path = self.data / cb.PREFERENCE_FILE
        for mode, gpu in (("directml", None), ("directml", saved), (cb.WINDOWS_ML, saved)):
            with self.subTest(mode=mode, gpu=gpu):
                document = json.dumps(dict(version=1, mode=mode, gpu=gpu, force_fp32=True))
                path.write_text(document, encoding="utf-8")
                dialog = self.dialog([RADEON, NVIDIA])
                self.assertEqual(dialog.value(), cb.Preference(cb.CUDA, gpu, True))
                self.assertTrue(dialog.fp32_check.isVisible())
                self.assertEqual(dialog.value(), cb.plan_startup(self.root, self.data, [RADEON, NVIDIA]).preference)
                self.assertEqual(dialog.gpu_combo.currentText(), NVIDIA.name if gpu else ui_i18n.tr('自動'))
                with patch.object(cb, "enumerate_adapters", return_value=[RADEON, NVIDIA]), \
                        patch.object(cb, "actual_backend", return_value=cb.CUDA):
                    self.assertEqual(compute_dialog.summary(self.data), ui_i18n.tr('NVIDIA（CUDA）'))
                with patch.object(compute_dialog.AppMessageDialog, "exec", side_effect=AssertionError("asked")):
                    dialog.accept()
                self.assertFalse(dialog.restart_requested)
                self.assertEqual(path.read_text(encoding="utf-8"), document)

    def test_missing_windowsml_runtime_or_hardware_disables_windows_ml(self):
        for adapters, available in (([RADEON], False), ([], True)):
            with self.subTest(adapters=adapters, available=available):
                self.winml.return_value = available
                dialog = self.dialog(adapters)
                item = dialog.mode_combo.model().item(dialog._mode_index(cb.WINDOWS_ML))
                self.assertFalse(item.isEnabled())
                self.assertEqual(dialog._backend(), cb.CPU)

    def test_device_summary_in_auto_mode_identifies_windows_ml(self):
        with patch.object(cb, "actual_backend", return_value=cb.WINDOWS_ML):
            self.assertIn("MIGraphX / OpenVINO", compute_dialog.summary(self.data))

    def test_device_summary_identifies_the_current_vendor_provider(self):
        for adapter, provider in ((RADEON, "AMD MIGraphX"), (INTEL, "Intel OpenVINO")):
            for mode in (cb.AUTO, cb.WINDOWS_ML):
                with self.subTest(adapter=adapter, mode=mode), patch.dict(os.environ), \
                        patch.object(cb, "enumerate_adapters", return_value=[NVIDIA, adapter]):
                    cb.save_preference(self.data, cb.Preference(mode, {"name": adapter.name, "ordinal": 0}, False))
                    cb.apply_environment(cb.plan_startup(self.root, self.data))
                    os.environ[cb.ENV_ACTUAL] = cb.WINDOWS_ML
                    self.assertIn(provider, compute_dialog.summary(self.data))

    def test_auto_pinned_amd_on_mixed_system_follows_selected_gpu(self):
        pref = cb.Preference(cb.AUTO, {"name": RADEON.name, "ordinal": 0}, True)
        cb.save_preference(self.data, pref)
        dialog = self.dialog([RADEON, NVIDIA])
        self.assertEqual(dialog.value(), pref)
        self.assertEqual(dialog._backend(), cb.WINDOWS_ML)
        self.assertTrue(dialog.gpu_combo.model().item(dialog.gpu_combo.currentIndex()).isEnabled())
        self.assertFalse(dialog.fp32_check.isVisible())
        self.assertIn("RMVPE", dialog.hint.text())
        dialog.gpu_combo.setCurrentIndex(0)
        self.assertEqual(dialog._backend(), cb.CUDA)
        self.assertTrue(dialog.fp32_check.isVisible())
        self.assertIsNone(dialog.value().gpu)
        self.assertEqual(cb.load_preference(self.data), pref)

    def test_malformed_auto_requires_explicit_reset_and_confirmation(self):
        path = self.data / cb.PREFERENCE_FILE
        for devices in ([], [NVIDIA], [RADEON]):
            with self.subTest(devices=devices):
                document = json.dumps(dict(version=1, mode="auto", gpu={"name": RADEON.name}, force_fp32=True))
                path.write_text(document, encoding="utf-8")
                self.assertTrue(cb.plan_startup(self.root, self.data, devices).fallback)
                untouched = self.dialog(devices)
                self.assertTrue(untouched.gpu_combo.isVisible())
                self.assertFalse(untouched.gpu_combo.model().item(untouched.gpu_combo.currentIndex()).isEnabled())
                with patch.object(compute_dialog.AppMessageDialog, "exec", side_effect=AssertionError("asked")):
                    untouched.accept()
                self.assertEqual(path.read_text(encoding="utf-8"), document)
                dialog = self.dialog(devices)
                dialog.gpu_combo.setCurrentIndex(0)
                with self.confirm(False):
                    dialog.accept()
                self.assertFalse(dialog.restart_requested)
                self.assertEqual(path.read_text(encoding="utf-8"), document)
                with self.confirm(True):
                    dialog.accept()
                self.assertTrue(dialog.restart_requested)
                self.assertIsNone(json.loads(path.read_text(encoding="utf-8"))["gpu"])
                self.assertEqual(cb.load_preference(self.data), cb.Preference(cb.AUTO, None, True))
                self.assertFalse(cb.plan_startup(self.root, self.data, devices).fallback)

    def test_disconnected_last_gpu_can_be_cleared_in_auto_mode(self):
        pref = cb.Preference(cb.AUTO, {"name": RADEON.name, "ordinal": 0}, True)
        cb.save_preference(self.data, pref)
        dialog = self.dialog([])
        self.assertTrue(dialog.gpu_combo.isVisible())
        self.assertTrue(dialog.gpu_combo.isEnabled())
        self.assertIn(RADEON.name, dialog.gpu_combo.currentText())
        self.assertEqual(dialog.value(), pref)
        dialog.gpu_combo.setCurrentIndex(0)
        with self.confirm(True):
            dialog.accept()
        self.assertTrue(dialog.restart_requested)
        self.assertEqual(cb.load_preference(self.data), cb.Preference(cb.AUTO, None, True))
        self.assertFalse(cb.plan_startup(self.root, self.data, []).fallback)

    def test_new_explicit_windows_ml_choice_requires_a_gpu(self):
        dialog = self.dialog([])
        self.choose(dialog, cb.WINDOWS_ML)
        with patch.object(compute_dialog.AppMessageDialog, "exec", side_effect=AssertionError("asked")):
            dialog.accept()
        self.assertTrue(dialog.error_label.text())
        self.assertFalse(dialog.restart_requested)
        self.assertFalse((self.data / cb.PREFERENCE_FILE).exists())

    def test_saved_gpu_is_not_replaced_by_another_adapter(self):
        for mode in (cb.AUTO, cb.WINDOWS_ML):
            with self.subTest(mode=mode):
                pref = cb.Preference(mode, {"name": RADEON.name, "ordinal": 0}, True)
                cb.save_preference(self.data, pref)
                dialog = self.dialog([INTEL])
                self.assertEqual(dialog.value(), pref)
                with patch.object(compute_dialog.AppMessageDialog, "exec", side_effect=AssertionError("asked")):
                    dialog.accept()
                self.assertFalse(dialog.restart_requested)
                self.assertEqual(cb.load_preference(self.data), pref)

    def test_legacy_choice_is_read_without_pinning_or_rewriting(self):
        for gpu in (None, {"name": RADEON.name, "ordinal": 0}):
            with self.subTest(gpu=gpu):
                path = self.data / cb.PREFERENCE_FILE
                document = json.dumps(dict(version=1, mode="directml", gpu=gpu, force_fp32=True))
                path.write_text(document, encoding="utf-8")
                dialog = self.dialog([INTEL, RADEON])
                self.assertEqual(dialog.value(), cb.Preference(cb.WINDOWS_ML, gpu, True))
                with patch.object(compute_dialog.AppMessageDialog, "exec", side_effect=AssertionError("asked")):
                    dialog.accept()
                self.assertFalse(dialog.restart_requested)
                self.assertEqual(path.read_text(encoding="utf-8"), document)

    def test_virtual_display_duplicate_is_not_a_second_cuda_device(self):
        original = cb.Preference(cb.CUDA, {"name": NVIDIA.name, "ordinal": 1}, True)
        cb.save_preference(self.data, original)
        with patch.object(compute_dialog, "_cuda_names", return_value=[NVIDIA.name]) as query:
            dialog = self.dialog([NVIDIA, NVIDIA])
            self.assertEqual(dialog.value(), original)
            self.assertFalse(dialog.gpu_combo.model().item(2).isEnabled())
            self.choose(dialog, cb.WINDOWS_ML)
            self.assertEqual(dialog.gpu_combo.count(), 0)
            self.choose(dialog, cb.CUDA)
            self.assertEqual(dialog.gpu_combo.count(), 2)
            query.assert_called_once()
        self.assertEqual(cb.load_preference(self.data), original)

    def test_real_cuda_twins_are_selectable_and_simple_lists_need_no_probe(self):
        with patch.object(compute_dialog, "_cuda_names", return_value=[NVIDIA.name] * 2) as query:
            self.dialog([INTEL, NVIDIA])
            query.assert_not_called()
            dialog = self.dialog([NVIDIA, NVIDIA])
            self.assertEqual(dialog.gpu_combo.count(), 3)
            self.assertTrue(dialog.gpu_combo.model().item(2).isEnabled())
            self.assertEqual(dialog.gpu_combo.itemData(2)["ordinal"], 1)
        with patch.object(compute_dialog, "_cuda_names", side_effect=RuntimeError("driver missing")):
            self.assertEqual(self.dialog([NVIDIA, NVIDIA]).gpu_combo.count(), 1)

    def test_gpu_list_and_fp32_follow_the_backend(self):
        dialog = self.dialog([INTEL, RADEON, NVIDIA])
        gpus = lambda: [dialog.gpu_combo.itemText(i) for i in range(dialog.gpu_combo.count())
                        if dialog.gpu_combo.itemData(i) is not None]
        self.assertEqual((dialog._backend(), gpus()), (cb.CUDA, [NVIDIA.name, INTEL.name, RADEON.name]))
        self.assertTrue(dialog.fp32_check.isVisible())
        self.assertTrue(dialog.fp32_hint.isVisible())
        self.assertEqual(dialog.fp32_hint.text(), dialog.fp32_check.toolTip())
        option_gap = dialog.fp32_hint.y() - (dialog.fp32_check.y() + dialog.fp32_check.height())
        general_gap = dialog.hint.y() - (dialog.fp32_hint.y() + dialog.fp32_hint.height())
        self.assertGreaterEqual(option_gap, 0)
        self.assertLess(option_gap, general_gap)
        self.choose(dialog, cb.WINDOWS_ML)
        self.assertEqual(gpus(), [INTEL.name, RADEON.name])
        self.assertIn("Intel OpenVINO", dialog.hint.text())
        dialog.gpu_combo.setCurrentIndex(1)
        self.assertIn("AMD MIGraphX", dialog.hint.text())
        self.assertNotIn("OpenVINO", dialog.hint.text())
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

    def test_cuda_rows_align_and_labels_toggle_their_own_checkboxes(self):
        self.addCleanup(ui_i18n.set_language, ui_i18n.language)
        for language in ui_i18n.SUPPORTED_LANGUAGES:
            with self.subTest(language=language):
                ui_i18n.set_language(language)
                cb.save_preference(self.data, cb.Preference(cb.CPU, None, False))
                dialog = self.dialog([NVIDIA])
                self.choose(dialog, cb.CUDA)
                self.assertEqual(dialog.dpdfnet_cuda_label.font(), dialog.fp32_label.font())
                self.assertEqual(dialog.dpdfnet_cuda_label.x(), dialog.fp32_label.x())
                self.assertEqual(dialog.dpdfnet_cuda_check.x(), dialog.fp32_check.x())
                self.assertEqual(dialog.dpdfnet_cuda_hint.x(), dialog.fp32_hint.x())
                for name in ('fp32', 'dpdfnet_cuda'):
                    label = getattr(dialog, name + '_label')
                    check = getattr(dialog, name + '_check')
                    hint = getattr(dialog, name + '_hint')
                    self.assertIs(label.buddy(), check)
                    self.assertEqual(label.text(), check.accessibleName())
                    self.assertEqual(label.toolTip(), hint.text())
                    self.assertEqual(check.toolTip(), hint.text())
                    self.assertGreaterEqual(label.width(), label.sizeHint().width())
                    self.assertGreaterEqual(hint.height(), hint.heightForWidth(hint.width()))
                    self.assertLess(label.geometry().right(), check.x())
                    self.assertLess(check.geometry().bottom(), hint.y())
                    QTest.mouseClick(label, Qt.LeftButton)
                    self.assertTrue(check.isChecked())
                    QTest.mouseClick(check, Qt.LeftButton)
                    self.assertFalse(check.isChecked())
                dialog.close()

    def test_dpdfnet_cuda_is_opt_in_and_preserved_for_non_cuda_modes(self):
        dialog = self.dialog([NVIDIA, RADEON])
        check = dialog.dpdfnet_cuda_check
        self.assertTrue(check.isVisible())
        self.assertFalse(check.isChecked())
        check.setChecked(True)
        with self.confirm(False):
            dialog.accept()
        self.assertTrue(dialog.isVisible())
        self.assertFalse(cb.load_preference(self.data).dpdfnet_cuda)
        for mode in (cb.WINDOWS_ML, cb.CPU):
            self.choose(dialog, mode)
            self.assertFalse(check.isVisible())
            self.assertFalse(dialog.dpdfnet_cuda_label.isVisible())
            self.assertFalse(dialog.dpdfnet_cuda_hint.isVisible())
            self.assertTrue(dialog.value().dpdfnet_cuda)
        with self.confirm(True):
            dialog.accept()
        self.assertTrue(dialog.restart_requested)
        pref = cb.load_preference(self.data)
        self.assertEqual((pref.mode, pref.dpdfnet_cuda), (cb.CPU, True))
        restored = self.dialog([NVIDIA, RADEON])
        self.choose(restored, cb.CUDA)
        self.assertTrue(restored.dpdfnet_cuda_check.isVisible())
        self.assertTrue(restored.dpdfnet_cuda_check.isChecked())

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

    def test_restart_action_matches_pending_changes_and_discloses_shared_save(self):
        self.addCleanup(ui_i18n.set_language, ui_i18n.language)
        ui_i18n.set_language("ko_KR")
        dialog = self.dialog([NVIDIA])
        self.assertEqual(dialog.windowTitle(), ui_i18n.tr("GPU・CPU 設定"))
        self.assertEqual(dialog.save_button.text(), "저장")
        for control in (dialog.dpdfnet_cuda_check, dialog.fp32_check):
            control.click()
            self.assertEqual(dialog.save_button.text(), "저장 후 재시작")
            self.assertIn("다른 탭", dialog.save_button.toolTip())
            control.click()
            self.assertEqual(dialog.save_button.text(), "저장")
        self.choose(dialog, cb.CPU)
        with patch.object(compute_dialog, "AppMessageDialog") as prompt:
            prompt.return_value.exec.return_value = QDialog.Rejected
            dialog.accept()
        self.assertIn("다른 탭", ui_i18n.tr(prompt.call_args.args[1]))
        self.assertEqual(ui_i18n.tr(prompt.call_args.kwargs["confirm_text"]), "재시작")
        self.assertFalse(dialog.restart_requested)
        self.assertFalse((self.data / cb.PREFERENCE_FILE).exists())
        dialog.reject()

    def test_confirmed_change_is_saved_and_requests_a_restart(self):
        dialog = self.dialog([INTEL, RADEON])
        self.choose(dialog, cb.WINDOWS_ML)
        dialog.gpu_combo.setCurrentIndex(1)
        with self.confirm(True):
            dialog.accept()
        self.assertTrue(dialog.restart_requested)
        self.assertEqual(cb.load_preference(self.data),
                         cb.Preference(cb.WINDOWS_ML, {"name": RADEON.name, "ordinal": 0}, False))

    def test_saved_choice_is_shown_again(self):
        cb.save_preference(self.data, cb.Preference(cb.WINDOWS_ML, {"name": RADEON.name, "ordinal": 0}, True))
        dialog = self.dialog([INTEL, RADEON])
        self.assertEqual(dialog.value(), cb.load_preference(self.data))
        self.assertEqual(dialog.gpu_combo.currentText(), RADEON.name)

    def test_missing_saved_gpu_is_not_rewritten_to_automatic(self):
        original = cb.Preference(cb.WINDOWS_ML, {'name': RADEON.name, 'ordinal': 0}, False)
        cb.save_preference(self.data, original)
        dialog = self.dialog([INTEL])
        self.assertEqual(dialog.value(), original)
        self.assertFalse(dialog.gpu_combo.model().item(dialog.gpu_combo.currentIndex()).isEnabled())

    def test_mode_switch_resets_a_gpu_the_new_mode_cannot_use(self):
        dialog = self.dialog([RADEON, NVIDIA])
        self.choose(dialog, cb.WINDOWS_ML)
        self.assertEqual(dialog.value().gpu, {"name": RADEON.name, "ordinal": 0})
        self.choose(dialog, cb.CUDA)
        self.assertEqual(dialog.gpu_combo.currentIndex(), 0)
        self.assertIsNone(dialog.value().gpu)
        self.assertNotIn('使用不可', [dialog.gpu_combo.itemText(i) for i in range(dialog.gpu_combo.count())][-1])
        dialog.gpu_combo.setCurrentIndex(1)
        self.choose(dialog, cb.AUTO)
        self.assertEqual(dialog.value().gpu, {"name": NVIDIA.name, "ordinal": 0})
        self.choose(dialog, cb.WINDOWS_ML)
        self.assertEqual(dialog.value().gpu, {"name": RADEON.name, "ordinal": 0})

    def test_amd_selection_has_no_download_or_install_action(self):
        with patch.object(compute_dialog, "AppMessageDialog") as prompt:
            dialog = self.dialog([INTEL, RADEON])
            for mode in (cb.AUTO, cb.WINDOWS_ML):
                with self.subTest(mode=mode):
                    self.choose(dialog, mode)
                    dialog.gpu_combo.setCurrentIndex(dialog.gpu_combo.findText(RADEON.name))
                    self.assertEqual(dialog.value().gpu, {"name": RADEON.name, "ordinal": 0})
                    self.assertIn("AMD MIGraphX", dialog.hint.text())
                    self.assertTrue(dialog.save_button.isEnabled())
                    actions = [w.text() for w in dialog.findChildren(QPushButton) if w.isVisible()]
                    self.assertCountEqual(actions, [ui_i18n.tr(compute_dialog.SAVE_RESTART), ui_i18n.tr("キャンセル"),
                                                    dialog.cache_panel.action.text()])
            prompt.assert_not_called()
        dialog.reject()
        self.assertFalse((self.data / cb.PREFERENCE_FILE).exists())

    def test_every_new_text_is_translated(self):
        self.addCleanup(ui_i18n.set_language, "ja_JP")
        sources = [text for _, text in compute_dialog.MODE_LABELS if text != "CPU"]
        sources += [compute_dialog.RESTART_TITLE, compute_dialog.RESTART_MESSAGE, "GPU・CPU 設定",
                    compute_dialog.SAVE_RESTART, "再起動",
                    "処理方式", "使用するGPU", "FP32を強制", "変更", "変更は再起動後に適用されます。",
                    entry.COMPUTE_FALLBACK_MESSAGE, compute_dialog.CPU_RECOVERY, compute_dialog.WINML_RECOVERY,
                    cb.UNSUPPORTED_WINML, cb.UNAVAILABLE, compute_dialog.AUTO_HINT, compute_dialog.NO_CUDA_HINT, compute_dialog.WINML_HINT,
                    '処理デバイスエラー', '使用不可', 'アルゴリズムを選択',
                    'AI入力ノイズ除去にCUDAを使用',
                    'リアルタイム変換とファイル変換に適用されます。CUDAが使えない場合はCPUを使用します。',
                    'CUDAでAI入力ノイズ除去を実行できないため、CPUに切り替えました。',
                    '音声モデルを準備しています', 'HuBERTを準備しています', 'RMVPEを準備しています']
        for language in ui_i18n.SUPPORTED_LANGUAGES:
            if language == "ja_JP":
                continue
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

    def test_windows_ml_failure_suggests_a_vendor_driver_without_silent_cpu_switch(self):
        pref = cb.Preference(cb.WINDOWS_ML, {"name": INTEL.name, "ordinal": 0}, False)
        cb.save_preference(self.data, pref)
        with patch.dict(os.environ, {cb.ENV_BACKEND: cb.WINDOWS_ML}), \
             patch.object(compute_dialog.QApplication, "activeModalWidget", return_value=None), \
             patch.object(compute_dialog, "AppMessageDialog") as dialog, \
             patch.object(self.window, "restart_for_compute") as restart:
            dialog.return_value.exec.return_value = QDialog.Rejected
            compute_dialog.offer_cpu_recovery(self.window, cb.UNAVAILABLE)
        message = dialog.call_args.args[1]
        self.assertIn(ui_i18n.tr(compute_dialog.CPU_RECOVERY), message)
        self.assertIn(ui_i18n.tr(compute_dialog.WINML_RECOVERY), message)
        self.assertTrue(dialog.call_args.kwargs["confirm"])
        restart.assert_not_called()
        self.assertEqual(cb.load_preference(self.data), pref)

    def test_amd_recovery_uses_the_common_driver_hint_and_hides_native_errors(self):
        gpu = {"name": RADEON.name, "ordinal": 0}
        with patch.dict(os.environ, {cb.ENV_BACKEND: cb.WINDOWS_ML, cb.ENV_GPU: json.dumps(gpu)}), \
             patch.object(cb, "enumerate_adapters", return_value=[NVIDIA, RADEON]), \
             patch.object(compute_dialog.QApplication, "activeModalWidget", return_value=None), \
             patch.object(compute_dialog, "AppMessageDialog") as dialog, \
             self.assertLogs(compute_dialog.__name__, level="WARNING"):
            dialog.return_value.exec.return_value = QDialog.Rejected
            compute_dialog.offer_cpu_recovery(self.window, "sensitive path")
        message = dialog.call_args.args[1]
        self.assertIn(ui_i18n.tr(compute_dialog.WINML_RECOVERY), message)
        self.assertIn(ui_i18n.tr(compute_dialog.CPU_RECOVERY), message)
        self.assertNotIn("sensitive path", message)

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

    def test_duplicate_launch_does_not_select_devices(self):
        with patch.object(entry, 'QApplication'), patch.object(entry, 'set_process_identity'), \
                patch.object(entry, 'SingleInstance') as instance, \
                patch.object(entry, 'select_compute_runtime') as select:
            instance.return_value.acquire.return_value = False
            self.assertEqual(entry.main(), 0)
        select.assert_not_called()

    def test_windows_ml_starts_inside_the_existing_runtime(self):
        plan = cb.StartupPlan(cb.DEFAULT_PREFERENCE, cb.WINDOWS_ML, winml_device=0)
        with patch.object(entry.compute_backend, "plan_startup", return_value=plan), \
                patch.object(entry.compute_backend, "relaunch") as launch, \
                patch.object(entry.compute_backend, "apply_environment") as publish:
            self.assertFalse(entry.select_compute_runtime("root"))
        publish.assert_called_once_with(plan)
        launch.assert_not_called()

    def test_unavailable_gpu_allows_cpu_recovery_before_startup(self):
        plan = cb.StartupPlan(cb.DEFAULT_PREFERENCE, cb.WINDOWS_ML, fallback=True)
        with patch.object(entry.compute_backend, "plan_startup", return_value=plan), \
                patch.object(entry.compute_backend, "relaunch") as launch, \
                patch.object(entry.compute_backend, "apply_environment") as publish:
            self.assertTrue(entry.select_compute_runtime("root"))
        publish.assert_called_once_with(plan)
        launch.assert_not_called()

    def test_a_failure_in_the_beta_code_never_blocks_startup(self):
        with patch.object(entry.compute_backend, "plan_startup", side_effect=RuntimeError("broken")), \
                self.assertLogs(level="ERROR"):
            self.assertTrue(entry.select_compute_runtime("root"))

    def test_device_restart_uses_the_same_runtime(self):
        with patch.object(entry.compute_backend, "relaunch") as launch:
            entry.relaunch_for_compute("root")
        launch.assert_called_once_with(Path("root").resolve())

    def lifecycle(self, compute, fallback=False):
        events = []
        with ExitStack() as stack:
            for name in ("set_process_identity", "configure_platform", "set_window_identity", "QFontDatabase", "tune_font"):
                stack.enter_context(patch.object(entry, name))
            stack.enter_context(patch.object(entry, "select_compute_runtime", return_value=fallback))
            messages = stack.enter_context(patch.object(entry, "QMessageBox"))
            messages.question.side_effect = lambda *args: events.append("told") or messages.No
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
        self.assertEqual(self.lifecycle(True), ["window", "lock-released", "compute"])
        self.assertEqual(self.lifecycle(False), ["window", "lock-released", "development"])

    def test_a_fallback_start_tells_the_user_before_the_window(self):
        self.assertEqual(self.lifecycle(False, fallback=True)[:3], ["told", "window", "lock-released"])


class WindowsMLControls(WindowCase):
    environment = {cb.ENV_BACKEND: cb.WINDOWS_ML}

    def test_unsupported_pitch_methods_are_disabled(self):
        window = self.window
        window.show()
        self.app.processEvents()
        self.assertTrue(window.vocoder_check.isVisible())
        self.assertTrue(window.output_noise_check.isVisible())
        self.assertTrue(window.dpdfnet_toggle.isVisible())
        combo = window.algorithm_combo
        for i in range(combo.count()):
            self.assertEqual(combo.model().item(i).isEnabled(), combo.itemText(i) == "rmvpe")

    def test_saved_values_survive_and_require_rmvpe(self):
        window = self.window
        window.algorithm_radios["crepe"].setChecked(True)
        window.vocoder_check.setChecked(True)
        window.output_noise_check.setChecked(True)
        self.assertEqual(window.algorithm_combo.currentText(), "crepe")
        state = window._collect_runtime_state()
        self.assertEqual((state["algorithm"], state["vocoder"], state["output_noise_cancel"]), ("crepe", True, True))
        model = Path(self.tempdir.name) / "m.pth"
        model.touch()
        state.update(model_path=str(model), audio_input="Test mic", audio_output="Test speaker")
        with self.assertRaisesRegex(ValueError, 'RMVPE'):
            RealtimeSettings.from_state(state)
        state['algorithm'] = 'rmvpe'
        settings = RealtimeSettings.from_state(state)
        self.assertEqual((settings.f0method, settings.use_pv, settings.output_noise_reduce), ("rmvpe", True, True))

    def test_file_mode_offers_only_rmvpe_in_windows_ml(self):
        self.window._ensure_file_mode_widgets()
        combo = self.window.file_algorithm_combo
        for i in range(combo.count()):
            self.assertEqual(combo.model().item(i).isEnabled(), combo.itemText(i) == "rmvpe")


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
