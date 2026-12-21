import unittest

from PySide6.QtCore import QPoint
import test_model_settings as fixtures
from ui_i18n import set_language, SUPPORTED_LANGUAGES


class NoiseStatusPositionTests(unittest.TestCase):
    def test_idle_status_aligns_with_gate_value_and_keeps_running_metrics(self):
        fixture = fixtures.ModelSettingsUiTests()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        w = fixture.window
        w.show()
        for width in (1180, 1480):
            w.resize(width, 960)
            for language in range(len(SUPPORTED_LANGUAGES)):
                w.on_language_changed(language, persist=False)
                w._on_dpdfnet_status_changed('initialized')
                fixture.app.processEvents()
                center = lambda item: item.mapTo(w, QPoint(item.width() // 2, 0)).x()
                self.assertLessEqual(abs(center(w.dpdfnet_status_label) - center(w.noise_gate_row.value_box)), 1)
                self.assertEqual(w.dpdfnet_status_label.width(), w.noise_gate_row.value_box.width())
                right_edge = lambda: w.dpdfnet_status_label.mapTo(w, w.dpdfnet_status_label.contentsRect().topRight()).x()
                waiting_right = right_edge()
                for state in ('enabled', 'loading', 'restarting', 'model_missing', 'initialization_failed', 'runtime_failed'):
                    w._on_dpdfnet_status_changed(state)
                    fixture.app.processEvents()
                    label = w.dpdfnet_status_label
                    self.assertFalse(label.wordWrap())
                    self.assertGreaterEqual(label.contentsRect().width(), label.fontMetrics().horizontalAdvance(label.text()), (width, language, state, label.text()))
                    self.assertTrue(w.dpdfnet_status_group.rect().contains(label.geometry()), (width, language, state))
                    self.assertLessEqual(abs(right_edge() - waiting_right), 1)
                w._on_dpdfnet_status_changed('running')
                fixture.app.processEvents()
                self.assertTrue(w.dpdfnet_status_label.isHidden())
                for label in (w.dpdfnet_processing_label, w.dpdfnet_delay_label):
                    self.assertFalse(label.isHidden())
                    self.assertGreater(label.width(), 30)
