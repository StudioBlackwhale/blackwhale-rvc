"""Reviewed help is distinct from captions and never mutates conversion state."""
from copy import deepcopy
import unittest

from PySide6.QtWidgets import QAbstractButton
import test_model_settings as fixtures
from file_mode import PARAMETER_TOOLTIPS as FILE_TIPS
from main_window import PARAMETER_TOOLTIPS
from mini_mode import MiniWindow
from model_management import SnapshotEditor
from program_settings import ProgramSettingsDialog
from ui_i18n import SUPPORTED_LANGUAGES, set_language, tr


class ReviewedTooltipTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.w = self.fixture.window
        self.w.on_language_changed(1, persist=False)

    def test_main_and_editor_share_reviewed_parameter_descriptions(self):
        editor = SnapshotEditor(self.w.presets[0], 'settings', self.w)
        self.addCleanup(editor.deleteLater)
        rows = {r.title: r for r in self.w._model_slider_rows()}
        page = editor.pages['settings']
        for key, tip in PARAMETER_TOOLTIPS.items():
            if key not in rows or key in ('フェード長', 'プロセス数'):
                continue
            self.assertEqual(rows[key].toolTip(), tr(tip), key)
        self.assertIn('+12에서 한 옥타브', rows['ピッチ'].toolTip())
        self.assertIn('샘플링 길이 추천', rows['サンプリング長さ'].toolTip())
        self.assertIn('추론 시간이 소폭 증가', rows['追加推論時間'].toolTip())
        for key in ('ピッチ', 'Index使用率', '追加推論時間'):
            self.assertEqual(page.rows[key].toolTip(), rows[key].toolTip())

    def test_fade_hints_follow_mode_without_changing_the_resolved_pair(self):
        before = deepcopy(self.w.fade_controls.parameters())
        self.assertIn('제공된 권장값', self.w.fade_controls.fade.toolTip())
        self.assertIn('이후 음성 참조', self.w.fade_controls.fade.toolTip())
        self.w.integrated_fade_check.setChecked(True)
        self.assertIn('충분한 검증', self.w.fade_controls.fade.toolTip())
        self.assertIn('수치만큼 직접적으로 입출력 지연', self.w.fade_controls.future.toolTip())
        self.assertEqual(before, self.w.fade_controls.parameters())

    def test_wait_warning_only_belongs_to_future_numeric_hint(self):
        rows = {r.title: r for r in self.w._model_slider_rows()}
        past = rows['追加推論時間'].value_box.toolTip()
        future = self.w.fade_controls.future.value_box.toolTip()
        self.assertIn('과거의 음성', past)
        self.assertNotIn('기다려야', past)
        self.assertIn('미래의 음성', future)
        self.assertIn('기다려야 하므로 수치만큼 직접적으로 입출력 지연', future)

    def test_file_action_captions_do_not_expand_into_help_sentences(self):
        self.w.enter_file_mode()
        self.addCleanup(self.w.shutdown_file_conversion)
        for attr, caption, tip in (
            ('file_add_button', '파일 추가', '파일을 추가합니다.'),
            ('file_remove_button', '선택 제외', '선택한 파일을 목록에서만 뺍니다. 원본 파일은 그대로 둡니다.'),
            ('file_clear_button', '목록 비우기', '목록을 비웁니다. 원본 파일은 그대로 둡니다.'),
            ('file_export_button', '찾아보기', '저장 위치 찾아보기'),
        ):
            widget = getattr(self.w, attr)
            self.assertEqual(widget.text(), caption)
            self.assertEqual(widget.toolTip(), tip)
        from unittest.mock import patch
        button = self.w.file_convert_button
        self.w._selected_preset()['model_path'] = str(self.fixture.root / 'missing.pth')
        self.w._sync_file_controls()
        self.assertFalse(button.isEnabled())
        self.assertEqual(button.text(), '변환 시작')
        self.assertEqual(button.toolTip(), '모델 파일을 찾을 수 없습니다.')
        with patch.object(self.w, '_file_problem', return_value=''):
            self.w._sync_file_controls()
            self.assertTrue(button.isEnabled())
            self.assertEqual(button.text(), '변환 시작')
            self.assertEqual(button.toolTip(), '파일 변환을 시작합니다.')
        for key, source in FILE_TIPS.items():
            row = self.w._file_row(key)
            if key != '子音・息の保護':
                self.assertEqual(row.toolTip(), tr(source), key)

    def test_settings_mode_and_backup_help_are_distinct(self):
        dialog = ProgramSettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.startup_realtime_radio.text(), '실시간')
        self.assertEqual(dialog.startup_realtime_radio.toolTip(), '프로그램 실행 시 실시간 변환 모드로 기동합니다.')
        self.assertEqual(dialog.startup_file_radio.toolTip(), '프로그램 실행 시 파일 변환 모드로 기동합니다.')
        buttons = {b.text(): b for b in dialog.findChildren(QAbstractButton)}
        export = buttons['설정 내보내기'].toolTip()
        imported = buttons['설정 불러오기'].toolTip()
        self.assertIn('카드 이미지', export)
        self.assertIn('파일 경로로 기록', export)
        self.assertIn('편집 메뉴를 통해 다시 지정', imported)
        self.assertNotEqual(export, imported)
        self.assertEqual(buttons['해제'].toolTip(), '할당된 단축키를 지웁니다.')

    def test_mini_uses_actual_route_state_and_device_not_sheet_placeholders(self):
        mini = MiniWindow(self.w)
        self.addCleanup(mini.deleteLater)
        for checked in (True, False, True):
            route = self.w.footer_mode_switch.output_button
            route.setChecked(checked)
            self.w.update_current_model()
            mini.sync()
            for key, source in (
                ('convert', self.w.footer_action_button), ('output', route),
                ('monitor', self.w.footer_mode_switch.monitor_button),
                ('passthrough', self.w.passthrough_button),
            ):
                self.assertTrue(mini.buttons[key].toolTip())
                self.assertEqual(mini.buttons[key].toolTip(), source.toolTip())
                self.assertNotIn('{ON/OFF}', mini.buttons[key].toolTip())
                self.assertNotIn('{name}', mini.buttons[key].toolTip())

    def test_language_round_trip_preserves_values_and_help_sources(self):
        self.w.enter_file_mode()
        self.addCleanup(self.w.shutdown_file_conversion)
        before = deepcopy(self.w._slider_values())
        saved = deepcopy(self.w.presets)
        backend = self.w.backend_controller
        backend.reset_mock()
        for index, language in enumerate(SUPPORTED_LANGUAGES):
            self.w.on_language_changed(index, persist=False)
            self.assertEqual(self.w.file_add_button.text(), tr('ファイル追加'))
            self.assertEqual(self.w.file_add_button.toolTip(), tr('ファイルを追加します。'))
            if language != 'ja_JP':
                self.assertNotEqual(self.w.file_add_button.toolTip(), 'ファイルを追加します。')
        self.w.on_language_changed(1, persist=False)
        self.assertEqual(self.w.file_add_button.toolTip(), '파일을 추가합니다.')
        self.assertEqual(before, self.w._slider_values())
        self.assertEqual(saved, self.w.presets)
        backend.start.assert_not_called()
        backend.update.assert_not_called()
