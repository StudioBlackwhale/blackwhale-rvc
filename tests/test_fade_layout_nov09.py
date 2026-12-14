import unittest
from PySide6.QtCore import QPoint
from ui_i18n import SUPPORTED_LANGUAGES, tr
from model_management import SnapshotEditor
import test_model_settings as fixtures


class FadeLayoutTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.w, self.app = self.fixture.window, self.fixture.app
        self.w.show()
        self.app.processEvents()
        self.w.resize(1180, 960)

    def y(self, widget):
        return widget.mapTo(self.w, QPoint()).y()

    def test_sampling_label_never_wraps_and_fits_every_language(self):
        sample = next(row for row in self.w._model_slider_rows() if row.title == 'サンプリング長さ')
        for index, language in enumerate(SUPPORTED_LANGUAGES):
            self.w.on_language_changed(index, persist=False)
            for mode in (False, True):
                self.w.integrated_fade_check.setChecked(mode)
                self.app.processEvents()
                self.assertFalse(sample.title_label.wordWrap(), language)
                self.assertNotIn('\n', sample.title_label.text(), language)
                self.assertLessEqual(sample.title_label.fontMetrics().horizontalAdvance(sample.title_label.text()),
                                     sample.title_label.width(), language)

    def test_noise_controls_do_not_move_when_switching_fade_mode(self):
        controls = (self.w.dpdfnet_toggle, self.w.output_noise_check, self.w.dpdfnet_status_label,
                    self.w.dpdfnet_processing_label, self.w.dpdfnet_delay_label)
        for index in (0, 1, 2):
            self.w.on_language_changed(index, persist=False)
            self.w.integrated_fade_check.setChecked(True)
            self.app.processEvents()
            expected = [(self.y(control), control.height()) for control in controls]
            for mode in (False, True, False, True):
                self.w.integrated_fade_check.setChecked(mode)
                self.app.processEvents()
                self.assertEqual([(self.y(control), control.height()) for control in controls], expected)
                bottom = self.y(self.w.output_noise_check) + self.w.output_noise_check.height()
                self.assertLess(bottom, self.y(self.w.performance_card_frame))

    def test_noise_status_labels_have_the_same_height_and_font_as_the_option(self):
        option = self.w.dpdfnet_toggle
        for state in ('disabled', 'running'):
            self.w._on_dpdfnet_status_changed(state)
            self.app.processEvents()
            for widget in (self.w.dpdfnet_status_label, self.w.dpdfnet_processing_label, self.w.dpdfnet_delay_label):
                if not widget.isHidden():
                    self.assertEqual(widget.height(), option.height())
                    self.assertEqual(widget.fontMetrics().height(), option.fontMetrics().height())
                    self.assertEqual(self.y(widget), self.y(option))

    def test_future_context_appears_between_fade_and_toggle_in_both_editors(self):
        self.w.on_language_changed(1, persist=False)
        editor = SnapshotEditor(self.w.presets[0], 'settings', self.w)
        self.addCleanup(editor.deleteLater)
        editor.show()
        page = editor.pages['settings']
        for c in (self.w.fade_controls, page.fade_controls):
            for mode in (False, True, False):
                c.toggle.setChecked(not mode)
                self.app.processEvents()
                self.assertEqual(c.future.isHidden(), mode)
                if not mode:
                    self.assertLess(self.y(c.fade), self.y(c.future))
                    self.assertLess(self.y(c.future), self.y(c.toggle))
                    self.assertEqual(c.future.title_label.text(), '이후 음성 참조')


if __name__ == '__main__':
    unittest.main()
