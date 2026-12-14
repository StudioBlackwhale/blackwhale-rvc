"""Model menu 非表示 and 設定 > 一般 「すべて再表示」 (hidden models stay in presets.json)."""
import json
import unittest
from unittest.mock import patch

import test_model_settings as fixtures
from program_settings import ProgramSettingsDialog
from ui_i18n import set_language
from preset_drag import DragPresetCard as PresetCard

main_window = fixtures.main_window


class _ModelListFixture(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.w, self.app = self.fixture.window, self.fixture.app
        self.messages = []
        replacement = patch.object(main_window.AppMessageDialog, 'exec',
                                   lambda dialog: self.messages.append(dialog.windowTitle()) or 1)
        replacement.start()
        self.addCleanup(replacement.stop)

    def saved(self):
        return {p['id']: p for p in json.loads(main_window.PRESETS_PATH.read_text(encoding='utf-8'))}

    def cards(self, window=None):
        window = window or self.w
        return sorted(card.preset_id for card in window.preset_container.findChildren(PresetCard)
                      if card.parent() is not None)

    def trigger(self, model_id, title='非表示'):
        menu = self.w.create_model_menu(model_id)
        self.addCleanup(menu.deleteLater)
        next(a for a in menu.actions() if a.text() == title).trigger()


class HideModelTests(_ModelListFixture):
    def test_menu_hides_other_model_and_keeps_its_entry(self):
        self.trigger('b')
        self.assertIs(self.saved()['b']['hidden'], True)
        self.assertEqual(self.saved()['a'].get('extra'), 'keep')
        self.assertEqual([p['id'] for p in self.w._visible_presets()], ['a'])
        self.app.processEvents()
        self.assertEqual(self.cards(), ['a'])
        self.assertEqual(self.w.selected_preset_id, 'a')
        self.assertEqual(self.w._hidden_model_count(), 1)
        self.assertEqual(self.messages, [])  # no hotkey: hidden without asking

    def test_hiding_the_selected_model_clears_the_selection_and_stops_a_preload(self):
        controller = self.w.backend_controller
        controller.is_preloading = True
        self.w.hide_model('a')
        self.assertIsNone(self.w.selected_preset_id)
        controller.stop.assert_called()
        self.w.select_preset('a')  # hidden models cannot be selected
        self.assertIsNone(self.w.selected_preset_id)

    def test_model_in_use_is_not_hidden(self):
        self.w.backend_controller.is_running = True
        before = main_window.PRESETS_PATH.read_bytes()
        self.w.hide_model('a')
        self.assertEqual(self.messages, ['モデルの非表示'])
        self.assertEqual(main_window.PRESETS_PATH.read_bytes(), before)
        self.assertEqual(self.w.selected_preset_id, 'a')

    def test_model_with_hotkey_asks_first_and_preserves_the_key(self):
        self.w.presets[1]['hotkey'] = 'Ctrl+Alt+1'
        with patch.object(main_window.AppMessageDialog, 'exec', lambda dialog: 0):
            self.w.hide_model('b')
        self.assertNotIn('hidden', self.saved()['b'])
        with patch.object(self.w.hotkeys, 'remove') as removed:
            self.w.hide_model('b')
        removed.assert_called_once_with('b')
        self.assertEqual((self.saved()['b']['hidden'], self.saved()['b']['hotkey']), (True, 'Ctrl+Alt+1'))

    def test_hidden_model_stays_hidden_after_restart(self):
        self.w.hide_model('b')
        window = self.fixture.create_window()
        self.app.processEvents()
        self.assertEqual([p['id'] for p in window._visible_presets()], ['a'])
        self.assertEqual(self.cards(window), ['a'])

    def test_duplicate_is_never_hidden(self):
        self.w.presets[1]['hidden'] = True
        self.w.duplicate_model('b')
        copy = [p for p in self.w.presets if p['id'] not in ('a', 'b')][0]
        self.assertNotIn('hidden', copy)


class ShowHiddenModelsTests(_ModelListFixture):
    def dialog(self):
        dialog = ProgramSettingsDialog(self.w)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_individual_visibility_replaces_the_show_all_row(self):
        dialog = self.dialog()
        self.assertFalse(hasattr(dialog, 'show_hidden_button'))
        self.assertTrue(dialog.tabs.widget(2).isAncestorOf(dialog.model_panel))
        self.assertTrue(all(box.isChecked() for box in dialog.model_panel.visibility.values()))

    def test_show_model_applies_on_save_only(self):
        self.w.hide_model('b')
        dialog = self.dialog()
        self.assertFalse(dialog.model_panel.visibility['b'].isChecked())
        initial = dialog._values()
        dialog.model_panel.visibility['b'].click()
        self.assertTrue(dialog.model_panel.visibility['b'].isChecked())
        self.assertNotEqual(dialog._values(), initial)  # counts as an unsaved change
        self.assertIs(self.saved()['b']['hidden'], True)  # nothing written before 保存
        dialog.accept()
        self.assertNotIn('hidden', self.saved()['b'])
        self.assertEqual([p['id'] for p in self.w._visible_presets()], ['a', 'b'])
        self.app.processEvents()
        self.assertEqual(self.cards(), ['a', 'b'])

    def test_closing_without_saving_keeps_models_hidden(self):
        self.w.hide_model('b')
        dialog = self.dialog()
        dialog.model_panel.visibility['b'].click()
        with patch.object(ProgramSettingsDialog, '_ask_save_changes', return_value=2):
            dialog.reject()
        self.assertIs(self.saved()['b']['hidden'], True)
        self.assertEqual([p['id'] for p in self.w._visible_presets()], ['a'])

    def test_korean_labels(self):
        self.w.hide_model('b')
        set_language('ko_KR')
        dialog = self.dialog()
        self.assertEqual(dialog.model_panel.table.horizontalHeaderItem(1).text(), '표시')
        self.assertFalse(dialog.model_panel.visibility['b'].isChecked())
        menu = self.w.create_model_menu('a')
        self.addCleanup(menu.deleteLater)
        self.assertIn('숨기기', [a.text() for a in menu.actions()])


if __name__ == '__main__':
    unittest.main()
