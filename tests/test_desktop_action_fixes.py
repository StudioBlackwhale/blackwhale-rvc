"""UI regressions for short desktops, translated state and model actions."""
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QListWidgetItem, QPushButton

import test_model_settings as fixtures
from mini_mode import MiniWindow
from ui_i18n import SUPPORTED_LANGUAGES, set_language, tr
from widgets import AppMessageDialog


class DesktopActionTests(TestCase):
    def setUp(self):
        f = fixtures.ModelSettingsUiTests()
        f.setUpClass()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.addCleanup(set_language, "ja_JP")
        self.w = f.window
        self.app = f.app
        self.w._skip_startup_actions = True
        self.w.show()
        self.app.processEvents()

    def test_menu_button_follows_selection_without_loading_a_model(self):
        w = self.w
        for ix, code in enumerate(SUPPORTED_LANGUAGES):
            w.on_language_changed(ix, persist=False)
            self.app.processEvents()
            card, other = [w.preset_layout.itemAt(i).widget() for i in range(2)]
            self.assertTrue(card.menu_button.isVisible(), code)
            self.assertFalse(other.menu_button.isVisible())
            self.assertEqual(card.menu_button.accessibleName(), tr("モデルのメニュー"))
            pos = card.menu_button.geometry().center()
            self.assertIs(card.childAt(pos), card.menu_button)
            self.assertFalse(card.name_label.geometry().intersects(card.menu_button.geometry()))
            with patch.object(w, "show_model_menu") as show, patch.object(w, "select_preset") as select:
                QTest.mouseClick(card.menu_button, Qt.LeftButton)
                show.assert_called_once_with("a", card.mapToGlobal(card.menu_button.geometry().bottomLeft()))
                select.assert_not_called()
                self.assertEqual(w.selected_preset_id, "a")
                self.assertIsNone(card._press_position)
        w.select_preset("b")
        self.app.processEvents()
        self.assertFalse(w.preset_layout.itemAt(0).widget().menu_button.isVisible())
        self.assertTrue(w.preset_layout.itemAt(1).widget().menu_button.isVisible())

    def test_route_indicator_and_labels_track_all_modes_in_both_views(self):
        w = self.w
        toggle = w.footer_mode_switch
        mini = MiniWindow(w)
        self.addCleanup(mini.deleteLater)
        self.addCleanup(mini.hide)
        mini.show()
        for index, code in enumerate(SUPPORTED_LANGUAGES):
            w.on_language_changed(index, persist=False)
            for mode in ("both", "raw", "monitor", "off"):
                toggle.set_mode(mode)
                mini.sync()
                self.app.processEvents()
                for key, label, on in (("output", "出力", mode in ("both", "raw")),
                                      ("monitor", "モニタ", mode in ("both", "monitor"))):
                    for btn in (getattr(toggle, key + "_button"), mini.buttons[key]):
                        self.assertEqual(btn.isChecked(), on, (code, mode, key))
                        self.assertEqual(not btn.icon().isNull(), on)
                        self.assertEqual(btn.text(), tr(label))
                        needed = btn.fontMetrics().horizontalAdvance(btn.text()) + 8
                        if on:
                            needed += btn.iconSize().width() + 4
                        self.assertGreaterEqual(btn.width(), needed, (code, mode, key))
        toggle.output_button.click()
        self.assertFalse(toggle.output_button.icon().isNull())

    def test_mini_progress_errors_and_translated_accessible_names(self):
        w = self.w
        mini = MiniWindow(w)
        self.addCleanup(mini.deleteLater)
        self.addCleanup(mini.hide)
        mini.show()
        for index, code in enumerate(SUPPORTED_LANGUAGES):
            with self.subTest(language=code):
                w.on_language_changed(index, persist=False)
                self.assertEqual(w.refresh_devices_button.accessibleName(), tr("オーディオデバイスを更新"))
                w._on_processing_status_changed("loading", "HuBERTを準備しています", True)
                mini.sync()
                self.app.processEvents()
                button = mini.latency_button
                self.assertEqual(button.text(), tr("準備状況"))
                self.assertEqual(button.toolTip(), tr("HuBERTを準備しています"))
                self.assertGreaterEqual(button.width(), button.sizeHint().width())
                w._on_processing_status_changed("error", "Traceback (most recent call last):\n"
                                                "RuntimeError: could not load C:/テスト/demo.pth", False)
                mini.sync()
                self.assertEqual(button.text(), tr("エラー詳細"))
                self.assertGreaterEqual(button.width(), button.sizeHint().width())
                expected = tr("音声処理に失敗しました。詳細はログを確認してください。")
                self.assertEqual(button.toolTip(), expected)
                self.assertEqual(w.processing_detail_label.toolTip(), expected)
                with patch("mini_mode.AppMessageDialog") as popup:
                    button.click()
                    self.assertEqual(popup.call_args.args[1], expected)
                w._on_processing_status_changed("idle", "", False)
                mini.sync()
                self.assertFalse(button.isEnabled())
                self.assertEqual(button.toolTip(), "")

    def test_small_desktop_preserves_caption_status_and_controls(self):
        w = self.w
        w.setMinimumSize(600, 310)
        caption = "Blackwhale RVCv2 Client [DEV v4.0 Py3.14]"
        w.setWindowTitle(caption)
        for width in (659, 776, 900, 1020):
            with self.subTest(width=width):
                w.resize(width, 550)
                self.app.processEvents()
                title = w.title_bar.title
                self.assertLessEqual(title.fontMetrics().horizontalAdvance(title.text()), title.width())
                self.assertEqual(w.windowTitle(), caption)
                if width == 1020:
                    self.assertEqual(title.text(), caption)
                controls = w.footer_control_group.geometry()
                for area in (w.footer_left_zone, w.footer_metrics_group):
                    self.assertTrue(w.footer_frame.rect().contains(area.geometry()))
                    self.assertFalse(controls.intersects(area.geometry()))
                self.assertFalse(w.footer_left_zone.geometry().intersects(w.footer_metrics_group.geometry()))
                self.assertGreaterEqual(w.footer_track_widget.width(), 160)

    def test_single_file_count_follows_language(self):
        from file_mode import PATH_ROLE
        w = self.w
        self.assertTrue(w.enter_file_mode())
        self.addCleanup(w.file_preflight.shutdown)
        item = QListWidgetItem()
        item.setData(PATH_ROLE, "clip.wav")
        w.file_list.addItem(item)
        w._refresh_file_items()
        for code, expected in (("en_US", "1 file"), ("es_ES", "1 archivo"),
                               ("pt_BR", "1 arquivo"), ("de_DE", "1 Datei")):
            w.on_language_changed(SUPPORTED_LANGUAGES.index(code), persist=False)
            self.assertEqual(w.file_count_label.text(), expected)
        w.file_list.clear()
        w._refresh_file_items()
        self.assertEqual(w.file_count_label.text(), "0 Dateien")

    def test_delete_message_keeps_warning_intact_for_long_names(self):
        w = self.w
        w.on_language_changed(SUPPORTED_LANGUAGES.index("ko_KR"), persist=False)
        w._selected_preset()["name"] = "LongName" * 36
        observed = []
        def inspect(dialog):
            dialog.show()
            self.app.processEvents()
            body = dialog.findChild(QLabel, "MessageBody")
            self.assertIn("삭제하지않습니다", "".join(body.text().split()))
            self.assertIn("…", body.text())
            self.assertGreaterEqual(body.height(), body.sizeHint().height())
            self.assertIn(tr("削除"), [b.text() for b in dialog.findChildren(QPushButton)])
            observed.append(True)
            dialog.reject()
            return 0
        with patch.object(AppMessageDialog, "exec", inspect):
            w.delete_selected_preset()
        self.assertEqual(observed, [True])
