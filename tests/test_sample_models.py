"""Bundled sample models: registered once per list, re-added when missing, shown or hidden by a setting."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import test_model_settings as fixtures
import sample_models
from sample_models import is_sample, load_samples, sample_settings, sync_presets
from settings_transfer import FORMAT, decode_transfer
from model_settings import factory_settings

main_window = fixtures.main_window
HIDE_ERROR = "変換中のサンプルモデルは非表示にできません。変換を停止してから変更してください。"


def write_samples(directory, entries=None, create=True):
    directory = Path(directory)
    entries = entries if entries is not None else [
        dict(id="demo", name="Demo voice", folder="demo", model="demo.pth", icon="demo.png",
             parameters={"ピッチ": 16})]
    for entry in entries:
        if create and Path(entry["folder"]).name == entry["folder"]:
            folder = directory / entry["folder"]
            folder.mkdir(parents=True, exist_ok=True)
            if Path(entry["model"]).name == entry["model"]:
                (folder / entry["model"]).write_bytes(b"model")
            if entry.get("icon"):
                (folder / entry["icon"]).write_bytes(b"icon")
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "samples.json").write_text(json.dumps(dict(version=1, samples=entries)), encoding="utf-8")
    return directory


class RepositorySampleTests(unittest.TestCase):
    def test_bundled_manifest_points_to_the_verified_model_and_terms(self):
        samples = load_samples()
        self.assertEqual([sample["id"] for sample in samples], ["tsukuyomi-normal1"])
        sample = samples[0]
        self.assertEqual(sample["name"], "つくよみちゃん")  # Fits on the model card in every language.
        manifest = json.loads((sample_models.SAMPLES_DIR / "samples.json").read_text(encoding="utf-8"))
        entry = manifest["samples"][0]
        digest = hashlib.sha256(Path(sample["model_path"]).read_bytes()).hexdigest()
        self.assertEqual(digest, entry["sha256"])  # The committed file is the official 通常1 model.
        self.assertEqual(sample["parameters"], {"ピッチ": 17})
        # Face graphic for the model card (allowed in-app; never the application icon).
        icon = Path(sample["icon_path"])
        self.assertEqual(icon.name, "icon.png")
        header = icon.read_bytes()[:24]
        self.assertEqual(header[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual((int.from_bytes(header[16:20], "big"), int.from_bytes(header[20:24], "big")), (420, 420))
        folder = Path(sample["model_path"]).parent
        # The model's own ReadMe and terms travel with it, byte-identical to the
        # official archive (no line-ending normalisation; see .gitattributes).
        official = {"ReadMe.txt": "c87d677cce7636a9049c4de5992b68ec6dee9973306f774df2453d9635dfdbcc",
                    "利用規約.txt": "eba2279e68ed94a7e22fc402f86cdcb1371cb4ac7e4bac2be4e506ed5cdd5954"}
        for name, expected in official.items():
            self.assertEqual(hashlib.sha256((folder / name).read_bytes()).hexdigest(), expected, name)


class SampleManifestTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)

    def test_valid_sample_is_loaded_with_absolute_paths(self):
        directory = write_samples(self.root / "samples")
        [sample] = load_samples(directory)
        self.assertEqual(sample["name"], "Demo voice")
        self.assertEqual(Path(sample["model_path"]), directory / "demo" / "demo.pth")
        self.assertEqual(Path(sample["icon_path"]), directory / "demo" / "demo.png")

    def test_missing_or_broken_manifest_means_no_samples(self):
        self.assertEqual(load_samples(self.root / "absent"), [])
        broken = self.root / "broken"
        broken.mkdir()
        (broken / "samples.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(load_samples(broken), [])
        (broken / "samples.json").write_text(json.dumps(dict(version=2, samples=[])), encoding="utf-8")
        self.assertEqual(load_samples(broken), [])

    def test_missing_model_file_is_skipped(self):
        directory = write_samples(self.root / "samples", create=False)
        self.assertEqual(load_samples(directory), [])

    def test_names_can_never_leave_the_samples_folder(self):
        outside = self.root / "outside.pth"
        outside.write_bytes(b"x")
        entries = [dict(id="a", folder="..", model="outside.pth"),
                   dict(id="b", folder="demo", model="../../outside.pth"),
                   dict(id="../c", folder="demo", model="demo.pth")]
        directory = write_samples(self.root / "samples", entries)
        self.assertEqual(load_samples(directory), [])

    def test_missing_icon_is_optional(self):
        directory = write_samples(self.root / "samples", [dict(id="demo", folder="demo", model="demo.pth")])
        [sample] = load_samples(directory)
        self.assertEqual(sample["icon_path"], "")


class SampleSyncTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.samples = load_samples(write_samples(Path(self.tempdir.name) / "samples"))
        self.existing = [dict(id="mine", name="Mine", model_path="mine.pth", index_path="", hotkey="Ctrl+1")]

    def test_missing_sample_is_appended_once(self):
        presets, changed = sync_presets(self.existing, self.samples, "now")
        self.assertTrue(changed)
        self.assertEqual([p["id"] for p in presets], ["mine", "sample-demo"])
        self.assertEqual(presets[0], self.existing[0])
        added = presets[1]
        self.assertEqual((added["bundled"], added["index_path"], added["hotkey"]), ("demo", "", ""))
        again, changed = sync_presets(presets, self.samples, "later")
        self.assertFalse(changed)
        self.assertEqual(again, presets)

    def test_removed_entry_comes_back_and_user_changes_are_kept(self):
        presets, _ = sync_presets([], self.samples, "now")
        presets[0].update(name="Renamed", hotkey="Ctrl+2")
        kept, changed = sync_presets(presets, self.samples, "later")
        self.assertFalse(changed)
        self.assertEqual((kept[0]["name"], kept[0]["hotkey"]), ("Renamed", "Ctrl+2"))
        restored, changed = sync_presets([], self.samples, "later")  # e.g. an older backup was restored
        self.assertTrue(changed)
        self.assertEqual([p["bundled"] for p in restored], ["demo"])

    def test_old_default_name_follows_the_new_default_but_a_custom_name_is_kept(self):
        self.samples[0]["previous_names"] = ["Old demo name"]
        presets, _ = sync_presets([], self.samples, "now")
        presets[0]["name"] = "Old demo name"
        renamed, changed = sync_presets(presets, self.samples, "later")
        self.assertTrue(changed)
        self.assertEqual(renamed[0]["name"], "Demo voice")
        renamed[0]["name"] = "My voice"
        kept, changed = sync_presets(renamed, self.samples, "later")
        self.assertFalse(changed)
        self.assertEqual(kept[0]["name"], "My voice")

    def test_moved_installation_is_re_pointed_but_a_real_custom_file_is_kept(self):
        presets, _ = sync_presets([], self.samples, "now")
        presets[0]["model_path"] = str(Path(self.tempdir.name) / "old-install" / "demo.pth")
        moved, changed = sync_presets(presets, self.samples, "later")
        self.assertTrue(changed)
        self.assertEqual(moved[0]["model_path"], self.samples[0]["model_path"])
        custom = Path(self.tempdir.name) / "custom.png"
        custom.write_bytes(b"icon")
        moved[0]["icon_path"] = str(custom)
        kept, changed = sync_presets(moved, self.samples, "later")
        self.assertFalse(changed)
        self.assertEqual(kept[0]["icon_path"], str(custom))

    def test_identifier_collision_gets_a_new_identifier(self):
        presets, _ = sync_presets([dict(id="sample-demo", name="Not a sample")], self.samples, "now")
        self.assertEqual([p["id"] for p in presets], ["sample-demo", "sample-demo-2"])
        self.assertFalse(is_sample(presets[0]))
        self.assertTrue(is_sample(presets[1]))

    def test_settings_are_factory_values_with_the_sample_pitch(self):
        saved = sample_settings({"ピッチ": 16, "unknown": 3, "音色": "loud"})
        values = saved["values"]
        expected = factory_settings()
        expected["parameters"]["ピッチ"] = 16
        self.assertEqual(values, expected)
        decode_transfer(dict(format=FORMAT, version=1, settings=saved))  # Backup restore accepts it.


class SampleUiTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.samples_dir = write_samples(self.fixture.root / "samples")
        samples_patch = patch.object(sample_models, "SAMPLES_DIR", self.samples_dir)
        samples_patch.start()
        self.addCleanup(samples_patch.stop)
        self.dialogs = MagicMock()
        self.dialogs.return_value.exec.return_value = True
        dialog_patch = patch.object(main_window, "AppMessageDialog", self.dialogs)
        dialog_patch.start()
        self.addCleanup(dialog_patch.stop)
        # Global hotkeys exist only on Windows; use the same fake API as test_global_hotkeys.
        from test_global_hotkeys import FakeApi
        from global_hotkeys import GlobalHotkeys
        hotkeys_patch = patch.object(main_window, "GlobalHotkeys",
                                     lambda parent, **options: GlobalHotkeys(parent, FakeApi(), **options))
        hotkeys_patch.start()
        self.addCleanup(hotkeys_patch.stop)

    def saved(self):
        return json.loads(main_window.PRESETS_PATH.read_text(encoding="utf-8"))

    def cards(self, window):
        return [card.preset_id for card in window.preset_container.findChildren(main_window.PresetCard)
                if card.parent() is not None]

    def hide(self, window, shown=False):
        window.apply_program_preferences(dict(window.program_preferences, show_sample_models=shown),
                                         window.close_to_tray, window.language,
                                         window.wasapi_exclusive_check.isChecked())

    def test_existing_user_gets_the_sample_once_at_the_end(self):
        window = self.fixture.create_window()
        self.assertEqual([p["id"] for p in self.saved()], ["a", "b", "sample-demo"])
        self.assertEqual(window.selected_preset_id, "a")  # The current choice is untouched.
        self.assertEqual(self.cards(window), ["a", "b", "sample-demo"])
        self.fixture.create_window()
        self.assertEqual([p["id"] for p in self.saved()], ["a", "b", "sample-demo"])

    def test_new_user_starts_with_the_sample_selected(self):
        main_window.PRESETS_PATH.unlink()
        main_window.UI_STATE_PATH.unlink()
        window = self.fixture.create_window()
        self.assertEqual(window.selected_preset_id, "sample-demo")
        selected = window._selected_preset()
        self.assertEqual(selected["settings"]["values"]["parameters"]["ピッチ"], 16)

    def test_hiding_keeps_the_entry_but_removes_it_from_lists_and_hotkeys(self):
        window = self.fixture.create_window()
        window.set_model_hotkey("sample-demo", "Ctrl+Alt+F9")
        self.assertIn("sample-demo", window.hotkeys.bindings)
        self.hide(window)
        self.assertEqual(self.cards(window), ["a", "b"])
        self.assertNotIn("sample-demo", window.hotkeys.bindings)
        saved = {p["id"]: p for p in self.saved()}
        self.assertIn("sample-demo", saved)  # Kept with its settings, only hidden.
        self.assertEqual(saved["sample-demo"]["hotkey"], "Ctrl+Alt+F9")
        self.assertFalse(json.loads(main_window.UI_STATE_PATH.read_text(encoding="utf-8"))
                         ["program"]["show_sample_models"])
        from program_settings import ProgramSettingsDialog
        dialog = ProgramSettingsDialog(window)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(set(dialog.model_shortcut_editors), {"a", "b"})
        window.apply_program_preferences(*dialog._values())  # Saving a table without the hidden sample works.
        window.select_preset("sample-demo")
        self.assertEqual(window.selected_preset_id, "a")  # A hidden sample cannot be selected.
        dialog = ProgramSettingsDialog(window)
        self.addCleanup(dialog.deleteLater)
        dialog.model_panel.visibility['sample-demo'].setChecked(True)
        dialog.accept()
        self.assertEqual(self.cards(window), ["a", "b", "sample-demo"])

    def test_hidden_sample_is_not_restored_as_selection_after_restart(self):
        window = self.fixture.create_window()
        window.select_preset("sample-demo")
        window._save_ui_state()
        self.hide(window)
        self.assertIsNone(window.selected_preset_id)
        restarted = self.fixture.create_window()
        self.assertNotEqual(restarted.selected_preset_id, "sample-demo")

    def test_delete_cannot_remove_or_hide_the_sample(self):
        window = self.fixture.create_window()
        before = main_window.PRESETS_PATH.read_bytes()
        window.delete_selected_preset("sample-demo")
        self.dialogs.assert_not_called()
        self.assertEqual(main_window.PRESETS_PATH.read_bytes(), before)
        self.assertIn("sample-demo", [p["id"] for p in self.saved()])
        self.assertEqual(self.cards(window), ["a", "b", "sample-demo"])
        self.assertTrue(window._sample_models_shown())

    def test_edit_sample_is_blocked_before_opening_dialog(self):
        window = self.fixture.create_window()
        with patch.object(main_window, 'ModelPresetDialog') as dialog:
            window.open_edit_model_dialog('sample-demo')
        dialog.assert_not_called()

    def test_sample_context_menu_disables_only_edit_and_delete(self):
        from ui_i18n import tr
        window = self.fixture.create_window()
        for identifier, protected in (('sample-demo', True), ('a', False)):
            menu = window.create_model_menu(identifier)
            self.addCleanup(menu.deleteLater)
            actions = {action.text(): action for action in menu.actions() if not action.isSeparator()}
            for title in ('編集', '削除'):
                self.assertEqual(actions[tr(title)].isEnabled(), not protected)
            for title in ('複製', '非表示', '設定をエクスポート'):
                self.assertTrue(actions[tr(title)].isEnabled())

    def test_sample_identity_is_readonly_in_settings_editor(self):
        from copy import deepcopy
        from model_management import SnapshotEditor, apply_model_edits
        window = self.fixture.create_window()
        preset = window._target_preset('sample-demo')
        editor = SnapshotEditor(preset, 'settings', window)
        self.addCleanup(editor.deleteLater)
        self.assertTrue(editor.name_edit.isReadOnly())
        self.assertFalse(editor.edit_image_button.isEnabled())
        self.assertFalse(editor.preview_avatar.isEnabled())
        self.assertEqual(editor.model_details(), {})
        for key in ('name', 'icon_path'):
            change = {'before': {key: preset.get(key)}, 'after': {key: 'changed'}}
            with self.assertRaises(ValueError):
                apply_model_edits(window.presets, {preset['id']: change})
        settings = deepcopy(preset['settings'])
        settings['values']['parameters']['ピッチ'] = 7
        result = apply_model_edits(window.presets, {preset['id']: {
            'before': {'settings': preset['settings']}, 'after': {'settings': settings}}})
        self.assertEqual(next(p for p in result if p['id'] == preset['id'])['settings'], settings)

    def test_sample_in_use_cannot_be_hidden(self):
        window = self.fixture.create_window()
        window.select_preset("sample-demo")
        window.backend_controller.is_running = True
        with self.assertRaises(ValueError) as raised:
            self.hide(window)
        self.assertEqual(str(raised.exception), HIDE_ERROR)
        self.assertTrue(window._sample_models_shown())
        self.assertEqual(window.selected_preset_id, "sample-demo")

    def test_hiding_a_selected_idle_sample_clears_the_selection_and_preload(self):
        window = self.fixture.create_window()
        window.select_preset("sample-demo")
        controller = window.backend_controller
        controller.is_preloading = True
        controller.stop.side_effect = lambda: setattr(controller, "is_preloading", False)
        controller.reset_mock()
        self.hide(window)
        self.assertIsNone(window.selected_preset_id)
        controller.stop.assert_called_once()

    def test_duplicate_of_a_sample_is_an_ordinary_model(self):
        window = self.fixture.create_window()
        window.duplicate_model("sample-demo")
        samples = [p for p in self.saved() if is_sample(p)]
        self.assertEqual([p["id"] for p in samples], ["sample-demo"])
        self.assertEqual(len(self.saved()), 4)

    def test_protected_model_list_is_never_written(self):
        before = main_window.PRESETS_PATH.read_bytes()
        key = main_window.PRESETS_PATH.resolve()
        main_window._BLOCKED_SETTINGS[key] = (main_window.PRESETS_PATH, None, "test")
        self.addCleanup(main_window._BLOCKED_SETTINGS.pop, key, None)
        self.fixture.create_window()
        self.assertEqual(main_window.PRESETS_PATH.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
