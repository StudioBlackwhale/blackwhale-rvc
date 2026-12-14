"""Compact route gain controls preserve the live audio and saved-state contract."""
import json
import os
from pathlib import Path
import unittest

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QEnterEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractSpinBox

import test_model_settings as fixtures
from model_settings import factory_parameters
from theme_manager import set_dark
from ui_i18n import SUPPORTED_LANGUAGES, set_language, tr
from widgets import AnimatedConvertButton, AnimatedModeSwitch, FooterGainSlider, LinkedSliderRow


class FooterGainTests(unittest.TestCase):
    def hover(self, slider, entered):
        # Offscreen has no native pointer routing between overlapping test windows.
        point = QPointF(slider.rect().center())
        event = QEnterEvent(point, point, QPointF(slider.mapToGlobal(point.toPoint()))) if entered else QEvent(QEvent.Leave)
        self.app.sendEvent(slider, event)
        self.app.processEvents()

    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.addCleanup(set_dark, False)
        self.w, self.app = self.fixture.window, self.fixture.app
        self.w.show()
        self.app.processEvents()

    def test_only_routes_move_start_and_metrics_keep_original_geometry(self):
        w = self.w
        for width in (1020, 1180, 1440):
            w.resize(width, 900)
            self.app.processEvents()
            footer = w.footer_frame
            controls = w.footer_control_group
            expected_width = AnimatedConvertButton.WIDTH + 16 + AnimatedModeSwitch.WIDTH
            expected_x = (footer.width() - expected_width) // 2
            expected_y = (footer.height() - AnimatedConvertButton.HEIGHT) // 2
            self.assertEqual((controls.x(), controls.y()), (expected_x, expected_y))
            self.assertEqual(w.footer_action_button.pos(), QPoint(0, 0))
            routes = w.footer_route_group
            self.assertEqual(routes.x(), expected_x + AnimatedConvertButton.WIDTH + 16)
            self.assertEqual(routes.y(), 0)
            self.assertEqual(w.footer_mode_switch.y(), (footer.height() - w.footer_mode_switch.height()) // 2)
            self.assertLessEqual(routes.geometry().bottom(), footer.height())
            self.assertFalse(routes.geometry().intersects(w.footer_metrics_group.geometry()))
            self.assertEqual(w.footer_metrics_group.y(), (footer.height() - w.footer_metrics_group.height()) // 2)
            for index, name in enumerate(('output', 'monitor')):
                slider = getattr(w, 'footer_' + name + '_volume_slider')
                route = getattr(w.footer_mode_switch, name + '_button')
                self.assertIsInstance(slider, FooterGainSlider)
                self.assertFalse(slider.isVisible())
        self.assertFalse(w.footer_route_group.findChildren(QAbstractSpinBox))
        self.assertFalse(w.output_volume_row.isVisible())
        self.assertFalse(w.monitor_volume_row.isVisible())
        self.assertFalse(w.input_volume_row.isVisible())

    def test_live_output_gain_and_mute_do_not_touch_routes_or_monitor(self):
        w = self.w
        w.footer_mode_switch.set_mode('both')
        w.backend_controller.is_running = True
        before = w.monitor_volume_spin.value()
        slider = w.footer_output_volume_slider
        for value, muted, gain in ((-12, False, -12), (-31, True, -12), (8, False, 8)):
            w.backend_controller.update.reset_mock()
            slider.setValue(value)
            self.assertEqual(w.backend_controller.update.call_count, 1)
            state = w.backend_controller.update.call_args.args[0]
            self.assertEqual(state['output_muted'], muted)
            self.assertEqual(state['output_gain_db'], gain)
            self.assertEqual(w.monitor_volume_spin.value(), before)
            self.assertEqual(w.footer_mode_switch.currentMode(), 'both')
        self.assertTrue(w.backend_controller.is_running)

    def test_monitor_gain_and_mute_are_independent(self):
        w = self.w
        w.audio_monitor_combo.setCurrentIndex(0)
        w._sync_runtime_state()
        slider = w.footer_monitor_volume_slider
        self.assertTrue(slider.isEnabled())
        slider.setValue(-9)
        self.assertEqual(w.monitor_volume_spin.value(), -9)
        self.assertEqual(w.output_volume_spin.value(), 0)
        slider.setValue(-31)
        self.assertTrue(w.runtime_state['monitor_muted'])
        self.assertFalse(w.runtime_state['output_muted'])
        self.assertEqual(w.monitor_volume_spin.value(), -9)

    def test_shared_device_restriction_and_mini_mutes_stay_in_sync(self):
        w = self.w
        w.output_volume_spin.setValue(7)
        self.assertEqual(w.footer_output_volume_slider.value(), 7)
        w.output_mute_button.setChecked(True)
        self.assertEqual(w.footer_output_volume_slider.value(), -31)
        w.output_mute_button.setChecked(False)
        self.assertEqual(w.footer_output_volume_slider.value(), 7)
        # Both selectors resolve to the same endpoint, preserving the existing restriction.
        data = dict(index=42, name='shared', hostapi_name='WASAPI')
        w.audio_output_combo.addItem('shared', data)
        w.audio_monitor_combo.addItem('shared', data)
        w.audio_output_combo.setCurrentIndex(w.audio_output_combo.count() - 1)
        w.audio_monitor_combo.setCurrentIndex(w.audio_monitor_combo.count() - 1)
        w._sync_runtime_state()
        self.assertFalse(w.footer_monitor_volume_slider.isEnabled())
        self.assertTrue(w.footer_monitor_volume_slider.toolTip())

    def test_gain_persistence_and_model_switch_do_not_save_runtime_mutes(self):
        w = self.w
        w.footer_output_volume_slider.setValue(6)
        w.footer_monitor_volume_slider.setValue(-5)
        w.footer_output_volume_slider.setValue(-31)
        w._save_ui_state()
        saved = json.loads(fixtures.main_window.UI_STATE_PATH.read_text(encoding='utf-8'))
        self.assertEqual(saved['output_gain_db'], 6)
        self.assertNotIn('output_muted', saved)
        self.assertNotIn('出力音量', saved['parameters'])
        self.assertNotIn('モニタ音量', saved['parameters'])
        w.select_preset('b')
        self.assertEqual(w.footer_output_volume_slider.value(), -31)
        reopened = self.fixture.create_window()
        self.assertEqual(reopened.footer_output_volume_slider.value(), 6)
        self.assertEqual(reopened.footer_monitor_volume_slider.value(), -5)

    def test_audio_order_and_noise_gate_range_keep_model_ownership(self):
        w = self.w
        order = [w.audio_input_combo, w.audio_output_combo, w.audio_monitor_combo,
                 w.noise_gate_row, w.audio_noise_controls]
        y = lambda item: item.mapTo(w.audio_card_frame, QPoint()).y()
        for upper, lower in zip(order, order[1:]):
            self.assertLessEqual(y(upper) + upper.height(), y(lower))
        gate = w.noise_gate_row
        self.assertEqual((gate.minimum, gate.maximum), (-60, 0))
        gate.set_value(-80)
        self.assertEqual(gate.value_box.value(), -60)
        gate.value_box.setValue(-45)
        self.assertEqual(w._collect_runtime_state()['parameters']['ノイズゲート'], -45)
        self.assertEqual(factory_parameters()['ノイズゲート'], -60)
        self.assertIn(gate, w._model_slider_rows())
        self.assertFalse(any(row.title == 'ノイズゲート' for row in w.general_card_frame.findChildren(LinkedSliderRow)))

    def test_noise_controls_and_metrics_are_still_live_and_visible(self):
        w = self.w
        w.output_noise_check.setChecked(True)
        self.assertTrue(w.runtime_state['output_noise_cancel'])
        w._on_dpdfnet_status_changed('running')
        w._on_backend_metrics(90, 12, 10, 100)
        self.app.processEvents()
        for item in (w.dpdfnet_toggle, w.output_noise_check, w.dpdfnet_processing_label, w.dpdfnet_delay_label):
            self.assertTrue(item.isVisible())
            self.assertTrue(w.audio_card_frame.isAncestorOf(item))
        self.assertIn('12', w.dpdfnet_processing_label.text())
        self.assertIn('10', w.dpdfnet_delay_label.text())

    def test_file_mode_hides_routes_and_return_restores_gain(self):
        w = self.w
        w.footer_output_volume_slider.setValue(-4)
        self.assertTrue(w.enter_file_mode())
        self.app.processEvents()
        self.assertFalse(w.footer_route_group.isVisible())
        self.assertFalse(w.footer_output_volume_slider.isEnabled())
        self.assertTrue(w.leave_file_mode())
        self.app.processEvents()
        self.assertTrue(w.footer_route_group.isVisible())
        self.assertTrue(w.footer_output_volume_slider.isEnabled())
        self.assertEqual(w.footer_output_volume_slider.value(), -4)

    def test_hover_click_drag_and_keyboard_keep_fixed_hit_geometry(self):
        slider = self.w.footer_output_volume_slider
        original = slider.geometry()
        self.hover(slider, False)
        self.assertEqual(slider._track_rect().height(), 2)
        self.hover(slider, True)
        self.assertEqual(slider._track_rect().height(), 2)
        QTest.mouseClick(slider, Qt.LeftButton, pos=QPoint(4, slider.height() // 2))
        self.assertTrue(self.w.runtime_state['output_muted'])
        QTest.keyClick(slider, Qt.Key_Right)
        self.assertFalse(self.w.runtime_state['output_muted'])
        self.assertEqual(slider.value(), -30)
        QTest.mousePress(slider, Qt.LeftButton, pos=QPoint(20, 9))
        QTest.mouseMove(slider, QPoint(slider.width() - 4, 9))
        QTest.mouseRelease(slider, Qt.LeftButton, pos=QPoint(slider.width() - 4, 9))
        self.assertEqual(slider.value(), 30)
        self.hover(slider, False)
        self.assertEqual(slider._track_rect().height(), 2)
        self.assertEqual(slider.geometry(), original)

    def test_all_languages_and_themes_fit_and_capture(self):
        w = self.w
        output = Path(os.environ['TEMP']).parent / 'footer-volume-previews'
        output.mkdir(exist_ok=True)
        w.resize(1020, 900)
        w._on_dpdfnet_status_changed('running')
        w._on_backend_metrics(90, 12, 10, 100)
        for index, language in enumerate(SUPPORTED_LANGUAGES):
            w.language_combo.setCurrentIndex(index)
            self.app.processEvents()
            self.assertEqual(w.footer_output_volume_slider.accessibleName(), tr('出力音量'))
            self.assertTrue(w.footer_output_volume_slider.toolTip().startswith(tr('出力音量') + ':'))
            for item in (w.audio_host_combo, w.refresh_devices_button, w.dpdfnet_toggle,
                         w.output_noise_check, w.dpdfnet_status_group):
                position = item.mapTo(w.audio_card_frame, QPoint())
                self.assertGreaterEqual(position.x(), 0)
                self.assertLessEqual(position.x() + item.width(), w.audio_card_frame.width())
                self.assertLessEqual(position.y() + item.height(), w.audio_card_frame.height())
            self.assertGreater(w.output_noise_check.y(), w.dpdfnet_toggle.geometry().bottom())
            for dark in (False, True):
                set_dark(dark)
                self.hover(w.footer_output_volume_slider, False)
                self.hover(w.footer_monitor_volume_slider, False)
                self.app.processEvents()
                if language in ('ko_KR', 'en_US', 'ja_JP'):
                    w.grab().save(str(output / (language + ('-dark' if dark else '-light') + '.png')))
                    self.hover(w.footer_output_volume_slider, True)
                    self.app.processEvents()
                    w.footer_frame.grab().save(str(output / (language + ('-dark' if dark else '-light') + '-hover.png')))


if __name__ == '__main__':
    unittest.main()
