import importlib.util
from pathlib import Path
import unittest
import shutil
import tempfile
from unittest.mock import MagicMock, patch

import test_model_settings as fixtures
from PySide6.QtGui import QIcon


ROOT = Path(__file__).resolve().parents[1]


class AppIconTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ModelSettingsUiTests.setUpClass()

    def test_bundled_icon_loads_at_small_and_large_sizes(self):
        icon = QIcon(str(ROOT / "rvc_ui_layout_prototype" / "app_icon.ico"))
        self.assertFalse(icon.isNull())
        for size in (16, 32, 48, 256):
            self.assertFalse(icon.pixmap(size, size).isNull())

    def test_icon_is_self_contained_and_bundled_png_has_transparency(self):
        from PIL import Image
        bundle = ROOT / "rvc_ui_layout_prototype"
        with Image.open(bundle / "app_icon.png") as png:
            self.assertEqual(png.convert("RGBA").getchannel("A").getextrema(), (0, 255))
        with tempfile.TemporaryDirectory() as directory:
            independent_icon = Path(directory) / "icon.ico"
            shutil.copy2(bundle / "app_icon.ico", independent_icon)
            icon = QIcon(str(independent_icon))
            for size in (16, 24, 32, 48, 64, 128, 256):
                self.assertFalse(icon.pixmap(size, size).isNull())

    def _start_with_platform(self, platform):
        spec = importlib.util.spec_from_file_location("icon_test_app", ROOT / "rvc_ui_layout_prototype" / "app.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        application = MagicMock()
        application.platformName.return_value = platform
        application.exec.return_value = 0

        def create_window():
            application.font.return_value.setFamily.assert_called_once_with(module.font_family())
            application.setFont.assert_called_once_with(application.font.return_value)
            application.setWindowIcon.assert_called_once()
            self.assertFalse(application.setWindowIcon.call_args.args[0].isNull())
            return MagicMock()

        with patch.object(module, "QApplication", return_value=application), patch.object(
            module, "MainWindow", side_effect=create_window
        ), patch.object(module, "SingleInstance"), patch.object(module, "TrayController"), patch.object(
            module, "set_window_identity"
        ) as identity:
            self.assertEqual(module.main(), 0)
        return identity

    def test_startup_sets_icon_before_constructing_window(self):
        self._start_with_platform("windows").assert_called_once()

    def test_offscreen_startup_does_not_register_a_synthetic_handle(self):
        self._start_with_platform("offscreen").assert_not_called()

    def test_new_windows_inherit_application_icon(self):
        from PySide6.QtWidgets import QApplication, QWidget
        app = QApplication.instance()
        original = app.windowIcon()
        try:
            icon = QIcon(str(ROOT / "rvc_ui_layout_prototype" / "app_icon.ico"))
            app.setWindowIcon(icon)
            window = QWidget()
            self.assertEqual(window.windowIcon().cacheKey(), icon.cacheKey())
            window.deleteLater()
        finally:
            app.setWindowIcon(original)
