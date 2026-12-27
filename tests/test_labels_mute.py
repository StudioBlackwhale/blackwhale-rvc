"""Renamed rows (with saved-key migration), tooltips, driver label, mute buttons, slider widths."""
import dataclasses
import json
import unittest
from unittest.mock import patch

import numpy as np

import test_model_settings as fixtures
import test_output_fanout as fanout_tests
import realtime_backend as backend
from model_settings import encode_settings, factory_settings, migrate_parameters, restore_settings
from settings_transfer import decode_transfer, encode_transfer
from widgets import LinkedSliderRow
from ui_i18n import SUPPORTED_LANGUAGES

main_window = fixtures.main_window



def title_fits(row):
    """A title fits on one line, or (wrapping titles) within the row height."""
    label = row.title_label
    if label.wordWrap():
        return label.heightForWidth(label.width()) <= label.height()
    return label.fontMetrics().horizontalAdvance(label.text()) <= label.width()

class RenamedParameterTests(unittest.TestCase):
    OLD = {"ノイズゲート": -50, "ピッチ": 3, "声の太さ": -0.4, "Index使用率": 0.2, "モデル音量": 0.3,
           "サンプリング長": 0.25, "プロセス数": 4, "フェードイン/アウト": 0.05, "追加推論時間": 2.5}

    def test_migration_maps_old_names_and_keeps_new_ones(self):
        migrated = migrate_parameters(self.OLD)
        self.assertEqual((migrated["音色"], migrated["音量バランス"], migrated["サンプリング長さ"]), (-0.4, 0.3, 0.25))
        for old in ("声の太さ", "モデル音量", "サンプリング長"):
            self.assertNotIn(old, migrated)
        self.assertEqual(migrate_parameters({"音色": 0.5, "声の太さ": -0.5})["音色"], 0.5)
        self.assertIn("声の太さ", self.OLD)  # input untouched

    def test_saved_model_settings_and_exports_keep_their_values(self):
        values = dict(factory_settings(), parameters=dict(self.OLD))
        restored = restore_settings({"version": 1, "values": values}, factory_settings())
        self.assertEqual((restored["parameters"]["音色"], restored["parameters"]["音量バランス"]), (-0.4, 0.3))
        old_export = {"format": "newrvc-model-settings", "version": 1, "settings": {"version": 1, "values": values}}
        decoded = decode_transfer(old_export)
        self.assertEqual(decoded["values"]["parameters"]["音量バランス"], 0.3)
        self.assertIn("声の太さ", old_export["settings"]["values"]["parameters"])  # caller's document untouched
        self.assertIn("音色", encode_transfer(dict(factory_settings()))["settings"]["values"]["parameters"])

    def test_backend_reads_new_and_legacy_names(self):
        with self.subTest("legacy"):
            state = {"parameters": {"声の太さ": -0.4, "モデル音量": 0.3}}
            self.assertEqual(self._formant_and_mix(state), (-0.4, 0.3))
        with self.subTest("current"):
            state = {"parameters": {"音色": 0.6, "音量バランス": 0.7}}
            self.assertEqual(self._formant_and_mix(state), (0.6, 0.7))

    def _formant_and_mix(self, state):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / "m.pth"
            model.touch()
            settings = backend.RealtimeSettings.from_state(dict(
                state, model_path=str(model), audio_input="Mic", audio_output="Main"))
        return settings.formant, settings.rms_mix_rate


class LabelUiTests(unittest.TestCase):
    def setUp(self):
        from ui_i18n import set_language
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, "ja_JP")
        self.window = self.fixture.window
        self.app = self.fixture.app

    def row(self, title):
        return next(r for r in self.window.findChildren(LinkedSliderRow) if r.title == title)

    def test_renamed_rows_have_explanatory_tooltips(self):
        for title in ("音色", "音量バランス"):
            self.assertTrue(self.row(title).title_label.toolTip())
        self.window.language_combo.setCurrentIndex(1)
        self.assertEqual(self.row("音色").title_label.text(), "음색")
        self.assertEqual(self.row("音量バランス").title_label.text(), "음량 밸런스")
        self.assertIn("포먼트", self.row("音色").title_label.toolTip())

    def test_driver_label_replaces_device(self):
        from PySide6.QtWidgets import QLabel
        labels = [w for w in self.window.audio_combo_grid.findChildren(QLabel) if w.text() == "ドライバー"]
        self.assertEqual(len(labels), 1)
        self.assertIn("ASIO", labels[0].toolTip())

    def test_old_saved_ui_state_keeps_renamed_values(self):
        state = json.loads(main_window.UI_STATE_PATH.read_text(encoding="utf-8"))
        state["parameters"] = {"声の太さ": -0.4, "モデル音量": 0.3}
        main_window.UI_STATE_PATH.write_text(json.dumps(state), encoding="utf-8")
        window = self.fixture.create_window()
        values = window._slider_values()
        self.assertAlmostEqual(values["音色"], -0.4)
        self.assertAlmostEqual(values["音量バランス"], 0.3)

    def test_volume_and_performance_sliders_share_length_and_edges(self):
        # Gains moved into the click-volume popups, so the performance rows line up with
        # each other and end at the device dropdowns' right edge (like the noise gate row).
        w = self.window
        w.resize(1180, 900)
        w.show()
        for language in range(len(SUPPORTED_LANGUAGES)):
            w.language_combo.setCurrentIndex(language)
            self.app.processEvents()
            x = lambda widget: widget.mapTo(w, widget.rect().topLeft()).x()
            # Hidden rows are the saved data behind 追加コンテキスト.
            rows = [r for r in w.performance_card_frame.findChildren(LinkedSliderRow) if not r.isHidden()]
            self.assertTrue(rows)
            combo = w.audio_input_combo
            right = x(combo) + combo.width()
            gate = w.noise_gate_row.value_box
            self.assertEqual(x(gate) + gate.width(), right)
            first = rows[0]
            for row in rows:
                self.assertEqual(row.slider.width(), first.slider.width())
                self.assertEqual(x(row.slider), x(first.slider))
                self.assertEqual(x(row.value_box), x(first.value_box))
                self.assertEqual(x(row.value_box) + row.value_box.width(), right)
                self.assertLessEqual(x(row.slider) + row.slider.width(), x(row.value_box))
                self.assertTrue(title_fits(row), row.title_label.text())
            # The vocoder row under フェード starts at the slider rows' title column.
            fade = next(row for row in rows if row.title == 'フェード長')
            self.assertEqual(x(w.vocoder_check), x(fade.title_label))

    def test_padded_volume_targets_in_main_and_mini(self):
        # Mute now lives in the popups; the speaker buttons keep the padded 32x30 hit target.
        from PySide6.QtCore import Qt, QPoint
        from PySide6.QtTest import QTest
        from widgets import MuteButton
        w = self.window
        w._skip_startup_actions = True
        w.show()
        self.app.processEvents()
        w.enter_mini_mode()
        self.app.processEvents()
        mini = w._mini_window
        self.addCleanup(mini.hide)
        buttons = list(w.device_volume_buttons.values()) + [mini.volume_button]
        for button in buttons:
            self.assertIsInstance(button, MuteButton)
            self.assertEqual((button.width(), button.height()), (32, 30))
            for point in (QPoint(1, 1), QPoint(30, 1), QPoint(1, 28), QPoint(30, 28)):
                QTest.mouseClick(button, Qt.LeftButton, pos=point)
                self.assertTrue(button.panel.isVisible())
                QTest.mouseClick(button, Qt.LeftButton, pos=point)
                self.assertFalse(button.panel.isVisible())
        w.leave_mini_mode()

    def test_audio_layout_at_supported_sizes_and_preview(self):
        import os
        from pathlib import Path
        from theme_manager import set_dark
        self.addCleanup(set_dark, False)
        w = self.window
        w.show()
        output = Path(os.environ['TEMP']).parent / 'mute-layout-preview'
        output.mkdir(exist_ok=True)
        for size in ((1020, 720), (1180, 900), (1600, 1000)):
            w.resize(*size)
            self.app.processEvents()
            for index, language in enumerate(SUPPORTED_LANGUAGES):
                w.language_combo.setCurrentIndex(index)
                self.app.processEvents()
                # Volume rows keep the mute-button clearance and share one slider length.
                widths = {row.slider.width() for row in w._global_slider_rows()}
                self.assertEqual(len(widths), 1)
                for row in w._global_slider_rows():
                    self.assertLessEqual(row.width(), w.audio_combo_grid.width())
                for row in w.performance_card_frame.findChildren(LinkedSliderRow):
                    if not row.isHidden():
                        self.assertTrue(title_fits(row), row.title_label.text())
                if size == (1020, 720):
                    for dark in (False, True):
                        set_dark(dark)
                        self.app.processEvents()
                        for name in ('audio', 'performance'):
                            getattr(w, name + '_card_frame').grab().save(str(output / f'{name}-{language}-{dark}.png'))

    def test_mute_buttons_reach_runtime_state_and_are_not_saved(self):
        w = self.window
        controller = w.backend_controller
        controller.is_running = True
        for name in ("input", "output", "monitor"):
            getattr(w, name + "_mute_button").setChecked(True)
            self.assertTrue(controller.update.call_args.args[0][name + "_muted"])
        self.assertTrue(w._save_ui_state())
        saved = json.loads(main_window.UI_STATE_PATH.read_text(encoding="utf-8"))
        for name in ("input", "output", "monitor"):
            self.assertNotIn(name + "_muted", saved)
        reopened = self.fixture.create_window()
        self.assertFalse(reopened.output_mute_button.isChecked())


class MuteBackendTests(unittest.TestCase):
    setUp = fanout_tests.FanoutTests.setUp
    process = fanout_tests.FanoutTests.process

    def test_monitor_mute_is_zero_monitor_volume(self):
        state = {"model_path": self.settings.model_path, "audio_input": "Mic", "audio_output": "Main",
                 "monitor_volume": 0.8}
        self.assertEqual(backend.RealtimeSettings.from_state(state).monitor_volume, 0.8)
        self.assertEqual(backend.RealtimeSettings.from_state(dict(state, monitor_muted=True)).monitor_volume, 0.0)
        muted = backend.RealtimeSettings.from_state(dict(state, input_muted=True, output_muted=True))
        self.assertTrue(muted.input_muted and muted.output_muted)
        self.assertFalse(backend._settings_need_restart(self.settings, muted))

    def test_input_mute_silences_processing_input(self):
        seen = []
        self.engine._process_rvc_block.side_effect = lambda audio, settings: (
            seen.append(audio.copy()) or np.repeat(audio[:, None], 2, axis=1))
        self.settings.monitor_enabled = False
        self.settings.input_muted = True
        self.settings.input_gain_db = 20.0
        self.process()
        np.testing.assert_array_equal(seen[0], 0)

    def test_output_mute_keeps_monitor(self):
        self.engine.sync_monitor()
        self.settings.output_muted = True
        np.testing.assert_array_equal(self.process(), 0)
        tapped = np.empty((16, 2), dtype=np.float32)
        self.engine.monitor_output._callback(tapped, 16, None, None)
        np.testing.assert_array_equal(tapped, 2)


if __name__ == "__main__":
    unittest.main()
