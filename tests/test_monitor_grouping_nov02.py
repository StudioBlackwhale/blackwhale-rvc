import os
from pathlib import Path
import unittest
from PySide6.QtCore import QPoint, Qt
import test_model_settings as fixtures
from program_settings import ProgramSettingsDialog
from ui_i18n import set_language


class MonitorGroupingTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass(); self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.w, self.app = self.fixture.window, self.fixture.app
        self.w.audio_host_apis = [dict(name='MME', index=0), dict(name='Windows WASAPI', index=1)]
        self.w.audio_devices = [
            dict(name='Speaker', index=9, hostapi=1, max_output_channels=2),
            dict(name='Headphones', index=5, hostapi=0, max_output_channels=2),
            dict(name='Speaker', index=3, hostapi=0, max_output_channels=2),
            dict(name='Microphone', index=4, hostapi=0, max_output_channels=0),
            dict(name='', index=6, hostapi=0, max_output_channels=2),
            dict(name='Unknown API', index=7, hostapi=99, max_output_channels=2),
        ]

    def labels(self):
        c = self.w.audio_monitor_combo
        return [c.itemText(i) for i in range(1, c.count())]

    def test_name_then_api_sort_stays_stable_after_enumeration_changes(self):
        desired = dict(name='Speaker', index=9, hostapi_name='Windows WASAPI')
        self.w._populate_monitor_devices(desired)
        expected = ['Headphones [MME]', 'Speaker [MME]', 'Speaker [WASAPI]']
        self.assertEqual(self.labels(), expected)
        self.w.audio_devices.reverse()
        for item in self.w.audio_devices:
            item['index'] += 100
        self.w._populate_monitor_devices()
        self.assertEqual(self.labels(), expected)
        self.assertEqual(self.w.audio_monitor_combo.currentData()['index'], 109)
        self.assertEqual(self.w._collect_runtime_state()['audio_monitor_host'], 'Windows WASAPI')
        self.assertEqual(self.w.audio_monitor_combo.itemData(3, Qt.ToolTipRole), 'Speaker [Windows WASAPI]')

    def test_duplicate_name_and_api_entries_have_distinct_labels(self):
        self.w.audio_devices.append(dict(name='Speaker', index=10, hostapi=1, max_output_channels=2))
        self.w._populate_monitor_devices(dict(name='Speaker', index=10, hostapi_name='Windows WASAPI'))
        self.assertIn('Speaker [WASAPI] [#9]', self.labels())
        self.assertIn('Speaker [WASAPI] [#10]', self.labels())
        self.assertEqual(self.w.audio_monitor_combo.currentData()['index'], 10)

    def test_monitor_has_same_full_width_as_output_after_resize(self):
        self.w._populate_monitor_devices(dict(name='Speaker', index=9, hostapi_name='Windows WASAPI'))
        self.w.show(); self.app.processEvents()
        for width in (1000, 1400, 1100):
            self.w.resize(width, 850); self.app.processEvents()
            self.assertEqual(self.w.audio_monitor_combo.width(), self.w.audio_output_combo.width())
        self.assertFalse(hasattr(self.w, 'audio_monitor_host_combo'))
        output = Path(os.environ['TEMP']).parent/'monitor-grouping-previews'
        output.mkdir(exist_ok=True)
        self.w.grab().save(str(output/'main.png'))

    def test_startup_options_are_adjacent_before_preload_in_all_languages(self):
        dialog = ProgramSettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        dialog.show(); self.app.processEvents()
        initial = tuple(c.isChecked() for c in (dialog.last_check, dialog.auto_check, dialog.preload_check))
        for index in range(dialog.language_combo.count()):
            dialog.language_combo.setCurrentIndex(index); self.app.processEvents()
            y = lambda widget: widget.mapTo(dialog, QPoint()).y()
            self.assertLess(y(dialog.last_check), y(dialog.auto_check))
            self.assertLess(y(dialog.auto_check), y(dialog.preload_check))
            self.assertTrue(dialog.tabs.widget(1).isAncestorOf(dialog.exclusive_check))
            self.assertEqual(initial, tuple(c.isChecked() for c in (dialog.last_check, dialog.auto_check, dialog.preload_check)))
        set_language('ko_KR'); self.app.processEvents()
        output = Path(os.environ['TEMP']).parent/'monitor-grouping-previews'
        output.mkdir(exist_ok=True)
        dialog.grab().save(str(output/'general.png'))
