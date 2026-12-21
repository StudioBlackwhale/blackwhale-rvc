"""Stable general-tab row centres across languages, themes and window sizes."""
import unittest

from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QFormLayout

import test_model_settings as fixtures
from program_settings import ProgramSettingsDialog
from theme_manager import set_dark
from ui_i18n import set_language


class GeneralSettingsSpacingTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_dark, False)
        self.addCleanup(set_language, 'ja_JP')
        self.app = self.fixture.app
        self.dialog = ProgramSettingsDialog(self.fixture.window)
        self.addCleanup(self.dialog.deleteLater)
        self.dialog.tabs.setCurrentIndex(0)
        self.dialog.show()

    def rect(self, widget):
        page = self.dialog.tabs.widget(0)
        return QRect(widget.mapTo(page, QPoint()), widget.size())

    def test_equal_centres_and_alignment_in_all_languages(self):
        dialog = self.dialog
        controls = (
            ('language_icon', 'language_combo'),
            ('light_radio', 'dark_radio'),
            ('close_exit_radio', 'close_tray_radio'),
            ('startup_realtime_radio', 'startup_file_radio'),
            ('last_check',), ('auto_check',), ('preload_check',), ('tooltips_check',),
            ('compute_summary', 'compute_button'),
        )
        for language_index in range(dialog.language_combo.count()):
            dialog.language_combo.setCurrentIndex(language_index)
            for dark in (False, True):
                set_dark(dark)
                for width, height in ((720, 695), (680, 655)):
                    with self.subTest(language=language_index, dark=dark, width=width):
                        dialog.resize(width, height)
                        for _ in range(3):
                            self.app.processEvents()
                        page = dialog.tabs.widget(0)
                        form = page.layout().itemAt(0).layout()
                        self.assertEqual(form.rowCount(), 9)
                        centres, labels_x, fields_x = [], [], []
                        for n, names in enumerate(controls):
                            label = form.itemAt(n, QFormLayout.LabelRole).widget()
                            field = form.itemAt(n, QFormLayout.FieldRole).widget()
                            label_rect, field_rect = self.rect(label), self.rect(field)
                            self.assertEqual(label_rect.height(), 40)
                            self.assertEqual(field_rect.height(), 40)
                            self.assertEqual(label_rect.center().y(), field_rect.center().y())
                            self.assertGreaterEqual(label.width(), label.fontMetrics().horizontalAdvance(label.text()))
                            self.assertTrue(page.rect().contains(label_rect))
                            self.assertTrue(page.rect().contains(field_rect))
                            centres.append(field_rect.center().y())
                            labels_x.append(label_rect.x())
                            fields_x.append(field_rect.x())
                            for name in names:
                                widget = getattr(dialog, name)
                                rect = self.rect(widget)
                                self.assertLessEqual(abs(rect.center().y() - centres[-1]), 1, name)
                                self.assertTrue(field_rect.contains(rect), name)
                                if name.endswith('_radio'):
                                    self.assertGreaterEqual(rect.width(), widget.sizeHint().width(), name)
                        self.assertEqual([b-a for a,b in zip(centres, centres[1:])], [50]*8)
                        self.assertEqual(len(set(labels_x)), 1)
                        self.assertEqual(len(set(fields_x)), 1)
                        self.assertEqual(len({self.rect(getattr(dialog, name)).x() for name in
                            ('dark_radio', 'close_tray_radio', 'startup_file_radio')}), 1)

    def test_file_startup_preserves_but_disables_realtime_actions(self):
        dialog = self.dialog
        dialog.last_check.setChecked(True)
        dialog.auto_check.setChecked(True)
        dialog.preload_check.setChecked(True)
        dialog.startup_file_radio.setChecked(True)
        for index in range(dialog.language_combo.count()):
            dialog.language_combo.setCurrentIndex(index)
            self.app.processEvents()
            self.assertTrue(dialog.startup_hint.isVisible())
            for field in (dialog.auto_check, dialog.preload_check):
                self.assertFalse(field.isEnabled())
                self.assertTrue(field.isChecked())
            self.assertGreaterEqual(dialog.startup_hint.height(),
                                    dialog.startup_hint.heightForWidth(dialog.startup_hint.width()))
        values = dialog._values()[0]
        self.assertEqual(values['startup_mode'], 'file')
        self.assertTrue(values['auto_start'] and values['preload'])
        dialog.startup_realtime_radio.setChecked(True)
        self.assertFalse(dialog.startup_hint.isVisible())
        self.assertTrue(dialog.preload_check.isEnabled())
        self.assertTrue(dialog.auto_check.isEnabled())
        dialog.last_check.setChecked(False)
        self.assertFalse(dialog.auto_check.isChecked())
        self.assertFalse(dialog.auto_check.isEnabled())

    def test_long_status_preserves_device_button_and_check_alignment(self):
        dialog = self.dialog
        dialog.resize(680, 655)
        for index in range(dialog.language_combo.count()):
            dialog.language_combo.setCurrentIndex(index)
            status = 'AMD MIGraphX / Intel OpenVINO (Beta) - ' + 'not available' * 3
            dialog.compute_summary.setText(status)
            for _ in range(3):
                self.app.processEvents()
            self.assertEqual(dialog.auto_check.mapTo(dialog, QPoint()).x(),
                             dialog.last_check.mapTo(dialog, QPoint()).x())
            self.assertGreaterEqual(dialog.compute_button.width(), dialog.compute_button.sizeHint().width())
            self.assertEqual(dialog.compute_summary.toolTip(), status)
            self.assertIn('…', dialog.compute_summary.text())

    def test_existing_control_sizes_and_preferences_are_preserved(self):
        dialog = self.dialog
        before = dialog._values()
        self.app.processEvents()
        for name in ('last_check', 'auto_check', 'preload_check', 'tooltips_check'):
            self.assertEqual((getattr(dialog, name).width(), getattr(dialog, name).height()), (24,28))
        self.assertEqual(dialog.language_combo.height(), 36)
        self.assertEqual(dialog.compute_button.height(), 40)
        dialog.resize(680, 655)
        self.app.processEvents()
        self.assertEqual(dialog._values(), before)


if __name__ == '__main__':
    unittest.main()
