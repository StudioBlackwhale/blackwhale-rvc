import json
import os
import pathlib
import sys
import tempfile
import unittest


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = pathlib.Path(__file__).resolve().parents[1]
UI_ROOT = ROOT / "rvc_ui_layout_prototype"
for path in (ROOT, UI_ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from PySide6.QtWidgets import QApplication

import main_window


class DpdfNetUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tempdir.name)
        self.paths = {
            "UI_STATE_PATH": root / "ui_state.json",
            "LEGACY_UI_STATE_PATH": root / "legacy_ui_state.json",
            "PRESETS_PATH": root / "presets.json",
            "LEGACY_PRESETS_PATH": root / "legacy_presets.json",
        }
        self.original_paths = {
            name: getattr(main_window, name) for name in self.paths
        }
        for name, path in self.paths.items():
            setattr(main_window, name, path)
        self.paths["PRESETS_PATH"].write_text("[]", encoding="utf-8")
        # No bundled sample here: these tests start from an empty model list.
        import sample_models
        self.original_samples_dir = sample_models.SAMPLES_DIR
        sample_models.SAMPLES_DIR = root / "no-samples"
        self.window = None

    def tearDown(self):
        self._destroy_window()
        for name, path in self.original_paths.items():
            setattr(main_window, name, path)
        import sample_models
        sample_models.SAMPLES_DIR = self.original_samples_dir
        self.tempdir.cleanup()

    def _destroy_window(self):
        if self.window is not None:
            self.window.backend_controller.shutdown()
            self.window.deleteLater()
            self.window = None

    def _create_window(self, state):
        self._destroy_window()
        self.paths["UI_STATE_PATH"].write_text(
            json.dumps(state, ensure_ascii=False), encoding="utf-8"
        )
        self.window = main_window.MainWindow()
        return self.window

    def test_old_state_without_field_defaults_to_real_off(self):
        window = self._create_window(
            {"output_mode": "raw", "input_noise_cancel": True}
        )
        self.assertEqual(window.dpdfnet_toggle.text(), "AI入力ノイズ除去")
        self.assertFalse(window.dpdfnet_toggle.isChecked())
        self.assertEqual(window.dpdfnet_status_label.text(), "オフ")
        self.assertFalse(window._collect_runtime_state()["dpdfnet_enabled"])

    def test_enabled_and_disabled_values_survive_window_recreation(self):
        window = self._create_window({"output_mode": "raw"})
        window.dpdfnet_toggle.setChecked(True)
        saved = json.loads(
            self.paths["UI_STATE_PATH"].read_text(encoding="utf-8")
        )
        self.assertTrue(saved["dpdfnet_enabled"])

        window = self._create_window(saved)
        self.assertTrue(window.dpdfnet_toggle.isChecked())
        window.dpdfnet_toggle.setChecked(False)
        saved = json.loads(
            self.paths["UI_STATE_PATH"].read_text(encoding="utf-8")
        )
        self.assertFalse(saved["dpdfnet_enabled"])

        window = self._create_window(saved)
        self.assertFalse(window.dpdfnet_toggle.isChecked())

    def test_backend_status_controls_toggle_and_failure_returns_to_off(self):
        window = self._create_window(
            {"output_mode": "raw", "dpdfnet_enabled": True}
        )
        window._on_dpdfnet_status_changed("loading")
        self.assertFalse(window.dpdfnet_toggle.isEnabled())
        self.assertEqual(window.dpdfnet_status_label.text(), "読込中")

        window._on_dpdfnet_status_changed("running")
        self.assertTrue(window.dpdfnet_toggle.isEnabled())
        self.assertTrue(window.dpdfnet_toggle.isChecked())
        self.assertEqual(window.dpdfnet_status_label.text(), "動作中")

        window._on_dpdfnet_status_changed("initialization_failed")
        self.assertFalse(window.dpdfnet_toggle.isChecked())
        self.assertIn("初期化失敗", window.dpdfnet_status_label.text())
        saved = json.loads(
            self.paths["UI_STATE_PATH"].read_text(encoding="utf-8")
        )
        self.assertFalse(saved["dpdfnet_enabled"])

    def test_stopped_status_keeps_enabled_toggle_for_next_start(self):
        window = self._create_window(
            {"output_mode": "raw", "dpdfnet_enabled": True}
        )
        window._on_dpdfnet_status_changed("loading")
        window._on_dpdfnet_status_changed("stopped")
        self.assertTrue(window.dpdfnet_toggle.isChecked())
        self.assertTrue(window.dpdfnet_toggle.isEnabled())
        self.assertEqual(
            window.dpdfnet_status_label.text(),
            main_window.DPDFNET_STATUS_TEXT["stopped"],
        )

    def test_metrics_show_rvc_dpdfnet_delay_and_total_separately(self):
        window = self._create_window(
            {"output_mode": "raw", "dpdfnet_enabled": True}
        )
        window._on_dpdfnet_status_changed("running")
        window._on_processing_status_changed("running", "", True)
        window._on_backend_metrics(26, 115, 60, 1790)

        self.assertIn("26", window.footer_inference_label.text())
        self.assertIn("1790", window.footer_delay_label.text())
        self.assertEqual(window.dpdfnet_status_label.text(), "動作中")
        self.assertIn("115", window.dpdfnet_processing_label.text())
        self.assertIn("60", window.dpdfnet_delay_label.text())


if __name__ == "__main__":
    unittest.main()
