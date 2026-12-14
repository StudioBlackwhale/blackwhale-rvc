"""Removing a model registration while audio uses it."""
import json
import unittest
from unittest.mock import MagicMock, patch

import test_model_settings as fixtures

main_window = fixtures.main_window
REFUSAL = "変換中のモデルは削除できません。変換を停止してから削除してください。"


class DeleteActiveModelTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.window = self.fixture.window
        self.controller = self.window.backend_controller
        self.dialogs = MagicMock()
        self.dialogs.return_value.exec.return_value = True  # confirm every prompt
        dialog_patch = patch.object(main_window, "AppMessageDialog", self.dialogs)
        dialog_patch.start()
        self.addCleanup(dialog_patch.stop)
        self.assertEqual(self.window.selected_preset_id, "a")

    def saved_ids(self):
        return [item["id"] for item in json.loads(main_window.PRESETS_PATH.read_text(encoding="utf-8"))]

    def messages(self):
        return [call.args[1] for call in self.dialogs.call_args_list]

    def assert_refused(self):
        self.assertEqual(self.messages(), [REFUSAL])
        self.assertEqual([item["id"] for item in self.window.presets], ["a", "b"])
        self.assertEqual(self.saved_ids(), ["a", "b"])
        self.assertEqual(self.window.selected_preset_id, "a")
        self.controller.update.assert_not_called()
        self.controller.stop.assert_not_called()

    def test_converting_model_cannot_be_removed(self):
        self.controller.is_running = True
        self.controller.reset_mock()
        self.window.delete_selected_preset("a")
        self.assert_refused()

    def test_starting_model_cannot_be_removed(self):
        self.controller.is_starting = True
        self.controller.reset_mock()
        self.window.delete_selected_preset("a")
        self.assert_refused()

    def test_conversion_started_while_confirming_is_refused(self):
        def start_during_confirmation():
            self.controller.is_running = True
            return True
        self.dialogs.return_value.exec.side_effect = start_during_confirmation
        self.controller.reset_mock()
        self.window.delete_selected_preset("a")
        self.assertEqual(self.messages()[-1], REFUSAL)
        self.assertEqual(self.saved_ids(), ["a", "b"])
        self.assertEqual(self.window.selected_preset_id, "a")

    def test_other_model_can_be_removed_while_converting(self):
        self.controller.is_running = True
        self.controller.reset_mock()
        self.window.delete_selected_preset("b")
        self.assertNotIn(REFUSAL, self.messages())
        self.assertEqual(self.saved_ids(), ["a"])
        self.assertEqual(self.window.selected_preset_id, "a")
        for call in self.controller.update.call_args_list:
            self.assertTrue(call.args[0]["model_path"])  # never an empty selection

    def test_preloading_model_is_removed_and_preload_cancelled_quietly(self):
        self.controller.is_preloading = True

        def stop():
            self.controller.is_preloading = False
        self.controller.stop.side_effect = stop
        self.controller.reset_mock()
        self.window.delete_selected_preset("a")
        self.assertNotIn(REFUSAL, self.messages())
        self.assertEqual(self.saved_ids(), ["b"])
        self.assertIsNone(self.window.selected_preset_id)
        self.controller.stop.assert_called_once()
        self.controller.update.assert_not_called()

    def test_idle_model_is_removed_without_touching_the_backend(self):
        self.controller.reset_mock()
        self.window.delete_selected_preset("a")
        self.assertEqual(self.saved_ids(), ["b"])
        self.assertIsNone(self.window.selected_preset_id)
        self.controller.stop.assert_not_called()
        self.controller.update.assert_not_called()


if __name__ == "__main__":
    unittest.main()
