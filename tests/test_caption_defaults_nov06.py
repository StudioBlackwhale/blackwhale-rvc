"""Caption, persisted file defaults and native-edge gain regressions."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import os
import sys
import unittest
from unittest.mock import patch, MagicMock

from PySide6.QtCore import QEvent, QRect, QPoint
import test_model_settings as fixtures
from model_settings import encode_settings
from file_conversion import FILE_GENERAL_ROWS
from theme_manager import set_dark
from ui_i18n import set_language


class CaptionDefaultsTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_dark, False)
        self.addCleanup(set_language, 'ja_JP')
        self.w, self.app = self.fixture.window, self.fixture.app
        self.w.show()
        self.app.processEvents()
        self.addCleanup(self.w.shutdown_file_conversion)

    def seed(self, index, pitch, rate, volume):
        self.w.presets[index]['settings'] = encode_settings({
            'parameters': {'ピッチ': pitch, 'Index使用率': rate, 'モデル音量': volume,
                           '音色': .7, '子音・息の保護': 90, '音高の平滑化': 3},
            'algorithm': 'harvest', 'vocoder': True,
        })

    def shared(self):
        return tuple(self.w._file_row(r[0]).value_box.value() for r in FILE_GENERAL_ROWS)

    def test_saved_three_fields_only_and_model_switch_discards_unsaved_values(self):
        self.seed(0, 7, .61, .42)
        self.seed(1, -6, .22, .88)
        w = self.w
        before = deepcopy(w.presets)
        self.fixture.general_row().set_value(19)
        w.algorithm_radios['crepe'].setChecked(True)
        w.enter_file_mode()
        self.assertEqual(self.shared(), (7, .61, .42))
        self.assertEqual(w._file_algorithm(), 'rmvpe')
        # File-only rows keep their own defaults (both off since 0e0cc59), never the realtime 90 / 3.
        self.assertEqual(w._file_row('子音・息の保護').value_box.value(), 0)
        self.assertEqual(w._file_row('音高の平滑化').value_box.value(), 0)
        w._file_row('ピッチ').set_value(23)
        w.select_preset('b')
        self.assertEqual(self.shared(), (-6, .22, .88))
        w.select_preset('a')
        self.assertEqual(self.shared(), (7, .61, .42))
        self.assertEqual(w.presets, before)

    def test_file_snapshot_wins_and_missing_or_corrupt_realtime_is_safe(self):
        self.seed(0, 7, .61, .42)
        w = self.w
        w.enter_file_mode()
        w._file_row('ピッチ').set_value(-11)
        w.file_algorithm_combo.setCurrentText('harvest')
        w.on_save_preset_clicked()
        self.seed(0, 21, .15, .25)
        w.select_preset('b')
        self.assertEqual(self.shared(), (0, .3, 1))
        w.select_preset('a')
        self.assertEqual(self.shared(), (-11, .61, .42))
        self.assertEqual(w._file_algorithm(), 'harvest')
        self.seed(1, float('nan'), True, float('inf'))
        w.select_preset('b')
        self.assertEqual(self.shared(), (0, .3, 1))

    def test_same_size_on_startup_fit_and_repeated_switches(self):
        w = self.w
        screen = SimpleNamespace(availableGeometry=lambda: QRect(0, 0, 1920, 1040))
        with patch.object(w, 'screen', return_value=screen):
            w._apply_initial_window_size()
            realtime_size = w.size()
            w.enter_file_mode()
            w._apply_initial_window_size()
            self.assertEqual(w.size(), realtime_size)
            w.resize(1180, 880)
            resized = w.size()
            for _ in range(3):
                w.leave_file_mode()
                self.assertEqual(w.size(), resized)
                w.enter_file_mode()
                self.assertEqual(w.size(), resized)

    def test_caption_order_hit_regions_titles_and_theme_previews(self):
        w, bar = self.w, self.w.title_bar
        folder = Path(os.environ['RVC_TEST_PREVIEW_DIR'])
        folder.mkdir(parents=True, exist_ok=True)
        self.assertIs(w.program_settings_button, bar.settings_button)
        self.assertEqual(w.preset_footer_buttons.layout().count(), 3)
        self.assertEqual(w.windowTitle(), 'Blackwhale RVCv2 Client')
        icons = []
        for language in range(3):
            w.language_combo.setCurrentIndex(language)
            for dark in (False, True):
                set_dark(dark)
                w.resize(1020, 840)
                self.app.processEvents()
                for a, b in ((bar.settings_button, bar.mini_button), (bar.mini_button, bar.file_button)):
                    self.assertLess(a.geometry().right(), b.x())
                self.assertLess(bar.title.geometry().right(), bar.file_button.x())
                self.assertLess(bar.file_button.geometry().right(), bar.minimize.x())
                self.assertIn('background: transparent', bar.file_button.styleSheet())
                self.assertIn('border: none', bar.file_button.styleSheet())
                for button in (bar.settings_button, bar.mini_button, bar.file_button):
                    self.assertEqual(w.caption_hit_test(button.mapTo(w, button.rect().center())), 1)
                    self.assertTrue(button.toolTip())
                icons.append(bar.mini_button.icon().pixmap(20, 20).toImage())
                w.grab().save(str(folder / f'caption-{language}-{dark}.png'))
        self.assertNotEqual(icons[0], icons[1])
        title = w.windowTitle()
        w.enter_file_mode()
        self.app.processEvents()
        self.assertEqual(w.windowTitle(), title)
        w.grab().save(str(folder / 'file-mode.png'))
        w.leave_file_mode()
        self.assertEqual(w.windowTitle(), title)



    def test_caption_settings_opens_existing_dialog(self):
        import program_actions
        with patch.object(program_actions, 'ProgramSettingsDialog') as dialog:
            self.w.title_bar.settings_button.click()
            dialog.assert_called_once_with(self.w)
            dialog.return_value.exec.assert_called_once()

    def test_version_is_inside_dev_marker_and_selector_is_right_of_title(self):
        import importlib.util
        from types import SimpleNamespace
        import design_tokens
        from rvc_ui_layout_prototype import app_environment
        for development in (False, True):
            with patch.object(app_environment, 'PROFILE', SimpleNamespace(development=development)):
                spec = importlib.util.spec_from_file_location('title_tokens_test', design_tokens.__file__)
                tokens = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(tokens)
            expected = 'Blackwhale RVCv2 Client' + (f' [DEV v{tokens.APP_VERSION} Py{sys.version_info.major}.{sys.version_info.minor}]' if development else '')
            self.assertEqual(tokens.WINDOW_TITLE, expected)
            self.assertEqual(tokens.REALTIME_TITLE, tokens.FILE_TITLE)
            for language in range(self.w.language_combo.count()):
                self.w.language_combo.setCurrentIndex(language)
                self.w.setWindowTitle(expected)
                self.w.resize(1020, 840)
                self.app.processEvents()
                bar = self.w.title_bar
                self.assertLess(bar.title.geometry().right(), bar.file_button.x())
                self.assertLess(bar.file_button.geometry().right(), bar.minimize.x())
                self.assertGreaterEqual(bar.title.width(), bar.title.fontMetrics().horizontalAdvance(expected))
                if development and language == 1:
                    self.w.grab().save(str(Path(os.environ['RVC_TEST_PREVIEW_DIR']) / 'dev-caption.png'))
