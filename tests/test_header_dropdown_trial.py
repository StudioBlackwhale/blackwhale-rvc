import os
from pathlib import Path
import unittest

from PySide6.QtCore import QPoint, QSignalBlocker
from PySide6.QtWidgets import QStyle, QStyleOptionComboBox
import test_model_settings as fixtures
from theme_manager import set_dark
from ui_i18n import set_language


class HeaderTrialTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.addCleanup(set_dark, False)
        self.w, self.app = self.fixture.window, self.fixture.app
        self.w.show()
        self.w.resize(1020, 820)
        self.app.processEvents()

    def test_driver_fits_names_refresh_follows_title_and_capture(self):
        w = self.w
        combo = w.audio_host_combo
        with QSignalBlocker(combo):
            combo.clear()
            combo.addItems(['MME', 'Windows DirectSound', 'ASIO', 'Windows WASAPI'])
            combo.setCurrentIndex(1)
        w.update_responsive_layout(w.width(), w.height())
        folder = Path(os.environ['TEMP']).parent / 'previews'
        folder.mkdir(exist_ok=True)
        for language in (0, 1, 2):
            w.language_combo.setCurrentIndex(language)
            self.app.processEvents()
            title = w.audio_header.layout().itemAt(0).widget()
            refresh = w.refresh_devices_button
            self.assertGreaterEqual(refresh.x(), title.x() + title.width())
            self.assertLessEqual(refresh.x() - title.x() - title.width(), 12)
            self.assertLess(refresh.geometry().right(), combo.x())
            self.assertEqual(combo.x() + combo.width(), w.audio_header.width())
            text_width = max(combo.fontMetrics().horizontalAdvance(combo.itemText(i)) for i in range(combo.count()))
            option = QStyleOptionComboBox()
            combo.initStyleOption(option)
            text_rect = combo.style().subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, combo)
            self.assertGreaterEqual(text_rect.width(), text_width)
            self.assertLessEqual(text_rect.width(), text_width + 2)
            for dark in (False, True):
                set_dark(dark)
                self.app.processEvents()
                w.grab().save(str(folder / ('%d-%s.png' % (language, 'dark' if dark else 'light'))))

    def test_host_refresh_fits_longer_names(self):
        from unittest.mock import patch
        from ui_i18n import SUPPORTED_LANGUAGES
        w = self.w
        combo = w.audio_host_combo
        for language in range(len(SUPPORTED_LANGUAGES)):
            w.on_language_changed(language, persist=False)
            for names in (['MME'], ['MME', 'Windows DirectSound', 'ASIO']):
                hosts = [dict(index=i, name=name) for i, name in enumerate(names)]
                with patch.object(w, '_load_audio_device_data', return_value=(hosts, [])):
                    w.refresh_monitor_devices()
                self.app.processEvents()
                option = QStyleOptionComboBox()
                combo.initStyleOption(option)
                field = combo.style().subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, combo)
                self.assertGreaterEqual(field.width(), max(combo.fontMetrics().horizontalAdvance(n) for n in names))
                self.assertEqual(combo.geometry().right() + 1, w.audio_header.width())

    def test_chevrons_follow_both_compact_and_normal_heights(self):
        for combo in (self.w.audio_host_combo, self.w.algorithm_combo, self.w.audio_input_combo):
            arrow = combo._arrow_label
            self.assertEqual(arrow.height(), combo.height())
            self.assertEqual(arrow.geometry().center().y(), combo.rect().center().y())
            self.assertTrue(combo.rect().contains(arrow.geometry()))

    def test_algorithm_is_in_general_header_and_old_choices_are_hidden(self):
        w = self.w
        header = w.general_card_frame.layout().itemAt(0).layout()
        self.assertIs(header.itemAt(header.count() - 1).widget(), w.algorithm_combo)
        self.assertTrue(w.algorithm_combo.isVisible())
        self.assertEqual(w.algorithm_combo.height(), 28)
        self.assertEqual([w.algorithm_combo.itemText(i) for i in range(w.algorithm_combo.count())],
                         list(w.algorithm_radios))
        self.assertTrue(all(not item.isVisible() for item in w.algorithm_radios.values()))

    def test_algorithm_uses_one_existing_update_and_harvest_process_rule(self):
        w = self.w
        controller = w.backend_controller
        controller.is_running = True
        for name in ('harvest', 'rmvpe', 'fcpe', 'pm', 'crepe'):
            controller.reset_mock()
            w.algorithm_combo.setCurrentText(name)
            self.assertEqual(w._selected_algorithm(), name)
            self.assertEqual(w._collect_runtime_state()['algorithm'], name)
            self.assertEqual(controller.update.call_count, 1)
            controller.start.assert_not_called()
            controller.stop.assert_not_called()
            controller.preload.assert_not_called()
            process = next(row for row in w._model_slider_rows() if row.title == 'プロセス数')
            self.assertEqual(process.isEnabled(), name == 'harvest')

    def test_saved_models_restore_dropdown_without_extra_save_updates(self):
        w = self.w
        for model, algorithm in (('a', 'harvest'), ('b', 'fcpe')):
            w.select_preset(model)
            w.algorithm_combo.setCurrentText(algorithm)
            w.backend_controller.reset_mock()
            w.save_settings_button.click()
            w.backend_controller.update.assert_not_called()
        w.select_preset('a')
        self.assertEqual(w.algorithm_combo.currentText(), 'harvest')
        w.select_preset('b')
        self.assertEqual(w.algorithm_combo.currentText(), 'fcpe')
        w._save_ui_state()
        other = self.fixture.create_window()
        self.assertEqual(other.algorithm_combo.currentText(), 'fcpe')

    def test_file_mode_roundtrip_keeps_realtime_algorithm(self):
        self.w.algorithm_combo.setCurrentText('harvest')
        self.assertTrue(self.w.enter_file_mode())
        self.assertFalse(self.w.algorithm_combo.isVisible())
        self.assertTrue(self.w.leave_file_mode())
        self.assertTrue(self.w.algorithm_combo.isVisible())
        self.assertEqual(self.w.algorithm_combo.currentText(), 'harvest')
