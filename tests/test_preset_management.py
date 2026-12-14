from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

import test_model_settings as fixtures
from PySide6.QtCore import Qt, QPoint, QPointF, QEvent
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
import main_window
import preset_drag
from settings_transfer import encode_transfer, decode_transfer
from model_settings import factory_settings, snapshot
from ui_i18n import set_language
from widgets import ModelPresetDialog


class PresetManagementTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, "ja_JP")
        self.window = self.fixture.window
        self.path = self.fixture.root / "settings.json"

    def confirm_import(self, accepted=1):
        with patch.object(main_window.AppMessageDialog, "exec", return_value=accepted):
            return self.window.import_model_settings(self.path)

    def test_reorder_persists_without_selecting_or_losing_unsaved_settings(self):
        self.fixture.general_row().set_value(8)
        before = self.window._collect_runtime_state()
        records = deepcopy(self.window.presets)
        controller = self.window.backend_controller
        controller.is_running = True
        controller.reset_mock()
        self.window.reorder_presets("b", "a", False)
        self.assertEqual(self.window.presets, [records[1], records[0]])
        self.assertEqual(self.window._collect_runtime_state(), before)
        controller.update.assert_not_called()
        controller.preload.assert_not_called()
        restarted = self.fixture.create_window()
        self.assertEqual([p["id"] for p in restarted.presets], ["b", "a"])
        self.window.reorder_presets("b", "a", True)
        self.assertEqual(self.window.presets, records)

    def test_failed_reorder_keeps_order_selection_and_disk(self):
        before = deepcopy(self.window.presets)
        disk = main_window.PRESETS_PATH.read_bytes()
        with patch.object(main_window, "_atomic_write_json", side_effect=OSError("denied")), patch.object(main_window, "AppMessageDialog"):
            self.window.reorder_presets("b", "a", False)
        self.assertEqual(self.window.presets, before)
        self.assertEqual(main_window.PRESETS_PATH.read_bytes(), disk)
        self.assertEqual(self.window.selected_preset_id, "a")

    def test_noop_and_invalid_reorders_do_not_write(self):
        with patch.object(main_window, "_atomic_write_json") as write:
            self.window.reorder_presets("a", "a", False)
            self.window.reorder_presets("missing", "b", True)
            self.window.reorder_presets("a", "b", False)
            write.assert_not_called()

    def test_click_selects_on_release_and_drag_moves_without_selecting(self):
        self.window.show()
        self.fixture.app.processEvents()
        card = self.window.preset_container.findChildren(preset_drag.DragPresetCard)[1]
        QTest.mousePress(card, Qt.LeftButton, pos=QPoint(20, 20))
        self.assertEqual(self.window.selected_preset_id, "a")
        fake_drag = MagicMock()
        def dropped(action):
            card._drop_target = ("a", False)
            return Qt.MoveAction
        fake_drag.exec.side_effect = dropped
        move = QMouseEvent(QEvent.MouseMove, QPointF(60, 50), QPointF(60, 50), Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
        with patch.object(preset_drag, "QDrag", return_value=fake_drag):
            card.mouseMoveEvent(move)
        self.assertEqual([p["id"] for p in self.window.presets], ["b", "a"])
        self.assertEqual(self.window.selected_preset_id, "a")
        self.fixture.app.processEvents()
        card = next(c for c in self.window.preset_container.findChildren(preset_drag.DragPresetCard) if c.preset_id == "b")
        QTest.mouseClick(card, Qt.LeftButton, pos=QPoint(20, 20))
        self.assertEqual(self.window.selected_preset_id, "b")

    def test_cancelled_drag_keeps_selection_and_order(self):
        card = self.window.preset_container.findChildren(preset_drag.DragPresetCard)[1]
        QTest.mousePress(card, Qt.LeftButton, pos=QPoint(20, 20))
        fake = MagicMock()
        fake.exec.return_value = Qt.IgnoreAction
        move = QMouseEvent(QEvent.MouseMove, QPointF(60, 50), QPointF(60, 50), Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
        with patch.object(preset_drag, "QDrag", return_value=fake):
            card.mouseMoveEvent(move)
        QTest.mouseRelease(card, Qt.LeftButton, pos=QPoint(60, 50))
        self.assertEqual(self.window.selected_preset_id, "a")
        self.assertEqual([p["id"] for p in self.window.presets], ["a", "b"])

    def test_drop_target_before_after_end_and_foreign_drag_rejection(self):
        self.window.show()
        self.fixture.app.processEvents()
        grid = self.window.preset_container
        cards = grid.findChildren(preset_drag.DragPresetCard)
        rect = cards[0].geometry()
        self.assertEqual(grid.target_at(rect.topLeft()), (cards[0], False))
        self.assertEqual(grid.target_at(rect.topRight()), (cards[0], True))
        self.assertEqual(grid.target_at(QPoint(0, cards[-1].geometry().bottom() + 20)), (cards[-1], True))
        event = MagicMock()
        event.source.return_value = None
        grid.dragEnterEvent(event)
        event.ignore.assert_called_once()
        grid._target = (cards[0], False)
        self.window.refresh_preset_area()
        self.assertIsNone(grid._target)

    def test_icon_clear_updates_preview_without_deleting_image_or_committing_on_cancel(self):
        path = Path(main_window.__file__).with_name("app_icon.ico")
        self.window._selected_preset()["icon_path"] = str(path)
        dialog = ModelPresetDialog("edit", deepcopy(self.window._selected_preset()), self.window)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.preview_avatar.pixmap.isNull())
        with patch('widgets.AppMessageDialog') as confirm:
            confirm.return_value.exec.return_value = True
            dialog.edits["icon_path"].choose_button.click()
            confirm.assert_called_once()
        self.assertEqual(dialog.data()["icon_path"], "")
        self.assertTrue(dialog.preview_avatar.pixmap.isNull())
        dialog.reject()
        self.assertEqual(self.window._selected_preset()["icon_path"], str(path))
        self.assertTrue(path.exists())

    def test_drag_edge_scrolls_multirow_grid_and_indicator_stops_on_exit(self):
        self.window.presets.extend({"id": str(i), "name": str(i)} for i in range(16))
        self.window.refresh_preset_area()
        self.window.show()
        self.fixture.app.processEvents()
        viewport = self.window.preset_scroll.viewport()
        bar = self.window.preset_scroll.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        with patch.object(preset_drag.QCursor, "pos", return_value=viewport.mapToGlobal(QPoint(20, viewport.height() - 2))):
            self.window.preset_container._scroll_drag()
        self.assertGreater(bar.value(), 0)
        self.window.preset_container._scroll_timer.start()
        self.window.preset_container.clear_drop_indicator()
        self.assertFalse(self.window.preset_container._scroll_timer.isActive())

    def test_icon_save_failure_preserves_original_metadata(self):
        self.window._selected_preset()["icon_path"] = "keep.png"
        before = deepcopy(self.window.presets)
        dialog = MagicMock(action="save")
        dialog.exec.return_value = 1
        dialog.data.return_value = {"name": "A", "icon_path": "", "model_path": "a.pth", "index_path": "a.index"}
        with patch.object(main_window, "ModelPresetDialog", return_value=dialog), patch.object(
            main_window, "_atomic_write_json", side_effect=OSError("denied")
        ), patch.object(main_window, "AppMessageDialog"):
            self.window.open_edit_model_dialog()
        self.assertEqual(self.window.presets, before)

    def test_saved_icon_removal_preserves_snapshot_and_does_not_dispatch(self):
        self.fixture.save()
        self.window._selected_preset()["icon_path"] = "old.png"
        before_settings = deepcopy(self.window._selected_preset()["settings"])
        data = {key: self.window._selected_preset().get(key, "") for key in ("name", "icon_path", "model_path", "index_path")}
        data["icon_path"] = ""
        dialog = MagicMock(action="save")
        dialog.exec.return_value = 1
        dialog.data.return_value = data
        controller = self.window.backend_controller
        controller.is_running = True
        controller.reset_mock()
        with patch.object(main_window, "ModelPresetDialog", return_value=dialog):
            self.window.open_edit_model_dialog()
        self.assertEqual(self.window._selected_preset()["icon_path"], "")
        self.assertEqual(self.window._selected_preset()["settings"], before_settings)
        self.assertEqual(self.fixture.create_window()._selected_preset()["icon_path"], "")
        controller.update.assert_not_called()
        controller.preload.assert_not_called()

    def test_export_current_values_excludes_globals_and_does_not_save_model(self):
        self.fixture.general_row().set_value(6)
        before = deepcopy(self.window.presets)
        controller = self.window.backend_controller
        controller.reset_mock()
        self.window.export_model_settings(self.path)
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(decode_transfer(saved)["values"], snapshot(self.window._collect_runtime_state()))
        self.assertEqual(self.window.presets, before)
        self.assertNotIn("audio_output", saved["settings"]["values"])
        self.assertNotIn("hotkey", saved["settings"]["values"])
        controller.update.assert_not_called()

    def test_roundtrip_import_other_model_saves_and_dispatches_once(self):
        self.fixture.general_row().set_value(-7)
        self.window.export_model_settings(self.path)
        self.window.select_preset("b")
        self.window.monitor_volume_spin.setValue(-12)
        other = deepcopy(self.window.presets[0])
        controller = self.window.backend_controller
        controller.is_running = True
        controller.reset_mock()
        self.assertTrue(self.confirm_import())
        self.assertEqual(self.fixture.general_row().value_box.value(), -7)
        self.assertEqual(self.window.monitor_volume_spin.value(), -12)
        self.assertEqual(self.window.presets[0], other)
        controller.update.assert_called_once()
        self.window._save_ui_state()
        restarted = self.fixture.create_window()
        self.assertEqual(restarted.selected_preset_id, "b")
        self.assertEqual(self.fixture.general_row(restarted).value_box.value(), -7)

    def test_cancel_and_failed_import_preserve_previous_values(self):
        self.window.export_model_settings(self.path)
        self.fixture.general_row().set_value(4)
        state = self.window._collect_runtime_state()
        presets = deepcopy(self.window.presets)
        disk = main_window.PRESETS_PATH.read_bytes()
        self.assertFalse(self.confirm_import(0))
        with patch.object(main_window, "_atomic_write_json", side_effect=OSError("denied")), self.assertRaises(OSError):
            self.confirm_import()
        self.assertEqual(self.window.presets, presets)
        self.assertEqual(self.window._collect_runtime_state(), state)
        self.assertEqual(main_window.PRESETS_PATH.read_bytes(), disk)

    def test_corrupt_and_out_of_range_import_rejected_without_changes(self):
        good = encode_transfer(factory_settings())
        cases = [[], {}, dict(good, version=True), dict(good, version=2)]
        for value in (float("nan"), 99, "12", True, 0.5):
            bad = deepcopy(good)
            bad["settings"]["values"]["parameters"]["ピッチ"] = value
            cases.append(bad)
        state = self.window._collect_runtime_state()
        for document in cases:
            self.path.write_text(json.dumps(document), encoding="utf-8")
            with self.subTest(document=document), self.assertRaises(ValueError):
                self.confirm_import()
            self.assertEqual(self.window._collect_runtime_state(), state)

    def test_import_unknown_fields_and_incomplete_settings_rejected(self):
        for edit in (lambda v: v.update(audio_input="wrong"), lambda v: v.pop("algorithm")):
            document = encode_transfer(factory_settings())
            edit(document["settings"]["values"])
            with self.assertRaises(ValueError):
                decode_transfer(document)

    def test_file_actions_live_in_context_menu_and_target_clicked_model(self):
        self.assertFalse(hasattr(self.window, "export_settings_button"))
        self.assertFalse(hasattr(self.window, "import_settings_button"))
        menu = self.window.create_model_menu("b")
        self.addCleanup(menu.deleteLater)
        self.assertEqual(len([a for a in menu.actions() if not a.isSeparator()]), 8)
        self.assertEqual(self.window.selected_preset_id, "a")
        self.window.clear_selected_preset()
        self.assertFalse(self.window.save_settings_button.isEnabled())

