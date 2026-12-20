"""ONNX GPU device selection, with no audio device access."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "rvc_ui_layout_prototype")]

from configs import compute_backend as cb

RADEON = cb.Adapter("AMD Radeon RX", cb.VENDOR_AMD, 8 << 30, False)
NVIDIA = cb.Adapter("NVIDIA GeForce RTX", cb.VENDOR_NVIDIA, 16 << 30, False)
SOFTWARE = cb.Adapter("AMD Radeon RX", cb.VENDOR_AMD, 0, True)
GPU = {"name": RADEON.name, "ordinal": 0}


class WinMLChoice(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "app"
        self.data = self.root.parent / "data"
        self.root.mkdir()
        self.data.mkdir()
        self.marker = self.root / "rvc-build.json"
        self.marker.write_text(json.dumps(dict(version=1, channel="development",
                                               data_root=str(self.data), cache_root=str(self.data.parent / "cache"))),
                               encoding="utf-8-sig")
        self.capi = self.root / "runtime" / "Lib" / "site-packages" / "onnxruntime" / "capi"
        self.capi.mkdir(parents=True)
        info = self.capi.parents[1] / "onnxruntime-1.32.0.dist-info"
        info.mkdir()
        (info / "METADATA").write_text("Name: onnxruntime\nVersion: 1.32.0\n", encoding="utf-8")
        for item in ("onnxruntime.dll", "onnxruntime_pybind11_state.pyd", "onnxruntime_providers_shared.dll"):
            (self.capi / item).touch()
        model = self.root / "assets" / "rmvpe" / "rmvpe.onnx"
        model.parent.mkdir(parents=True)
        model.touch()
        env = patch.dict(os.environ, {"BLACKWHALE_DML_ORT_DEVICE": "0"})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(cb.take_failure)
        cb.save_preference(self.data, cb.Preference(cb.WINDOWS_ML, GPU, True))

    def plan(self, adapters=(SOFTWARE, RADEON)):
        return cb.plan_startup(self.root, self.data, adapters=adapters)

    def test_development_choice_stays_on_unified_runtime(self):
        plan = self.plan()
        self.assertEqual((plan.backend, plan.winml_device, plan.fallback), (cb.WINDOWS_ML, 1, False))
        cb.apply_environment(plan)
        with patch.object(cb, "enumerate_adapters", return_value=[SOFTWARE, RADEON]):
            self.assertEqual(cb.winml_device_id(), 1)
        self.assertEqual(cb.active_backend(), cb.WINDOWS_ML)
        self.assertEqual(cb.load_preference(self.data), cb.Preference(cb.WINDOWS_ML, GPU, True))
        self.assertNotIn(cb.ENV_WINML_DEVICE, cb.launch_environment())
        self.assertNotIn("BLACKWHALE_DML_ORT_DEVICE", os.environ)
        cb.require_algorithm("rmvpe")
        for method in ("crepe", "fcpe", "pm", "harvest"):
            with self.assertRaisesRegex(ValueError, "RMVPE"):
                cb.require_algorithm(method)
        cb.apply_environment(cb.StartupPlan(cb.DEFAULT_PREFERENCE, cb.CPU))
        self.assertNotIn(cb.ENV_WINML_DEVICE, os.environ)

    def test_missing_adapter_or_runtime_blocks_explicit_choice(self):
        self.assertTrue(self.plan([SOFTWARE]).fallback)
        self.assertTrue(self.plan([NVIDIA]).fallback)
        self.marker.unlink()
        self.assertFalse(self.plan().fallback)
        (self.capi / "onnxruntime_pybind11_state.pyd").unlink()
        plan = self.plan()
        self.assertTrue(plan.fallback)
        cb.apply_environment(plan)
        with self.assertRaises(cb.ComputeUnavailableError):
            cb.ensure_available()
        self.assertEqual(cb.load_preference(self.data).mode, cb.WINDOWS_ML)

    def test_missing_or_invalid_ordinal_does_not_select_another_gpu(self):
        for gpu in (None, {"name": RADEON.name}, dict(GPU, ordinal=False), dict(GPU, ordinal=3)):
            cb.save_preference(self.data, cb.Preference(cb.WINDOWS_ML, gpu, False))
            self.assertTrue(self.plan().fallback)

    def test_corrupt_pinned_auto_never_guesses_an_adapter(self):
        for bad in ("unknown", dict(GPU, ordinal=-1), dict(GPU, ordinal=True), {"name": RADEON.name}):
            cb.save_preference(self.data, cb.Preference(cb.AUTO, bad, False))
            self.assertTrue(cb.invalid_auto_gpu(self.data))
            self.assertTrue(self.plan([RADEON, NVIDIA]).fallback)
        cb.save_preference(self.data, cb.DEFAULT_PREFERENCE)
        self.assertFalse(cb.invalid_auto_gpu(self.data))
        self.assertFalse(self.plan([RADEON, NVIDIA]).fallback)

    def test_saved_twin_and_reordered_adapters(self):
        cb.save_preference(self.data, cb.Preference(cb.WINDOWS_ML, dict(GPU, ordinal=1), False))
        cb.apply_environment(self.plan([RADEON, SOFTWARE, RADEON]))
        with patch.object(cb, "enumerate_adapters", return_value=[RADEON, SOFTWARE, RADEON]):
            self.assertEqual(cb.winml_device_id(), 2)
        with patch.object(cb, "enumerate_adapters", return_value=[RADEON, RADEON, SOFTWARE]):
            with self.assertRaises(cb.ComputeUnavailableError):
                cb.winml_device_id()
        self.assertEqual(cb.actual_backend(), "unavailable")

    def test_auto_uses_windows_ml_if_no_nvidia(self):
        cb.save_preference(self.data, cb.DEFAULT_PREFERENCE)
        self.assertEqual(self.plan().backend, cb.WINDOWS_ML)
        self.assertEqual(self.plan([NVIDIA, RADEON]).backend, cb.CUDA)

    def test_config_keeps_fp32_host_and_external_tts_on_cpu(self):
        from configs import config
        from tts_bridge import synthesis_device
        cb.apply_environment(self.plan())
        cls = next(c.cell_contents for c in config.Config.__closure__ if isinstance(c.cell_contents, type))
        with patch.object(cb, "enumerate_adapters", return_value=[SOFTWARE, RADEON]), \
                patch.object(sys, "argv", ["test"]), patch.object(config.torch.cuda, "is_available",
                side_effect=AssertionError("ONNX GPU must not probe CUDA")):
            item = cls()
        self.assertEqual((item.device, item.is_half, item.use_jit, item.cuda_graph),
                         ("cpu", False, False, False))
        self.assertFalse(hasattr(item, "dml"))
        self.assertEqual(cb.actual_backend(), cb.WINDOWS_ML)
        self.assertEqual(synthesis_device(), {"backend": "cpu"})

    def test_cuda_mask_does_not_hide_same_named_windows_ml_adapters(self):
        from PySide6.QtWidgets import QApplication
        import compute_dialog as dialog
        app = QApplication.instance() or QApplication([])
        cb.save_preference(self.data, cb.Preference(cb.WINDOWS_ML, GPU, False))
        with patch.dict(os.environ, {"CUDA_VISIBLE_DEVICES": "0"}), \
                patch.object(dialog, "_cuda_names", return_value=[NVIDIA.name]):
            devices = [SOFTWARE, NVIDIA, NVIDIA, RADEON, RADEON]
            widget = dialog.ComputeDialog(self.root, self.data, adapters=devices)
            self.addCleanup(widget.deleteLater)
            self.assertEqual(widget.gpu_combo.count(), 2)
            self.assertEqual(widget.gpu_combo.itemData(1), dict(GPU, ordinal=1))
            widget.gpu_combo.setCurrentIndex(1)
            cb.save_preference(self.data, widget.value())
            self.assertEqual(self.plan(devices).winml_device, 4)
            app.processEvents()

    def test_explicit_choice_writes_only_after_restart_confirmation(self):
        from PySide6.QtWidgets import QApplication, QDialog
        import compute_dialog as dialog
        app = QApplication.instance() or QApplication([])
        cb.save_preference(self.data, cb.DEFAULT_PREFERENCE)
        with patch.object(dialog, "_cuda_names", return_value=[NVIDIA.name]):
            widget = dialog.ComputeDialog(self.root, self.data, adapters=[SOFTWARE, NVIDIA, NVIDIA, RADEON])
            self.addCleanup(widget.deleteLater)
            widget.mode_combo.setCurrentIndex(widget._mode_index(cb.WINDOWS_ML))
            self.assertEqual(widget.gpu_combo.count(), 1)
            self.assertEqual(widget.gpu_combo.itemText(0), RADEON.name)
            self.assertTrue(widget.fp32_check.isHidden())
            self.assertIn("RMVPE", widget.hint.text())
            self.assertEqual(widget.value(), cb.Preference(cb.WINDOWS_ML, GPU, False))
            with patch.object(dialog.AppMessageDialog, "exec", return_value=QDialog.Rejected):
                widget.accept()
            self.assertEqual(cb.load_preference(self.data), cb.DEFAULT_PREFERENCE)
            with patch.object(dialog.AppMessageDialog, "exec", return_value=QDialog.Accepted):
                widget.accept()
            self.assertTrue(widget.restart_requested)
            self.assertEqual(cb.load_preference(self.data), widget.value())
            app.processEvents()

    def test_windows_ml_uses_the_same_menu_without_a_development_marker(self):
        from PySide6.QtWidgets import QApplication
        from compute_dialog import ComputeDialog, MODE_LABELS
        app = QApplication.instance() or QApplication([])
        self.marker.unlink()
        cb.save_preference(self.data, cb.DEFAULT_PREFERENCE)
        widget = ComputeDialog(self.root, self.data, adapters=[RADEON])
        self.addCleanup(widget.deleteLater)
        self.assertEqual(widget.mode_combo.count(), len(MODE_LABELS))
        self.assertEqual(widget._backend(), cb.WINDOWS_ML)
        self.assertTrue(widget.mode_combo.model().item(widget._mode_index(cb.WINDOWS_ML)).isEnabled())
        app.processEvents()
