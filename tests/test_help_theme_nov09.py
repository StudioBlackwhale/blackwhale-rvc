"""Display terminology, tooltip preference, and shared presentation-only styling."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt, QPoint
from PySide6.QtGui import QHelpEvent
from PySide6.QtWidgets import QLabel, QToolTip
import test_model_settings as fixtures
from program_settings import ProgramSettingsDialog, preferences
from ui_i18n import (TooltipWrapper, PARAMETER_ALIASES, SUPPORTED_LANGUAGES,
                     set_language, tr, set_tooltips_enabled)
from widgets import slider_colors, route_toggle_style
from theme_manager import set_dark
from mini_mode import MiniWindow


class HelpThemeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.addCleanup(set_tooltips_enabled, True)
        self.w, self.app = self.fixture.window, self.fixture.app

    def test_display_labels_match_in_every_language_without_changing_keys(self):
        from file_mode import PARAMETER_TOOLTIPS as files
        realtime = {row.title: row for row in self.w._model_slider_rows()}
        self.w.enter_file_mode()
        self.addCleanup(self.w.shutdown_file_conversion)
        for index, language in enumerate(SUPPORTED_LANGUAGES):
            self.w.on_language_changed(index, persist=False)
            for old, new in (('子音・息の保護', '発音保護'), ('音高の平滑化', 'ピッチ平滑化'),
                             ('声の太さ', '音色'), ('モデル音量', '音量バランス'),
                             ('後方文脈', '追加推論待機'), ('フェード長', 'フェード')):
                self.assertEqual(tr(old), tr(new))
            self.assertEqual(realtime['子音・息の保護'].title_label.text(), tr('発音保護'))
            self.assertEqual(self.w._file_row('子音・息の保護').title_label.text(), tr('発音保護'))
            self.assertEqual(self.w._file_row('音高の平滑化').title_label.text(), tr('ピッチ平滑化'))
            self.assertEqual(tr(files['子音・息の保護']),
                          self.w._file_row('子音・息の保護').title_label.toolTip())
        self.assertEqual(self.w._model_slider_rows()[-1].title, '追加推論時間')

    def test_compact_help_in_every_language_keeps_glossary_separate(self):
        from main_window import PARAMETER_TOOLTIPS as realtime
        from file_mode import PARAMETER_TOOLTIPS as files
        from ui_i18n import ALGORITHM_TOOLTIP
        for language in SUPPORTED_LANGUAGES:
            set_language(language)
            for tips in (realtime, files):
                for key in tips.keys() & PARAMETER_ALIASES.keys():
                    with self.subTest(language=language, parameter=key):
                        text = tr(tips[key])
                        self.assertTrue(text.strip())
                        self.assertNotIn(tr(PARAMETER_ALIASES[key]), text)
                        self.assertNotIn('他のRVCクライアント', text)
                        self.assertNotIn('RVC', text)
                        if key in ('プロセス数', '音高の平滑化'):
                            self.assertIn('Harvest', text)
                        elif key == 'フェード長':
                            comma = language in ('es_ES', 'pt_BR', 'ru_RU', 'fr_FR', 'de_DE')
                            self.assertIn('0,04' if comma else '0.04', text)
                        if language != 'ja_JP':
                            self.assertNotEqual(text, tips[key])
            self.assertNotIn('RVC', tr(ALGORITHM_TOOLTIP))
        set_language('ko_KR')
        self.assertIn('포먼트', tr(realtime['音色']))
        self.assertNotIn('높낮이 높이', tr(ALGORITHM_TOOLTIP))
        for tips in (realtime, files):
            self.assertNotIn('음량를', tr(tips['音量バランス']))

    def test_tooltips_default_on_and_bad_preference_is_ignored(self):
        self.assertTrue(preferences({})['show_tooltips'])
        self.assertTrue(preferences({'show_tooltips': 'false'})['show_tooltips'])
        self.assertFalse(preferences({'show_tooltips': False})['show_tooltips'])

    def test_global_filter_suppresses_tooltips_without_destroying_the_text(self):
        label = QLabel('test')
        self.addCleanup(label.deleteLater)
        label.setToolTip('description')
        wrapper = TooltipWrapper(self.app)
        event = QHelpEvent(QHelpEvent.ToolTip, QPoint(), QPoint())
        with patch.object(QToolTip, 'showText') as show, patch.object(QToolTip, 'hideText'):
            set_tooltips_enabled(False)
            self.assertTrue(wrapper.eventFilter(label, event))
            show.assert_not_called()
            self.assertEqual(label.toolTip(), 'description')
            set_tooltips_enabled(True)
            self.assertTrue(wrapper.eventFilter(label, event))
            show.assert_called_once()

    def test_setting_save_and_restart_keep_tooltip_preference(self):
        dialog = ProgramSettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        dialog.tooltips_check.setChecked(False)
        self.w.apply_program_preferences(*dialog._values())
        self.assertFalse(self.app.property('tooltipsEnabled'))
        saved = json.loads(fixtures.main_window.UI_STATE_PATH.read_text(encoding='utf-8'))
        self.assertFalse(saved['program']['show_tooltips'])
        restarted = self.fixture.create_window()
        self.assertFalse(restarted.program_preferences['show_tooltips'])
        self.assertFalse(self.app.property('tooltipsEnabled'))

    def test_cancelled_tooltip_edit_does_not_change_runtime_preference(self):
        dialog = ProgramSettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        dialog.tooltips_check.setChecked(False)
        with patch.object(dialog, '_ask_save_changes', return_value=2):
            dialog.reject()
        self.assertTrue(self.app.property('tooltipsEnabled'))
        self.assertTrue(self.w.program_preferences['show_tooltips'])

    def test_save_failure_preserves_active_tooltip_preference(self):
        value = dict(self.w.program_preferences, show_tooltips=False)
        with patch.object(fixtures.main_window, '_atomic_write_json', side_effect=OSError('full')):
            with self.assertRaises(OSError):
                self.w.apply_program_preferences(value, self.w.close_to_tray, self.w.language,
                                                 self.w.wasapi_exclusive_check.isChecked())
        self.assertTrue(self.app.property('tooltipsEnabled'))

    def test_inference_help_explains_block_scope_and_io_includes_it(self):
        self.w.on_language_changed(1, persist=False)
        tooltip = self.w.footer_inference_label.toolTip()
        for name in ('HuBERT', 'Index', 'F0', 'RVC', 'SOLA', '리샘플링', '보코더', 'CPU'):
            self.assertIn(name, tooltip)
        self.assertIn('AI 입력 노이즈 제거', tooltip)
        self.assertIn('포함하지 않습니다', tooltip)
        self.assertIn('추론에 소요되는 시간을 포함합니다.', self.w.footer_io_delay_label.toolTip())
        self.assertNotIn('더하면 중복', self.w.footer_io_delay_label.toolTip())

    def test_mini_and_main_routes_share_the_same_effect_styles(self):
        mini = MiniWindow(self.w)
        self.addCleanup(mini.deleteLater)
        for dark in (False, True):
            set_dark(dark)
            mini.sync()
            self.assertIn(route_toggle_style().strip(), mini.styleSheet())
            self.assertIn(route_toggle_style().strip(), self.w.styleSheet())
            for key in ('output', 'monitor'):
                self.assertTrue(mini.buttons[key].property('routeToggle'))

    def test_dark_disabled_slider_colors_are_dimmer_and_light_theme_is_unchanged(self):
        set_dark(True)
        active, disabled = slider_colors(True), slider_colors(False)
        self.assertLess(disabled[0].lightness(), active[0].lightness())
        self.assertLess(disabled[1].lightness(), active[1].lightness() - 40)
        self.assertEqual(disabled[2], active[2])
        set_dark(False)
        self.assertEqual(slider_colors(False)[1].name(), '#858b95')

    def test_main_and_mini_hover_background_pixels_match(self):
        from test_ui_theme import UiThemeTests
        helper = UiThemeTests()
        helper.app = self.app
        self.w.show()
        mini = MiniWindow(self.w)
        mini.show()
        self.addCleanup(mini.deleteLater)
        for dark in (False, True):
            set_dark(dark)
            mini.sync()
            for key in ('output', 'monitor'):
                main = getattr(self.w.footer_mode_switch, key + '_button')
                small = mini.buttons[key]
                for checked in (False, True):
                    main.setChecked(checked)
                    mini.sync()
                    for hovered in (False, True):
                        helper.hover(main, hovered)
                        expected = helper.color_at(main, x=6)
                        helper.hover(small, hovered)
                        self.assertEqual(helper.color_at(small, x=6), expected,
                                         (dark, key, checked, hovered))

    def test_disabled_slider_paints_the_dimmed_knob(self):
        set_dark(True)
        row = self.w.noise_gate_row
        row.slider.setValue(row.slider.maximum() // 2)
        row.slider.setEnabled(False)
        image = row.slider.grab().toImage()
        dpr = image.devicePixelRatio()
        x = row.slider._track_rect().center().x()
        painted = image.pixelColor(round(x * dpr), round(row.slider.height() / 2 * dpr)).name()
        self.assertEqual(painted, '#465163')

    def test_vocoder_aligns_with_the_noise_options_without_marker(self):
        self.w.show()
        self.app.processEvents()
        self.w._align_slider_columns()
        self.app.processEvents()
        self.assertFalse(hasattr(self.w, 'vocoder_child_marker'))
        left = self.w.dpdfnet_toggle.mapTo(self.w, QPoint()).x()
        self.assertEqual(self.w.output_noise_check.mapTo(self.w, QPoint()).x(), left)
        self.assertEqual(self.w.vocoder_check.mapTo(self.w, QPoint()).x(), left)
