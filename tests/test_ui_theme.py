import unittest

import test_model_settings as fixtures
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QCursor, QEnterEvent, QMouseEvent
from PySide6.QtWidgets import QPushButton
import design_tokens as colors
from ui_i18n import set_language
from widgets import AnimatedConvertButton, ModelPresetDialog


class UiThemeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, "ja_JP")
        self.window = self.fixture.window
        self.app = self.fixture.app
        self.window.show()
        self.app.processEvents()

    def color_at(self, widget, x=10, y=None):
        image = widget.grab().toImage()
        scale = image.devicePixelRatio()
        y = widget.height() // 2 if y is None else y
        return image.pixelColor(round(x * scale), round(y * scale)).name().upper()

    def hover(self, widget, hovered):
        # Qt also checks the offscreen cursor position when building button style options.
        position = widget.rect().center() if hovered else QPoint(-10, -10)
        QCursor.setPos(widget.mapToGlobal(position))
        widget.setAttribute(Qt.WA_UnderMouse, hovered)
        local = QPointF(position)
        global_position = QPointF(widget.mapToGlobal(position))
        event = QEnterEvent(local, QPointF(widget.mapTo(widget.window(), position)), global_position) if hovered else QEvent(QEvent.Leave)
        self.app.sendEvent(widget, event)
        self.app.sendEvent(widget, QMouseEvent(QEvent.MouseMove, local, global_position,
                                             Qt.NoButton, Qt.NoButton, Qt.NoModifier))
        widget.update()
        self.app.processEvents()

    def test_approved_palette_keeps_semantic_colors(self):
        self.assertEqual(colors.PRIMARY, "#202F49")
        self.assertEqual(colors.PRIMARY_LIGHT, "#304565")
        self.assertEqual(colors.PURPLE_DARK, "#E9EDF3")
        self.assertEqual(colors.DANGER, "#F07F68")
        self.assertEqual(colors.SUCCESS, "#22C55E")
        self.assertEqual(AnimatedConvertButton.RUNNING_COLOR, "#EF6B5A")

    def test_white_text_has_high_contrast_on_navy_states(self):
        def luminance(hex_color):
            values = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in values]
            return sum(v * weight for v, weight in zip(linear, (0.2126, 0.7152, 0.0722)))

        for color in (colors.PRIMARY, colors.PRIMARY_LIGHT, colors.PRIMARY_PRESSED):
            self.assertGreaterEqual(1.05 / (luminance(color) + 0.05), 7.0)

    def test_route_buttons_render_on_off_and_hover_independently(self):
        routes = self.window.footer_mode_switch
        for mode in ("raw", "monitor", "both", "off"):
            routes.set_mode(mode)
            for item in (routes.output_button, routes.monitor_button):
                for hovered in (False, True):
                    self.hover(item, hovered)
                    expected = (colors.PRIMARY_LIGHT if hovered else colors.PRIMARY) if item.isChecked() else (
                        colors.FIELD if hovered else colors.WHITE)
                    self.assertEqual(self.color_at(item), expected, (mode, item.text(), hovered))

    def test_convert_idle_hover_and_stop_colors(self):
        item = self.window.footer_action_button
        item._animation.stop()
        for progress, hovered, expected in (
                (0.0, False, colors.PRIMARY), (0.0, True, colors.PRIMARY_LIGHT),
                (1.0, False, AnimatedConvertButton.RUNNING_COLOR)):
            item.setProgress(progress)
            item._hovered = hovered
            self.assertEqual(self.color_at(item, x=72, y=9), expected)

    def test_primary_button_hover_does_not_affect_disabled_button(self):
        item = self.window.import_model_button
        self.hover(item, False)
        self.assertEqual(self.color_at(item), colors.PRIMARY)
        self.hover(item, True)
        self.assertEqual(self.color_at(item), colors.PRIMARY_LIGHT)
        item.setEnabled(False)
        self.assertNotEqual(self.color_at(item), colors.PRIMARY_LIGHT)

    def test_model_dialog_uses_same_primary_hover(self):
        dialog = ModelPresetDialog("edit", {"name": "Test"}, self.window)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        item = dialog.findChild(QPushButton, "DialogPrimary")
        self.assertIsNotNone(item)
        self.hover(item, False)
        self.assertEqual(self.color_at(item), colors.PRIMARY)
        self.hover(item, True)
        self.assertEqual(self.color_at(item), colors.PRIMARY_LIGHT)
        dialog.close()

    def test_hover_repaint_does_not_dispatch_or_change_settings(self):
        before = self.window._collect_runtime_state()
        backend = self.window.backend_controller
        backend.reset_mock()
        for item in (self.window.footer_mode_switch.output_button,
                     self.window.footer_mode_switch.monitor_button, self.window.import_model_button):
            for hovered in (True, False, True, False):
                self.hover(item, hovered)
                item.grab()
        backend.update.assert_not_called()
        backend.start.assert_not_called()
        backend.stop.assert_not_called()
        self.assertEqual(self.window._collect_runtime_state(), before)
