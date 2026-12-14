import unittest

from PySide6.QtWidgets import QLabel
from model_management import model_thumbnail
from program_settings import ProgramSettingsDialog
from theme_manager import set_dark
import test_model_settings as fixtures


class SettingsSmallFixTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.w = self.fixture.window
        self.dialog = ProgramSettingsDialog(self.w)
        self.addCleanup(self.dialog.deleteLater)

    def test_wasapi_tooltip_remains_but_static_notice_is_removed(self):
        self.assertFalse(hasattr(self.dialog, 'wasapi_hint'))
        tooltip = self.dialog.exclusive_check.toolTip()
        self.assertTrue(tooltip)
        self.assertEqual(tooltip, self.dialog.wasapi_label.toolTip())
        self.assertFalse(any(label.text() == tooltip for label in self.dialog.findChildren(QLabel)))

    def test_missing_and_cleared_images_use_existing_rounded_placeholder(self):
        for dark in (False, True):
            set_dark(dark)
            for path in ('', str(self.fixture.root / 'missing.png')):
                with self.subTest(dark=dark, path=path):
                    icon = model_thumbnail(path)
                    self.assertFalse(icon.isNull())
                    image = icon.pixmap(32, 32).toImage()
                    self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
                    self.assertGreater(image.pixelColor(16, 16).alpha(), 0)
            panel = self.dialog.model_panel
            panel.drafts[0].pop('icon_path', None)
            panel.refresh()
            image = panel.table.item(0, 0).icon().pixmap(32, 32).toImage()
            self.assertEqual(image, model_thumbnail('').pixmap(32, 32).toImage())
        self.assertEqual(self.dialog.model_panel.changes(), {})
