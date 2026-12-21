import unittest
from unittest.mock import patch

import test_model_settings as fixtures
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QLineEdit
import main_window
from ui_i18n import tr, set_language, SUPPORTED_LANGUAGES
from widgets import ModelPresetDialog, AppMessageDialog


class DesktopLanguageTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, "ja_JP")
        self.window = self.fixture.window

    def test_save_restore_cursor_follows_enabled_state(self):
        self.fixture.save()
        for button in (self.window.save_settings_button, self.window.restore_settings_button):
            self.assertEqual(button.cursor().shape(), Qt.PointingHandCursor)
        self.window.clear_selected_preset()
        for button in (self.window.save_settings_button, self.window.restore_settings_button):
            self.assertFalse(button.isEnabled())
            self.assertEqual(button.cursor().shape(), Qt.ArrowCursor)

    def test_japanese_korean_switch_preserves_settings_and_does_not_dispatch(self):
        before = self.window._collect_runtime_state()
        controller = self.window.backend_controller
        controller.is_running = True
        controller.reset_mock()
        self.window.language_combo.setCurrentIndex(1)
        self.assertEqual(self.window.save_settings_button.text(), "설정 저장")
        self.assertEqual(self.window.restore_settings_button.text(), "설정 복원")
        self.assertEqual(self.window.footer_action_button.text(), "변환 시작")
        self.assertEqual(self.window.footer_mode_switch.output_button.text(), "출력")
        self.assertEqual(self.window.footer_mode_switch.monitor_button.text(), "모니터")
        self.assertEqual(self.window._collect_runtime_state()["parameters"], before["parameters"])
        controller.update.assert_not_called()
        self.window.language_combo.setCurrentIndex(0)
        self.assertEqual(self.window.save_settings_button.text(), "設定を保存")
        self.assertEqual(self.window.footer_action_button.text(), "変換開始")

    def test_language_survives_restart(self):
        self.window.language_combo.setCurrentIndex(1)
        restarted = self.fixture.create_window()
        self.assertEqual(restarted.language, "ko_KR")
        self.assertEqual(restarted.save_settings_button.text(), "설정 저장")

    def test_independent_route_buttons_cover_four_states(self):
        control = self.window.footer_mode_switch
        control.monitor_button.click()
        self.assertEqual(self.window.output_mode, "both")
        control.output_button.click()
        self.assertEqual(self.window.output_mode, "monitor")
        control.monitor_button.click()
        self.assertEqual(self.window.output_mode, "off")
        control.output_button.click()
        self.assertEqual(self.window.output_mode, "raw")

    def test_monitor_and_route_choices_survive_restart_but_not_model_save(self):
        self.window.audio_monitor_combo.setCurrentIndex(1)
        self.window.footer_mode_switch.set_mode("both")
        self.fixture.save()
        self.window._save_ui_state()
        state = self.window._collect_runtime_state()
        restarted = self.fixture.create_window()
        self.assertEqual(restarted.output_mode, "both")
        self.assertEqual(restarted._collect_runtime_state()["audio_monitor"], state["audio_monitor"])
        saved = self.window._selected_preset()["settings"]["values"]
        self.assertNotIn("audio_monitor", saved)
        self.assertNotIn("language", saved)

    def test_korean_model_settings_still_restore_exact_values(self):
        self.window.language_combo.setCurrentIndex(1)
        row = self.fixture.general_row()
        row.set_value(4)
        self.fixture.save()
        self.window.select_preset("b")
        row.set_value(-8)
        self.fixture.save()
        self.window.select_preset("a")
        self.assertEqual(row.value_box.value(), 4)
        self.window.select_preset("b")
        self.assertEqual(row.value_box.value(), -8)

    def test_dialogs_tooltips_and_statuses_are_translated(self):
        self.window.language_combo.setCurrentIndex(1)
        self.assertIn("현재 설정", self.window.save_settings_button.toolTip())
        dialog = ModelPresetDialog("edit", {"name": "出力"}, self.window)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.windowTitle(), "모델 프리셋 편집")
        self.assertIn("出力", [edit.text() for edit in dialog.findChildren(QLineEdit)])
        message = AppMessageDialog("バックエンドエラー", "モデルファイルが見つかりません: C:/model.pth", self.window)
        self.addCleanup(message.deleteLater)
        texts = [label.text() for label in message.findChildren(QLabel)]
        self.assertIn("모델 파일을 찾을 수 없습니다: C:/model.pth", texts)
        self.window._on_backend_metrics(12, 0, 0, 34)
        self.assertEqual(self.window.footer_inference_label.text(), "추론\n12ms")
        self.window.language_combo.setCurrentIndex(0)
        self.assertEqual(self.window.footer_inference_label.text(), "推論\n12ms")

    def test_reset_uses_internal_keys_in_korean(self):
        self.window.language_combo.setCurrentIndex(1)
        self.fixture.general_row().set_value(-4)
        self.window.on_reset_clicked()
        self.assertEqual(self.fixture.general_row().value_box.value(), 17)

    def test_stale_monitor_index_cannot_restore_a_different_device(self):
        combo = self.window.audio_monitor_combo
        combo.addItem("Wrong", {"name": "Wrong", "index": 9})
        combo.addItem("Wanted", {"name": "Wanted", "index": 10})
        self.window._set_monitor_device(9, "Wanted")
        self.assertEqual(combo.currentData()["name"], "Wanted")
        self.window._set_monitor_device(9, "Missing")
        self.assertEqual(combo.currentIndex(), 0)

    def test_monitor_controls_fit_at_minimum_and_wide_window_sizes(self):
        from PySide6.QtCore import QPoint
        self.window.show()
        for language in (0, 1):
            self.window.language_combo.setCurrentIndex(language)
            for width, height in ((980, 620), (1440, 1000)):
                self.window.resize(width, height)
                self.fixture.app.processEvents()
                combo = self.window.audio_monitor_combo
                grid = self.window.audio_combo_grid
                self.assertTrue(grid.rect().contains(combo.geometry()))
                card = self.window.audio_card_frame
                self.assertTrue(card.rect().contains(grid.geometry()))
                bottom = combo.mapTo(card, QPoint(0, combo.height())).y()
                self.assertTrue(self.window.wasapi_exclusive_check.isHidden())
                # Monitor gain lives in the monitor dropdown's popup button now.
                self.assertFalse(self.window.footer_monitor_volume_slider.isVisible())
                button = self.window.device_volume_buttons['monitor']
                self.assertTrue(button.isVisible())
                self.assertTrue(combo.rect().contains(button.geometry()))
                self.assertLessEqual(bottom, card.height())
                self.assertFalse(self.window.sample_model_rate_radio.isVisible())
                for button in (self.window.save_settings_button, self.window.restore_settings_button):
                    self.assertTrue(self.window.preset_footer_buttons.rect().contains(button.geometry()))

    def test_runtime_error_translates_the_cause_in_every_language(self):
        message = "Traceback (most recent call last):\n  private/path\nRuntimeError: harvest のピッチ抽出が 12 秒以内に終わりませんでした。"
        with patch.object(main_window.MainWindow, "isVisible", return_value=True), \
             patch.object(main_window, "QApplication") as app, \
             patch.object(main_window, "AppMessageDialog") as popup, patch("builtins.print"):
            app.instance.return_value.platformName.return_value = "windows"
            for locale in SUPPORTED_LANGUAGES:
                set_language(locale)
                self.window._on_backend_error(message)
                shown = popup.call_args.args[1]
                self.assertIn("12", shown)
                self.assertNotIn("private/path", shown)
                self.assertNotIn("RuntimeError", shown)
                if locale != "ja_JP":
                    self.assertNotIn("秒以内に", shown)
                prefix = "Traceback (most recent call last):\nRuntimeError: "
                for cause in ("internal text", r"could not load C:\テスト\a.pth", r"could not load C:\테스트\a.pth"):
                    with self.subTest(language=locale, cause=cause):
                        self.window._on_backend_error(prefix + cause)
                        self.assertEqual(popup.call_args.args[1], tr("音声処理に失敗しました。詳細はログを確認してください。"))
                for source in ("harvest のピッチ抽出が 12 秒以内に終わりませんでした。",
                               r"モデルファイルが見つかりません: C:\테스트\a.pth"):
                    for cause in (source, tr(source)):
                        with self.subTest(language=locale, cause=cause):
                            self.window._on_backend_error(prefix + cause)
                            self.assertEqual(popup.call_args.args[1], tr(source))

    def test_dynamic_errors_and_metrics_tooltips_switch_languages(self):
        self.window.language_combo.setCurrentIndex(1)
        text = tr("選択したデバイスを 48000 Hz / 2 ch で開けません: missing")
        self.assertIn("48000", text)
        self.assertIn("열 수 없습니다", text)
        self.window._on_dpdfnet_status_changed("running")
        self.window._on_backend_metrics(1, 2, 3, 4)
        self.assertIn("동작 중", self.window.dpdfnet_status_label.toolTip())
        self.window.language_combo.setCurrentIndex(0)
        self.assertIn("動作中", self.window.dpdfnet_status_label.toolTip())


if __name__ == "__main__":
    unittest.main()
