"""Keyboard access to model actions and feedback in the file picker's address bar."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QAccessible
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QGridLayout, QLineEdit, QWidget

from dialog_policy import install_dialog_policy
from preset_drag import DragPresetCard
from ui_i18n import SUPPORTED_LANGUAGES, set_language, tr
import test_model_settings as fixtures


class MenuAccessibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        install_dialog_policy()

    def test_keyboard_menu_targets_focused_card_and_does_not_switch_models(self):
        fixture = fixtures.ModelSettingsUiTests()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        w = fixture.window
        w.show()
        w.activateWindow()
        self.app.processEvents()
        first, second = (w.preset_layout.itemAt(i).widget() for i in (0, 1))
        first.setFocus()
        QTest.keyClick(first, Qt.Key_Tab)
        self.assertTrue(second.hasFocus())
        self.assertEqual(QAccessible.queryAccessibleInterface(second).text(QAccessible.Name), 'B')
        with patch.object(w, 'show_model_menu') as show:
            for key, mod in ((Qt.Key_F10, Qt.ShiftModifier), (Qt.Key_Menu, Qt.NoModifier)):
                QTest.keyClick(second, key, mod)
                show.assert_called_once_with('b', second.mapToGlobal(second.rect().center()))
                show.reset_mock()
        self.assertEqual(w.selected_preset_id, 'a')
        QTest.keyClick(second, Qt.Key_Return)
        self.assertEqual(w.selected_preset_id, 'b')

    def test_card_hints_and_import_confirmation_identify_the_target(self):
        fixture = fixtures.ModelSettingsUiTests()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        w = fixture.window
        menu = w.create_model_menu('b')
        self.assertTrue(menu.toolTipsVisible())
        for command in menu.actions():
            if not command.isSeparator():
                self.assertTrue(command.toolTip())
                self.assertNotEqual(command.text(), command.toolTip())
        target = dict(w._target_preset('b'), name='Second model 07')
        with patch('main_window.AppMessageDialog') as ask:
            ask.return_value.exec.return_value = False
            self.assertFalse(w._commit_import(target, 'settings', {}))
        self.assertIn(target['name'], ask.call_args.args[1])
        self.assertEqual(w.selected_preset_id, 'a')

    def test_vertical_navigation_keeps_the_focused_card_in_view(self):
        fixture = fixtures.ModelSettingsUiTests()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        w = fixture.window
        w.show()
        w.activateWindow()
        self.app.processEvents()
        w.presets.extend(dict(id=f'card-{i}', name=f'Model {i}', model_path='test.pth')
                         for i in range(4 * w.preset_columns))
        w.refresh_preset_area()
        self.app.processEvents()
        grid = w.preset_layout
        view = w.preset_scroll.viewport()
        grid.itemAt(0).widget().setFocus()
        for row in range(1, 5):
            QTest.keyClick(self.app.focusWidget(), Qt.Key_Down)
            self.app.processEvents()
            card = grid.itemAtPosition(row, 0).widget()
            self.assertTrue(card.hasFocus())
            self.assertTrue(view.rect().contains(QRect(card.mapTo(view, QPoint()), card.size())))
        self.assertEqual(w.selected_preset_id, 'a')

    def test_arrows_move_focus_only_and_keep_grid_boundaries(self):
        host = QWidget()
        self.addCleanup(host.close)
        grid = QGridLayout(host)
        cards = []
        activated = []
        for index in range(5):
            card = DragPresetCard({'id': str(index), 'name': 'Long model name ' * 4}, index=index, parent=host)
            grid.addWidget(card, index // 2, index % 2)
            card.clicked.connect(activated.append)
            cards.append(card)
        host.show()
        host.activateWindow()
        self.app.processEvents()
        cards[0].setFocus()
        for key, expected in ((Qt.Key_Left, 0), (Qt.Key_Up, 0), (Qt.Key_Right, 1),
                              (Qt.Key_Down, 3), (Qt.Key_Down, 3), (Qt.Key_Left, 2),
                              (Qt.Key_Down, 4), (Qt.Key_Up, 2)):
            QTest.keyClick(self.app.focusWidget(), key)
            self.assertTrue(cards[expected].hasFocus())
        self.assertFalse(activated)
        QTest.keyClick(cards[2], Qt.Key_Space)
        self.assertEqual(activated, ['2'])
        self.assertEqual(cards[2].accessibleName(), 'Long model name ' * 4)

    def test_invalid_location_is_explained_and_recoverable(self):
        with tempfile.TemporaryDirectory() as folder:
            self.addCleanup(set_language, 'ja_JP')
            root = Path(folder)
            child = root / '資料'
            child.mkdir()
            d = QFileDialog()
            d.setOption(QFileDialog.DontUseNativeDialog)
            d.setDirectory(folder)
            d.show()
            d.activateWindow()
            self.addCleanup(d.close)
            self.app.processEvents()
            location = d.findChild(QLineEdit, 'locationEdit')
            style = d._file_dialog_style
            for lang in SUPPORTED_LANGUAGES:
                with self.subTest(language=lang):
                    set_language(lang)
                    style.retranslate()
                    self.assertEqual(location.accessibleName(), tr('場所：'))
                    location.setFocus()
                    location.setText(str(root / 'missing' / 'file.wav'))
                    QTest.keyClick(location, Qt.Key_Return)
                    self.app.processEvents()
                    self.assertEqual(Path(d.directory().absolutePath()), root)
                    self.assertTrue(location.hasSelectedText())
                    self.assertTrue(style.location_error.isVisible())
                    self.assertEqual(style.location_error.text(), location.accessibleDescription())
                    if lang != 'ja_JP':
                        self.assertNotIn('開けません', style.location_error.text())
                    location.setText(str(child))
                    self.assertFalse(style.location_error.isVisible())
                    self.assertFalse(location.accessibleDescription())
                    QTest.keyClick(location, Qt.Key_Return)
                    self.assertEqual(Path(d.directory().absolutePath()), child)
                    d.setDirectory(folder)
            d.close()


if __name__ == '__main__':
    unittest.main()
