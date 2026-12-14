"""Independent past-context and inference-wait sliders retain their saved keys."""
import unittest

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent

import realtime_backend as backend
from model_settings import EXTRA_MIN, PERFORMANCE_PARAMETER_ROWS
from realtime_timing import LOOKAHEAD_KEY
import test_model_settings as fixtures

PAST, FUTURE = "追加推論時間", LOOKAHEAD_KEY


class ContextRangeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.w, self.app = self.fixture.window, self.fixture.app
        self.w.show()
        self.w.resize(1020, 820)
        # Both context rows are adjustable in the separated (BETA) fade mode only.
        self.w.integrated_fade_check.setChecked(True)
        self.app.processEvents()
        self.rows = {r.title: r for r in self.w._model_slider_rows()}

    def press(self, row, value):
        slider = row.slider
        track = slider._track_rect()
        x = track.left() + track.width() * (value - row.minimum) / (row.maximum - row.minimum)
        y = slider.height() / 2
        for kind, pos in ((QMouseEvent.MouseButtonPress, x), (QMouseEvent.MouseMove, x),
                          (QMouseEvent.MouseButtonRelease, x)):
            buttons = Qt.NoButton if kind == QMouseEvent.MouseButtonRelease else Qt.LeftButton
            event = QMouseEvent(kind, QPointF(pos, y), slider.mapToGlobal(QPointF(pos, y)),
                                Qt.LeftButton, buttons, Qt.NoModifier)
            self.app.sendEvent(slider, event)
        self.app.processEvents()

    def test_extra_minimum_is_005_in_ui_and_backend(self):
        row = next(r for r in PERFORMANCE_PARAMETER_ROWS if r[0] == PAST)
        self.assertEqual((row[2], EXTRA_MIN), (0.05, 0.05))
        state = self.w._collect_runtime_state()
        state["parameters"][PAST] = 0.0
        import tempfile, os
        handle, path = tempfile.mkstemp(suffix=".pth")
        os.close(handle)
        self.addCleanup(os.remove, path)
        state.update(model_path=path, audio_input="in", audio_output="out")
        self.assertEqual(backend.RealtimeSettings.from_state(state).extra_time, 0.05)
        self.rows[PAST].set_value(0)
        self.assertAlmostEqual(self.rows[PAST].value_box.value(), 0.05)

    def test_visible_independent_rows_keep_saved_values(self):
        self.assertFalse(self.rows[PAST].isHidden() or self.rows[FUTURE].isHidden())
        self.rows[PAST].value_box.setValue(1.25)
        self.rows[FUTURE].value_box.setValue(0.3)
        params = self.w._collect_runtime_state()["parameters"]
        self.assertAlmostEqual(params[PAST], 1.25)
        self.assertAlmostEqual(params[FUTURE], 0.3)

    def test_restore_updates_boxes_and_knobs(self):
        self.rows[PAST].set_value(4.0)
        self.rows[FUTURE].set_value(2.0)
        self.assertAlmostEqual(self.rows[PAST].value_box.value(), 4.0)
        self.assertAlmostEqual(self.rows[FUTURE].value_box.value(), 2.0)
        self.assertIsNot(self.rows[PAST].slider, self.rows[FUTURE].slider)

    def test_each_slider_changes_only_its_own_parameter(self):
        self.rows[PAST].set_value(2.5)
        self.rows[FUTURE].set_value(0.0)
        before_future = self.rows[FUTURE].value_box.value()
        self.press(self.rows[PAST], 1.0)
        self.assertAlmostEqual(self.rows[PAST].value_box.value(), 1.0, delta=0.06)
        self.assertEqual(self.rows[FUTURE].value_box.value(), before_future)
        self.press(self.rows[FUTURE], 1.5)
        self.assertAlmostEqual(self.rows[FUTURE].value_box.value(), 1.5, delta=0.06)
        self.assertAlmostEqual(self.rows[PAST].value_box.value(), 1.0, delta=0.06)
        self.press(self.rows[PAST], 0.0)
        self.assertAlmostEqual(self.rows[PAST].value_box.value(), 0.05)

    def test_slider_edit_reaches_runtime_state_sync(self):
        seen = []
        self.rows[FUTURE].value_applied.connect(lambda: seen.append(self.rows[FUTURE].value_box.value()))
        self.press(self.rows[FUTURE], 1.0)
        self.assertTrue(seen)
        self.assertAlmostEqual(self.w._collect_runtime_state()["parameters"][FUTURE], seen[-1])

    def test_disabled_card_blocks_dragging(self):
        self.w.performance_card_frame.setEnabled(False)
        self.addCleanup(self.w.performance_card_frame.setEnabled, True)
        before = self.rows[PAST].value_box.value()
        self.press(self.rows[PAST], 4.0)
        self.assertEqual(self.rows[PAST].value_box.value(), before)


if __name__ == "__main__":
    unittest.main()
