"""Small work areas and long names in the settings dialogs (offscreen)."""
from pathlib import Path
import unittest
from unittest.mock import patch

import test_model_settings as fixtures

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import QLabel, QPushButton, QScrollArea

import compute_dialog
from configs import compute_backend as cb
from hotkey_dialog import HotkeyDialog
from program_settings import ProgramSettingsDialog
import ui_i18n


class SettingsWorkAreaTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(ui_i18n.set_language, ui_i18n.language)
        self.app = self.fixture.app

    def settle(self):
        for _ in range(4):
            self.app.processEvents()

    def test_audio_settings_fit_narrow_work_area(self):
        for code in ui_i18n.SUPPORTED_LANGUAGES:
            ui_i18n.set_language(code)
            dlg = ProgramSettingsDialog(self.fixture.window)
            self.addCleanup(dlg.deleteLater)
            dlg.tabs.setCurrentIndex(1)
            dlg.show()
            self.settle()
            dlg._fit_work_area(QRect(0, 0, 400, 400))
            self.settle()
            page = dlg.tabs.currentWidget()
            self.assertIsInstance(page, QScrollArea)
            self.assertEqual(page.horizontalScrollBar().maximum(), 0, code)
            for option in (dlg.sample_model_rate_radio, dlg.sample_device_rate_radio):
                self.assertGreaterEqual(option.width(), option.sizeHint().width(), code)
            page.ensureWidgetVisible(dlg.monitor_delay_spin)
            self.settle()
            for field in (dlg.monitor_delay_spin, dlg.monitor_delay_slider):
                pos = field.mapTo(page.viewport(), QPoint())
                self.assertTrue(page.viewport().rect().contains(QRect(pos, field.size())), code)
            dlg.hide()

    def test_short_work_area_preserves_tabs_and_footer(self):
        dialog = ProgramSettingsDialog(self.fixture.window)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.settle()
        dialog.tabs.setCurrentIndex(2)
        original = dialog._values()
        shortcuts = dialog.tabs.widget(3)
        # Coordinates on a monitor to the left of the primary, minus its taskbar.
        bounds = QRect(-1093, 0, 1093, 566)
        dialog._fit_work_area(bounds)
        self.settle()
        self.assertEqual(dialog.tabs.currentIndex(), 2)
        self.assertIs(dialog.tabs.widget(3), shortcuts)
        self.assertEqual(dialog._values(), original)
        buttons = [button for button in dialog.findChildren(QPushButton)
                   if button.parentWidget() is dialog and button.isVisible()]
        self.assertEqual(len(buttons), 2)
        for index in (0, 1, 2, 3, 4, 5):
            dialog.tabs.setCurrentIndex(index)
            self.settle()
            scroll = dialog.tabs.currentWidget()
            self.assertIsInstance(scroll, QScrollArea)
            self.assertFalse(scroll.horizontalScrollBar().isVisible())
            self.assertTrue(bounds.contains(dialog.frameGeometry()), (index, bounds, dialog.geometry(), dialog.frameGeometry()))
            for button in buttons:
                self.assertTrue(bounds.contains(QRect(button.mapToGlobal(QPoint()), button.size())))
            if index in (0, 5):
                target = dialog.compute_button if index == 0 else dialog.licenses_browser
                self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
                scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())
                self.settle()
                self.assertTrue(scroll.viewport().rect().contains(
                    target.mapTo(scroll.viewport(), target.rect().bottomRight())))
        dialog._fit_work_area(QRect(0, 0, 1200, 900))
        dialog.resize(720, 695)
        self.settle()
        self.assertEqual(dialog.height(), 695)
        self.assertEqual(dialog._values(), original)

    def test_selected_gpu_preserves_the_model_number(self):
        ui_i18n.set_language('pt_BR')
        adapter = cb.Adapter('NVIDIA GeForce RTX 4080 SUPER', cb.VENDOR_NVIDIA, 16 << 30, False)
        root = Path(self.fixture.tempdir.name)
        with patch.object(compute_dialog.OnnxCachePanel, '_start'):
            dialog = compute_dialog.ComputeDialog(root, root, adapters=[adapter])
            self.addCleanup(dialog.deleteLater)
            dialog.show()
            dialog.mode_combo.setCurrentIndex(dialog._mode_index(cb.CUDA))
            dialog.gpu_combo.setCurrentIndex(1)
            dialog.resize(520, dialog.height())
            self.settle()
            box = dialog.gpu_combo
            self.assertEqual(box.currentText(), adapter.name)
            self.assertGreaterEqual(box.width() - 46, box.fontMetrics().horizontalAdvance(adapter.name))
            self.assertIn(adapter.name, box.toolTip())
            self.assertEqual(box.itemData(1, Qt.ToolTipRole), adapter.name)
            box.setCurrentIndex(0)
            self.assertNotIn(adapter.name, box.toolTip())

    def test_long_hotkey_model_keeps_both_ends_and_full_tooltip(self):
        name = 'Model_' + 'voice_' * 15 + 'take_12'
        dialog = HotkeyDialog({'name': name}, lambda _key: None, parent=self.fixture.window)
        self.addCleanup(dialog.deleteLater)
        dialog.resize(480, 270)
        dialog.show()
        self.settle()
        label = next(item for item in dialog.findChildren(QLabel) if item.property('plainTextName'))
        self.assertEqual(label.toolTip(), name)
        self.assertEqual(label.accessibleName(), name)
        self.assertTrue(label.text().startswith('Model_') and label.text().endswith('take_12'))
        self.assertIn('…', label.text())
        self.assertLessEqual(label.fontMetrics().horizontalAdvance(label.text()), label.width())
        dialog.resize(1100, 270)
        self.settle()
        self.assertEqual(label.text(), name)
