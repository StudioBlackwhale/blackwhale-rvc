"""Passthrough button above the model list: layout, runtime state, never persisted."""
import json
import unittest
from unittest.mock import MagicMock, patch

import test_model_settings as fixtures


class PassthroughButtonTests(unittest.TestCase):
    def setUp(self):
        from ui_i18n import set_language
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, "ja_JP")
        self.app = self.fixture.app
        self.window = self.fixture.window
        # Confirmation dialog: accept by default; individual tests override.
        self.dialog = MagicMock()
        self.dialog.return_value.exec.return_value = 1
        dialog_patch = patch.object(fixtures.main_window, "AppMessageDialog", self.dialog)
        dialog_patch.start()
        self.addCleanup(dialog_patch.stop)

    def show(self, language=0):
        self.window.language_combo.setCurrentIndex(language)
        self.window.resize(1180, 760)
        self.window.show()
        self.app.processEvents()

    def test_button_matches_model_add_button_and_sits_at_list_top_right(self):
        for language in range(self.window.language_combo.count()):
            self.show(language)
            button = self.window.passthrough_button
            add = self.window.import_model_button
            scroll = self.window.preset_scroll
            # Width follows its own label now (narrower than モデル追加, decided 2026-11-06).
            self.assertEqual(button.height(), add.height())
            right = button.mapTo(self.window, button.rect().topRight()).x()
            self.assertEqual(right, scroll.mapTo(self.window, scroll.rect().topRight()).x())
            self.assertLess(button.mapTo(self.window, button.rect().bottomLeft()).y(),
                            scroll.mapTo(self.window, scroll.rect().topLeft()).y())
            self.assertGreaterEqual(button.width() - 2 * 12, button.fontMetrics().horizontalAdvance(button.text()))

    def test_toggle_updates_runtime_state_and_running_backend(self):
        self.show()
        controller = self.window.backend_controller
        self.assertFalse(self.window.runtime_state["passthrough"])
        controller.is_running = True
        self.window.passthrough_button.click()
        self.assertTrue(self.window.runtime_state["passthrough"])
        self.assertEqual(self.window.passthrough_button.text(), "パススルー中")
        self.assertTrue(controller.update.call_args.args[0]["passthrough"])
        self.window.passthrough_button.click()
        self.assertFalse(controller.update.call_args.args[0]["passthrough"])
        self.assertEqual(self.window.passthrough_button.text(), "パススルー")

    def test_stopped_toggle_is_used_by_next_start(self):
        self.show()
        self.window.passthrough_button.click()
        self.assertTrue(self.window._collect_runtime_state()["passthrough"])

    def test_never_saved_or_restored(self):
        self.show()
        self.window.passthrough_button.click()
        self.assertTrue(self.window._save_ui_state())
        saved = json.loads(fixtures.main_window.UI_STATE_PATH.read_text(encoding="utf-8"))
        self.assertNotIn("passthrough", saved)
        state = json.loads(fixtures.main_window.UI_STATE_PATH.read_text(encoding="utf-8"))
        state["passthrough"] = True
        fixtures.main_window.UI_STATE_PATH.write_text(json.dumps(state), encoding="utf-8")
        reopened = self.fixture.create_window()
        self.assertFalse(reopened.passthrough_button.isChecked())
        self.assertFalse(reopened._collect_runtime_state()["passthrough"])


    def test_click_on_asks_first_and_cancel_keeps_conversion(self):
        self.show()
        controller = self.window.backend_controller
        controller.is_running = True
        self.dialog.return_value.exec.return_value = 0
        self.window.passthrough_button.click()
        self.dialog.assert_called_once()
        self.assertTrue(self.dialog.call_args.kwargs.get("confirm"))
        self.assertFalse(self.window.passthrough_button.isChecked())
        self.assertFalse(self.window.runtime_state["passthrough"])
        self.assertFalse(any(call.args[0].get("passthrough") for call in controller.update.call_args_list))

    def test_turning_off_and_programmatic_toggles_never_ask(self):
        self.show()
        self.window.passthrough_button.setChecked(True)
        self.dialog.assert_not_called()
        self.window.passthrough_button.click()
        self.dialog.assert_not_called()
        self.assertFalse(self.window.passthrough_button.isChecked())

    def test_preference_turns_confirmation_off(self):
        self.show()
        self.window.program_preferences["confirm_passthrough"] = False
        self.window.passthrough_button.click()
        self.dialog.assert_not_called()
        self.assertTrue(self.window.passthrough_button.isChecked())

    def test_preference_defaults_on_and_round_trips(self):
        from program_settings import preferences
        self.assertTrue(preferences({})["confirm_passthrough"])
        self.assertFalse(preferences({"confirm_passthrough": False})["confirm_passthrough"])
        self.assertTrue(preferences({"confirm_passthrough": "no"})["confirm_passthrough"])


    def test_status_never_says_converting_while_dry_voice_is_output(self):
        self.show()
        w = self.window
        w._on_processing_status_changed("running", "", True)
        self.assertEqual(w.footer_status_label.text(), "変換中")
        w.passthrough_button.setChecked(True)
        self.assertEqual(w.footer_status_label.text(), "パススルー中")
        self.assertTrue(w.footer_status_label.property("passthrough"))
        w.passthrough_button.setChecked(False)
        self.assertEqual(w.footer_status_label.text(), "変換中")
        self.assertFalse(w.footer_status_label.property("passthrough"))
        w.language_combo.setCurrentIndex(1)
        w.passthrough_button.setChecked(True)
        self.assertEqual(w.footer_status_label.text(), "패스스루 중")

    def test_armed_passthrough_shows_with_idle_and_loading_states(self):
        self.show()
        w = self.window
        w._on_processing_status_changed("idle", "", False)
        w.passthrough_button.setChecked(True)
        self.assertEqual(w.footer_status_label.text(), "待機中・パススルー")
        self.assertTrue(w.footer_status_label.property("passthrough"))
        w._on_processing_status_changed("loading", "", True)
        self.assertEqual(w.footer_status_label.text(), "読込中・パススルー")
        w.passthrough_button.setChecked(False)
        self.assertEqual(w.footer_status_label.text(), "読込中")
        for language in range(w.language_combo.count()):
            self.show(language)
            w.resize(1180, 761)
            self.app.processEvents()
            w._on_processing_status_changed("idle", "", False)
            w.passthrough_button.setChecked(True)
            label = w.footer_status_label
            self.assertNotEqual(label.text(), "待機中・パススルー") if language else None
            self.assertLessEqual(label.fontMetrics().horizontalAdvance(label.text()), w.footer_track_widget.width())
            w.passthrough_button.setChecked(False)

    def test_stop_turns_passthrough_off_without_asking(self):
        self.show()
        w = self.window
        w._on_processing_status_changed("running", "", True)
        w.passthrough_button.setChecked(True)
        w.on_stop_clicked()
        self.assertFalse(w.passthrough_button.isChecked())
        self.assertFalse(w.runtime_state["passthrough"])
        self.dialog.assert_not_called()

    def test_session_end_or_error_turns_it_off_but_arming_while_idle_stays(self):
        self.show()
        w = self.window
        for end in ("idle", "error"):
            w._on_processing_status_changed("running", "", True)
            w.passthrough_button.setChecked(True)
            w._on_processing_status_changed("stopping", "", False)
            self.assertTrue(w.passthrough_button.isChecked())
            w._on_processing_status_changed(end, "", False)
            self.assertFalse(w.passthrough_button.isChecked(), end)
        w._on_processing_status_changed("idle", "", False)
        w.passthrough_button.setChecked(True)
        w._on_processing_status_changed("idle", "", False)  # periodic refresh while idle
        self.assertTrue(w.passthrough_button.isChecked())
        w._on_processing_status_changed("loading", "", True)
        w._on_processing_status_changed("running", "", True)
        self.assertTrue(w.passthrough_button.isChecked())


if __name__ == "__main__":
    unittest.main()
