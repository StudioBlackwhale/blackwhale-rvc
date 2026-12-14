"""Regressions for recommendation and saved-setting UI, without live audio."""
from copy import deepcopy
from types import SimpleNamespace
import unittest

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QLabel

import test_model_settings as fixtures
from test_block_recommend_ui import FakeJob, found_result
from block_recommend_dialog import BlockRecommendDialog, RecommendationWorker
from error_text import GPU_OUT_OF_MEMORY
from model_management import SnapshotEditor, initial_snapshot
from theme_manager import current, set_dark
from ui_i18n import SUPPORTED_LANGUAGES, retranslate_tree, set_language, tr


class FrontendReviewTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.addCleanup(set_dark, False)
        self.window, self.app = self.fixture.window, self.fixture.app

    def recommendation(self, name='Model'):
        dialog = BlockRecommendDialog(name, SimpleNamespace(block_time=.5, n_cpu=4),
                                      lambda *args: None, self.window)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def editor(self, key, preset=None):
        dialog = SnapshotEditor(preset or self.window.presets[0], key, self.window)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_reopening_recommendation_follows_theme_and_keeps_button_contrast(self):
        for dark in (False, True, False, True):
            with self.subTest(dark=dark):
                set_dark(dark)
                dialog = self.recommendation()
                dialog.show()
                self.app.processEvents()
                image = dialog.grab().toImage()
                scale = image.devicePixelRatio()
                self.assertEqual(image.pixelColor(round(20 * scale), round(20 * scale)).name().upper(),
                                 current()['CARD'])
                self.assertEqual(dialog.primary_button.palette().color(QPalette.ButtonText).name().upper(),
                                 current()['WHITE'])
                dialog.hide()

    def test_recommendation_worker_errors_are_normalized_and_localized(self):
        set_language('ko_KR')
        for message, expected in (
                ('CUDA out of memory. Tried to allocate 128.00 MiB.', tr(GPU_OUT_OF_MEMORY)),
                ('モデルファイルが見つかりません: missing.pth', tr('モデルファイルが見つかりません: missing.pth'))):
            dialog = self.recommendation()
            worker = RecommendationWorker(FakeJob(error=message), dialog)
            worker.failed.connect(dialog._on_failed)
            with self.assertLogs('block_recommend_dialog', level='ERROR'):
                worker.run()
            self.assertEqual(dialog._state, 'failed')
            self.assertEqual(dialog.body.text(), tr('測定できませんでした: {error}').format(error=expected))
            self.assertIsNone(dialog.chosen)

    def test_long_name_and_results_fit_in_all_languages(self):
        name = 'Model_with_a_very_long_name_0123456789_0123456789'
        for language in SUPPORTED_LANGUAGES:
            set_language(language)
            dialog = self.recommendation(name)
            dialog.show()
            self.app.processEvents()
            for result in (False, True):
                with self.subTest(language=language, result=result):
                    if result:
                        dialog._on_result(found_result())
                        self.app.processEvents()
                    self.assertIn(name, dialog.model_label.text())
                    self.assertIn('0.50', dialog.model_label.text())
                    for label in (dialog.model_label, dialog.body):
                        self.assertTrue(label.wordWrap())
                        self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
                    self.assertLess(dialog.model_label.geometry().bottom(), dialog.body.geometry().top())
                    self.assertLess(dialog.body.geometry().bottom(), dialog.primary_button.geometry().top())
            dialog.hide()

    def test_file_algorithm_tooltip_survives_language_and_model_switches(self):
        self.window.enter_file_mode()
        from ui_i18n import ALGORITHM_TOOLTIP
        source = ALGORITHM_TOOLTIP  # the shared help text, including the other-client alias
        for index, language in enumerate(SUPPORTED_LANGUAGES):
            self.window.on_language_changed(index, persist=False)
            self.assertEqual(self.window.file_algorithm_combo.toolTip(), tr(source))
            self.window.select_preset('b' if index % 2 else 'a')
            self.assertEqual(self.window.file_algorithm_combo.toolTip(), tr(source))
        self.window.leave_file_mode()

    def test_model_names_are_literal_in_editor_across_languages(self):
        for name in ('出力', '<b>Model</b>'):
            editor = self.editor('settings', dict(self.window.presets[0], name=name))
            field = editor.name_edit
            for language in SUPPORTED_LANGUAGES:
                set_language(language)
                retranslate_tree(editor)
                self.assertEqual(field.text(), name)
                self.assertEqual(editor.model_details()['name'], name)

    def test_file_editor_availability_does_not_erase_saved_values(self):
        preset = deepcopy(self.window.presets[0])
        saved = initial_snapshot(preset, 'file_settings')
        saved['values']['parameters'].update({'音高の平滑化': 3, '子音・息の保護': 67, 'Index使用率': .4})
        preset['file_settings'] = saved
        editor = self.editor('file_settings', preset)
        smooth = editor.rows['音高の平滑化']
        protect = editor.rows['子音・息の保護']
        self.assertFalse(smooth.isEnabled())
        self.assertEqual(smooth.value_box.text(), tr('強'))
        editor.algorithm.setCurrentText('harvest')
        self.assertTrue(smooth.isEnabled())
        editor.rows['Index使用率'].value_box.setValue(0)
        self.assertFalse(protect.isEnabled())
        self.assertIn(tr('インデックス使用率が0の場合は適用されません。'), protect.toolTip())
        editor.rows['Index使用率'].value_box.setValue(.4)
        self.assertTrue(protect.isEnabled())
        editor.algorithm.setCurrentText('rmvpe')
        self.assertEqual(editor.result_snapshot(), saved)
        self.assertEqual(preset['file_settings'], saved)

    def test_realtime_editor_process_count_is_harvest_only_without_resetting_it(self):
        editor = self.editor('settings')
        before = editor.result_snapshot()
        processes = editor.rows['プロセス数']
        self.assertFalse(processes.isEnabled())
        editor.algorithm.setCurrentText('harvest')
        self.assertTrue(processes.isEnabled())
        editor.algorithm.setCurrentText('rmvpe')
        self.assertFalse(processes.isEnabled())
        self.assertEqual(editor.result_snapshot(), before)

    def test_snapshot_tooltips_and_numeric_labels_follow_language(self):
        for key in ('settings', 'file_settings'):
            editor = self.editor(key)
            editor.rows['子音・息の保護'].value_box.setValue(0)
            for language in SUPPORTED_LANGUAGES:
                set_language(language)
                retranslate_tree(editor)
                for title, row in editor.rows.items():
                    with self.subTest(key=key, language=language, title=title):
                        source = row.property('i18n_toolTip')
                        self.assertTrue(source)
                        self.assertEqual(row.toolTip(), tr(source))
                        self.assertEqual(row.title_label.toolTip(), tr(source))
                self.assertEqual(editor.rows['子音・息の保護'].value_box.text(), tr('オフ'))
                if key == 'file_settings':
                    labels = [item.text() for item in editor.findChildren(QLabel)]
                    self.assertNotIn(tr('ビデオフォーマット'), labels)
                    self.assertNotIn(tr('オーディオフォーマット'), labels)


if __name__ == '__main__':
    unittest.main()
