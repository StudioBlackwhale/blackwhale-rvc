import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import test_model_settings as fixtures
from PySide6.QtCore import Qt, QPoint
from PySide6.QtWidgets import QApplication
import main_window
from widgets import PresetCard, MaterialComboBox, SquareCheckBox, DotRadioButton, popup_menu_style
from program_settings import ProgramSettingsDialog, encode_backup
from backup_history import read_document, snapshot_path
from ui_i18n import set_language


class UiRefinementTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.addCleanup(set_language, 'ja_JP')
        self.window = self.fixture.window
        self.app = self.fixture.app

    def dialog(self):
        dialog = ProgramSettingsDialog(self.window)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_card_size_restored_spacing_retained(self):
        self.assertEqual((PresetCard.CARD_WIDTH, PresetCard.CARD_HEIGHT, PresetCard.AVATAR_SIZE), (96, 104, 76))
        self.window.resize(1000, 810)
        self.window.show()
        self.app.processEvents()
        self.assertEqual(self.window.preset_grid_h_gap, 18)
        title = self.window.findChild(main_window.QLabel, 'model_select_title')
        gap = self.window.preset_scroll.y() - (title.mapTo(self.window.preset_scroll.parentWidget(), QPoint(0, title.height())).y())
        self.assertGreaterEqual(gap, 16)
        self.assertAlmostEqual(self.window.restore_settings_button.width(),
                               self.window.save_settings_button.width(), delta=1)

    def test_right_edges_align_in_three_languages(self):
        self.window.show()
        self.window.resize(1000, 810)
        for language in (0, 1, 2):
            self.window.language_combo.setCurrentIndex(language)
            self.app.processEvents()
            def right(widget):
                return widget.mapTo(self.window, QPoint(widget.width(), 0)).x()
            target = right(self.window.audio_output_combo)
            for widget in [*(c for c in self.window.audio_combos if not c.isHidden()),
                           self.window.noise_gate_row.value_box]:  # input gain row is hidden (popup)
                self.assertAlmostEqual(right(widget), target, delta=1)

    def test_snapshot_write_failure_prevents_restore(self):
        identifier = self.window.create_history_backup()
        original = main_window.PRESETS_PATH.read_bytes(), main_window.UI_STATE_PATH.read_bytes()
        with patch.object(main_window.AppMessageDialog, 'exec', return_value=1), \
                patch.object(self.window, 'create_history_backup', side_effect=OSError('disk full')):
            self.assertFalse(self.window.restore_history_backup(identifier))
        self.assertEqual(original, (main_window.PRESETS_PATH.read_bytes(), main_window.UI_STATE_PATH.read_bytes()))
        self.assertFalse(self.window._settings_restart_required)

    def test_model_context_order_style_and_hover(self):
        menu = self.window.create_model_menu('b')
        self.addCleanup(menu.deleteLater)
        self.assertEqual([a.text() for a in menu.actions() if not a.isSeparator()], ['設定をエクスポート','設定をインポート','切り替えショートカットを設定','サンプリング長の推奨','編集','複製','非表示','削除'])
        self.assertIn('QMenu::item:selected', menu.styleSheet())
        self.assertIn('font-weight: 400', menu.styleSheet())
        self.assertEqual(sum(a.isSeparator() for a in menu.actions()), 2)
        self.assertIn('#FFFFFF', menu.styleSheet())

    def test_footer_center_and_avatar_in_all_sizes(self):
        self.window.show()
        self.window.setMinimumWidth(600)
        for width in (760, 940, 1000, 1180, 1440):
            self.window.resize(width, 900)
            self.app.processEvents()
            controls = self.window.footer_control_group
            footer = self.window.footer_frame
            self.assertAlmostEqual(controls.x() + controls.width()/2, footer.width()/2, delta=0.5)
            self.assertFalse(self.window.footer_avatar.isHidden())
            self.assertFalse(controls.geometry().intersects(self.window.footer_metrics_group.geometry()))

    def test_sample_rate_radios_share_row_and_footer_tooltips_removed(self):
        self.window.show()
        self.app.processEvents()
        # The rate-source radios live in Program settings > Audio now.
        dialog = self.dialog()
        dialog.tabs.setCurrentIndex(1)
        dialog.show()
        self.app.processEvents()
        left, right = dialog.sample_model_rate_radio, dialog.sample_device_rate_radio
        self.assertEqual(left.y(), right.y())
        self.assertLess(left.geometry().right(), right.x())
        dialog.reject()
        self.window._on_processing_status_changed('running', 'reason', True)
        self.window._update_footer_route()
        self.assertEqual(self.window.footer_model_label.toolTip(), '')
        self.assertEqual(self.window.footer_status_label.toolTip(), '')

    def test_status_columns_do_not_shift_when_numbers_change(self):
        self.window.show()
        self.window._on_dpdfnet_status_changed('running')
        self.app.processEvents()
        items = [self.window.dpdfnet_status_label, self.window.dpdfnet_processing_label, self.window.dpdfnet_delay_label]
        positions = [item.geometry() for item in items]
        for value in (1, 12, 123, 1234, 12345):
            self.window._on_backend_metrics(1, value, value, value)
            self.app.processEvents()
            self.assertEqual([item.geometry() for item in items], positions)
        for status in ('initialized', 'stopped'):
            self.window._on_dpdfnet_status_changed(status)
            self.assertEqual(self.window.dpdfnet_status_label.text(), '待機中')

    def test_monitor_groups_same_device_names_across_hosts(self):
        self.window.audio_host_apis = [dict(name='MME', index=0), dict(name='WASAPI', index=1)]
        self.window.audio_devices = [dict(name='Speaker', index=1, hostapi=0, max_output_channels=2),
                                    dict(name='Speaker', index=2, hostapi=1, max_output_channels=2),
                                    dict(name='Headset', index=3, hostapi=0, max_output_channels=2)]
        self.window.audio_monitor_combo.setCurrentIndex(0)
        self.window._refresh_audio_device_combos()
        combo = self.window.audio_monitor_combo
        self.assertEqual([combo.itemText(i) for i in range(1, combo.count())],
                         ['Headset [MME]', 'Speaker [MME]', 'Speaker [WASAPI]'])

    def test_current_cross_host_monitor_is_preserved_not_rerouted(self):
        self.window.audio_host_apis = [dict(name='MME', index=0), dict(name='WASAPI', index=1)]
        self.window.audio_devices = [dict(name='Speaker', index=1, hostapi=0, max_output_channels=2),
                                    dict(name='Speaker', index=2, hostapi=1, max_output_channels=2)]
        combo = self.window.audio_monitor_combo
        combo.addItem('Speaker [WASAPI]', dict(name='Speaker', index=2, hostapi_name='WASAPI'))
        combo.setCurrentIndex(combo.count()-1)
        self.window._populate_monitor_devices()
        self.assertEqual(combo.currentData()['index'], 2)
        self.assertEqual(combo.currentData()['hostapi_name'], 'WASAPI')
        self.assertFalse(hasattr(self.window, 'audio_monitor_host_combo'))
        self.assertEqual(combo.count(), 3)  # Both APIs, plus Unselected.

    def test_settings_reuse_controls_and_shortcut_column_has_room(self):
        dialog = self.dialog()
        self.assertIsInstance(dialog.close_exit_radio, DotRadioButton)
        self.assertIsInstance(dialog.close_tray_radio, DotRadioButton)
        self.assertIsInstance(dialog.language_combo, MaterialComboBox)
        self.assertIsInstance(dialog.enabled_check, SquareCheckBox)
        self.assertGreaterEqual(dialog.model_shortcut_table.columnWidth(1), 220)

    def test_history_creates_unique_snapshots_and_preserves_unsaved_pitch(self):
        self.fixture.general_row().set_value(9)
        first = self.window.create_history_backup()
        second = self.window.create_history_backup()
        self.assertNotEqual(first, second)
        records = self.window.history_backups()
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]['id'], second)
        document = read_document(snapshot_path(self.window._history_directory(), first))
        key = self.fixture.general_row().title
        self.assertEqual(document['ui_state']['parameters'][key], 9)
        self.assertNotIn('settings', document['presets'][0])
        self.assertNotIn('settings', self.window.presets[0])

    def test_history_restore_creates_before_restore_snapshot(self):
        identifier = self.window.create_history_backup()
        self.fixture.general_row().set_value(-4)
        with patch.object(main_window.AppMessageDialog, 'exec', return_value=1):
            self.assertTrue(self.window.restore_history_backup(identifier))
        self.assertEqual(len(self.window.history_backups()), 2)
        self.assertEqual(self.window.history_backups()[0]['reason'], '復元前')
        self.assertFalse(self.window._settings_restart_required)
        self.assertTrue(self.window.centralWidget().isEnabled())

    def test_restore_cancel_does_not_create_snapshot(self):
        identifier = self.window.create_history_backup()
        with patch.object(main_window.AppMessageDialog, 'exec', return_value=0):
            self.assertFalse(self.window.restore_history_backup(identifier))
        self.assertEqual(len(self.window.history_backups()), 1)

    def test_history_path_escape_rejected_and_corruption_does_not_hide_good_rows(self):
        identifier = self.window.create_history_backup()
        with self.assertRaises(ValueError):
            snapshot_path(self.window._history_directory(), '../presets.json')
        bad = self.window._history_directory() / 'broken.json'
        bad.write_text('{', encoding='utf-8')
        self.assertEqual([r['id'] for r in self.window.history_backups()], [identifier])
        self.assertTrue(bad.exists())

    def test_preview_all_languages_and_running_layout(self):
        output = Path(os.environ['TEMP']).parent / 'refinement-preview'
        output.mkdir(exist_ok=True)
        self.window.presets += [dict(id=f'preview-{i}', name=f'Model {i}', model_path='', icon_path='') for i in range(12)]
        self.window.refresh_preset_area()
        self.window.create_history_backup()
        self.window.show()
        for language in (0, 1, 2):
            self.window.language_combo.setCurrentIndex(language)
            self.window.resize(1000, 810)
            self.window._on_dpdfnet_status_changed('running')
            self.window._on_backend_metrics(123, 123, 123, 1234)
            self.app.processEvents()
            self.window.grab().save(str(output / f'main-{language}.png'))
            dialog = self.dialog()
            dialog.show()
            for tab in range(dialog.tabs.count()):
                dialog.tabs.setCurrentIndex(tab)
                self.app.processEvents()
                dialog.grab().save(str(output / f'settings-{language}-{tab}.png'))
            dialog.reject()
