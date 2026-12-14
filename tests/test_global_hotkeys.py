import ctypes
from ctypes import wintypes
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

import test_model_settings as fixtures
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QDialog
import main_window
from global_hotkeys import GlobalHotkeys, parse_hotkey, WM_HOTKEY
from hotkey_dialog import HotkeyDialog
from ui_i18n import set_language, tr


class FakeApi:
    def __init__(self):
        self.active = {}
        self.blocked = set()

    def register(self, identifier, modifiers, vk):
        chord = (modifiers, vk)
        if chord in self.blocked or chord in self.active.values():
            raise ValueError("ホットキーを登録できません。他のアプリとの競合を確認してください。")
        self.active[identifier] = chord

    def unregister(self, identifier):
        self.active.pop(identifier, None)


class HotkeyManagerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ModelSettingsUiTests.setUpClass()

    def setUp(self):
        self.api = FakeApi()
        self.manager = GlobalHotkeys(api=self.api)
        self.addCleanup(self.manager.close)

    def test_parse_normalizes_and_maps_windows_keys(self):
        self.assertEqual(parse_hotkey("Ctrl+Alt+1"), ("Ctrl+Alt+1", 3, 49))
        self.assertEqual(parse_hotkey("Ctrl+Shift+F24"), ("Ctrl+Shift+F24", 6, 0x87))
        self.assertEqual(parse_hotkey(""), ("", 0, 0))

    def test_development_disabled_shortcuts_never_reserve_keys(self):
        self.manager.inert_while_paused = True
        self.manager.set_paused(True)
        with patch.object(self.api, 'register', wraps=self.api.register) as register:
            self.manager.load([dict(id='model', hotkey='Ctrl+Alt+1'), dict(id='app:pause', hotkey='Ctrl+Alt+2')])
            self.manager.replace_all({'model': 'Ctrl+Alt+3', 'app:pause': 'Ctrl+Alt+4'})
            self.manager.suspend()
            self.manager.resume()
            register.assert_not_called()
        self.assertEqual(len(self.manager.bindings), 2)
        self.manager.set_paused(False)
        self.assertEqual(len(self.api.active), 2)
        self.manager.set_paused(True)
        self.assertFalse(self.api.active)

    def test_rejects_unmodified_multistroke_reserved_and_corrupt_keys(self):
        for text in ("A", "Shift+A", "Meta+A", "Ctrl+F12", "Ctrl+Delete", "Ctrl+A, Ctrl+B", "garbage", 42):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_hotkey(text)

    def test_duplicate_and_os_conflict_preserve_old_binding(self):
        self.manager.assign("a", "Ctrl+Alt+1")
        self.manager.assign("b", "Ctrl+Alt+2")
        before = deepcopy(self.manager.bindings)
        with self.assertRaises(ValueError):
            self.manager.assign("b", "Ctrl+Alt+1")
        self.api.blocked.add((3, 51))
        with self.assertRaises(ValueError):
            self.manager.assign("a", "Ctrl+Alt+3")
        self.assertEqual(self.manager.bindings, before)
        self.assertEqual(len(self.api.active), 2)

    def test_persistence_failure_releases_candidate_and_preserves_old(self):
        self.manager.assign("a", "Ctrl+Alt+1")
        before = dict(self.manager.bindings)
        def fail(text):
            raise OSError("disk full")
        with self.assertRaises(OSError):
            self.manager.assign("a", "Ctrl+Alt+2", fail)
        self.assertEqual(self.manager.bindings, before)
        self.assertEqual(set(self.api.active), {before["a"][0]})
        with self.assertRaises(OSError):
            self.manager.assign("a", "", fail)
        self.assertEqual(self.manager.bindings, before)

    def test_replace_clear_close_and_stale_messages(self):
        self.manager.assign("a", "Ctrl+Alt+1")
        old = self.manager.bindings["a"][0]
        self.manager.assign("a", "Ctrl+Alt+2")
        self.assertFalse(self.manager.dispatch(old))
        self.manager.assign("a", "")
        self.assertFalse(self.api.active)
        self.manager.assign("b", "Ctrl+Alt+3")
        self.manager.close()
        self.manager.close()
        self.assertFalse(self.api.active)

    def test_native_message_dispatch_uses_registered_id_only(self):
        self.manager.assign("a", "Ctrl+Alt+1")
        received = []
        self.manager.activated.connect(received.append)
        msg = wintypes.MSG()
        msg.message = WM_HOTKEY
        msg.wParam = self.manager.bindings["a"][0]
        handled, _ = self.manager.filter.nativeEventFilter(b"windows_dispatcher_MSG", ctypes.addressof(msg))
        self.assertTrue(handled)
        self.assertEqual(received, ["a"])
        msg.wParam = 999
        self.assertFalse(self.manager.filter.nativeEventFilter(b"windows_dispatcher_MSG", ctypes.addressof(msg))[0])

    def test_startup_keeps_valid_keys_and_reports_bad_and_conflicting_keys(self):
        self.manager.load([{"id": "a", "hotkey": "Ctrl+Alt+1"},
                           {"id": "b", "hotkey": "Ctrl+Alt+1"},
                           {"id": "c", "hotkey": [1]}, {"id": "d"}])
        self.assertEqual(set(self.manager.bindings), {"a"})
        self.assertEqual(set(self.manager.errors), {"b", "c"})

    def test_editor_suspends_capture_and_resumes_without_duplicate_registration(self):
        self.manager.assign("a", "Ctrl+Alt+1")
        self.manager.suspend()
        self.assertFalse(self.api.active)
        self.assertFalse(self.manager.dispatch(self.manager.bindings["a"][0]))
        self.manager.assign("a", "Ctrl+Alt+2")
        self.manager.resume()
        self.assertEqual(len(self.api.active), 1)
        self.assertTrue(self.manager.dispatch(self.manager.bindings["a"][0]))

    def test_resume_conflict_is_visible_and_does_not_dispatch(self):
        self.manager.assign("a", "Ctrl+Alt+1")
        self.manager.suspend()
        self.api.blocked.add((3, 49))
        self.manager.resume()
        self.assertIn("a", self.manager.errors)
        self.assertFalse(self.manager.dispatch(self.manager.bindings["a"][0]))


class HotkeyUiTests(unittest.TestCase):
    def setUp(self):
        self.patch = patch.object(main_window, "GlobalHotkeys", lambda parent, **options: GlobalHotkeys(parent, FakeApi(), **options))
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, "ja_JP")
        self.window = self.fixture.window

    def fire(self, model):
        self.window.hotkeys.dispatch(self.window.hotkeys.bindings[model][0])
        self.fixture.app.processEvents()

    def test_background_switch_restores_model_settings_and_preserves_globals(self):
        self.fixture.general_row().set_value(3)
        self.fixture.save()
        self.window.select_preset("b")
        self.fixture.general_row().set_value(-5)
        self.fixture.save()
        self.window.set_model_hotkey("a", "Ctrl+Alt+1")
        self.window.set_model_hotkey("b", "Ctrl+Alt+2")
        self.window.monitor_volume_spin.setValue(-9)
        self.window.backend_controller.is_running = True
        self.window.hide()
        self.fire("a")
        self.assertEqual(self.window.selected_preset_id, "a")
        self.assertEqual(self.fixture.general_row().value_box.value(), 3)
        self.assertFalse(self.window.isVisible())
        self.assertEqual(self.window.monitor_volume_spin.value(), -9)
        self.fire("b")
        self.assertEqual(self.fixture.general_row().value_box.value(), -5)
        self.assertEqual(self.window.backend_controller.update.call_args.args[0]["model_path"], "b.pth")

    def test_save_hotkey_does_not_dispatch_and_survives_restart_and_save(self):
        controller = self.window.backend_controller
        controller.is_running = True
        controller.reset_mock()
        self.window.set_model_hotkey("a", "Ctrl+Alt+1")
        controller.update.assert_not_called()
        controller.preload.assert_not_called()
        with patch.object(main_window.AppMessageDialog, "exec", return_value=1):
            self.window.on_save_preset_clicked()
        restarted = self.fixture.create_window()
        self.assertEqual(restarted.hotkeys.bindings["a"][1], "Ctrl+Alt+1")
        self.assertNotIn("hotkey", restarted._selected_preset()["settings"]["values"])

    def test_failed_save_preserves_disk_memory_and_registration(self):
        self.window.set_model_hotkey("a", "Ctrl+Alt+1")
        before = deepcopy(self.window.presets)
        disk = main_window.PRESETS_PATH.read_bytes()
        binding = self.window.hotkeys.bindings["a"]
        with patch.object(main_window, "_atomic_write_json", side_effect=OSError("denied")), self.assertRaises(OSError):
            self.window.set_model_hotkey("a", "Ctrl+Alt+2")
        self.assertEqual(self.window.presets, before)
        self.assertEqual(main_window.PRESETS_PATH.read_bytes(), disk)
        self.assertEqual(self.window.hotkeys.bindings["a"], binding)

    def test_current_model_key_does_not_discard_unsaved_values(self):
        self.window.set_model_hotkey("a", "Ctrl+Alt+1")
        self.fixture.general_row().set_value(8)
        with patch.object(self.window, "select_preset") as select:
            self.fire("a")
            select.assert_not_called()
        self.assertEqual(self.fixture.general_row().value_box.value(), 8)

    def test_modal_blocks_and_loading_accepts_latest_selection(self):
        self.window.set_model_hotkey("b", "Ctrl+Alt+2")
        dialog = QDialog(self.window)
        dialog.setModal(True)
        dialog.show()
        self.fire("b")
        self.assertEqual(self.window.selected_preset_id, "a")
        dialog.close()
        for attr in ("is_starting", "is_preloading"):
            setattr(self.window.backend_controller, attr, True)
            self.fire("b")
            self.assertEqual(self.window.selected_preset_id, "b")
            setattr(self.window.backend_controller, attr, False)
            self.window.select_preset("a")
        dialog.deleteLater()

    def test_delete_and_shutdown_release_keys(self):
        self.window.set_model_hotkey("a", "Ctrl+Alt+1")
        with patch.object(main_window.AppMessageDialog, "exec", return_value=1):
            self.window.delete_selected_preset()
        self.assertFalse(self.window.hotkeys.api.active)
        self.window.set_model_hotkey("b", "Ctrl+Alt+2")
        self.window.close()
        self.assertFalse(self.window.hotkeys.api.active)

    def test_editor_validation_localization_and_clear(self):
        self.window.language_combo.setCurrentIndex(1)
        dialog = HotkeyDialog(self.window._selected_preset(), lambda text: self.window.set_model_hotkey("a", text), parent=self.window)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.windowTitle(), "모델 전환 단축키")
        dialog.editor.setKeySequence(QKeySequence("A"))
        dialog.accept()
        self.assertIn("Ctrl", dialog.error_label.text())
        self.assertEqual(dialog.result(), 0)
        dialog.editor.setKeySequence(QKeySequence("Ctrl+Alt+1"))
        dialog.accept()
        self.assertEqual(dialog.result(), 1)
        self.window.set_model_hotkey("a", "")
        self.assertFalse(self.window.hotkeys.bindings)
        saved = json.loads(main_window.PRESETS_PATH.read_text(encoding="utf-8"))
        self.assertEqual(saved[0]["hotkey"], "")

    def test_model_shortcut_is_in_context_menu_not_toolbar(self):
        self.assertFalse(hasattr(self.window, "hotkey_button"))
        menu = self.window.create_model_menu("b")
        self.addCleanup(menu.deleteLater)
        self.assertEqual(len([a for a in menu.actions() if not a.isSeparator()]), 8)
        with patch.object(self.window, "open_hotkey_dialog") as opened:
            menu.deleteLater()
            menu = self.window.create_model_menu("b")
            # Pick the entry by its label; the menu order changes as items are added.
            next(a for a in menu.actions() if a.text() == tr("切り替えショートカットを設定")).trigger()
            opened.assert_called_once_with("b")
        self.assertEqual(self.window.selected_preset_id, "a")
        menu.deleteLater()

