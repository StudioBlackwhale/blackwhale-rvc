"""Regression scenarios from the independent 2026-11-01 code review."""
import json
from dataclasses import replace
import tempfile
from pathlib import Path
from copy import deepcopy
import unittest
from unittest.mock import patch, MagicMock
import numpy as np
import main_window as ui
import realtime_backend as backend
import test_model_settings as fixtures
from test_output_fanout import FakeAudio
from rvc_ui_layout_prototype.monitor_output import MonitorOutput
from ui_i18n import set_language, tr


class SettingsRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path, self.legacy = self.root / 'state.json', self.root / 'legacy.json'
        self.addCleanup(ui._BLOCKED_SETTINGS.clear)

    def test_corrupt_file_is_backed_up_and_cannot_be_overwritten(self):
        original = b'{broken json'
        self.path.write_bytes(original)
        self.assertEqual(ui._load_json_with_migration(self.path, self.legacy, {}), {})
        with self.assertRaises(OSError):
            ui._atomic_write_json(self.path, {})
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(next(self.root.glob('*.recovery-*')).read_bytes(), original)

    def test_temporary_read_error_also_blocks_writes(self):
        self.path.write_text('{"keep":1}')
        with patch.object(Path, 'read_text', side_effect=PermissionError('locked')):
            ui._load_json_with_migration(self.path, self.legacy, {})
        with self.assertRaises(OSError):
            ui._atomic_write_json(self.path, {})
        self.assertEqual(json.loads(self.path.read_text()), {'keep': 1})

    def test_broken_legacy_blocks_migration_destination(self):
        self.legacy.write_bytes(b'\xff')
        ui._load_json_with_migration(self.path, self.legacy, {})
        with self.assertRaises(OSError):
            ui._atomic_write_json(self.path, {})
        self.assertFalse(self.path.exists())
        self.assertEqual(self.legacy.read_bytes(), b'\xff')

    def test_wrong_top_level_type_is_not_silently_overwritten(self):
        self.path.write_text('[]')
        ui._load_json_with_migration(self.path, self.legacy, {})
        with self.assertRaises(OSError):
            ui._atomic_write_json(self.path, {})

    def test_missing_file_can_be_created(self):
        self.assertEqual(ui._load_json_with_migration(self.path, self.legacy, {}), {})
        ui._atomic_write_json(self.path, {'ok': 1})
        self.assertEqual(json.loads(self.path.read_text()), {'ok': 1})


class ReviewUiTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.ModelSettingsUiTests.setUpClass.__func__)
    setUp = fixtures.ModelSettingsUiTests.setUp
    create_window = fixtures.ModelSettingsUiTests.create_window
    destroy_windows = fixtures.ModelSettingsUiTests.destroy_windows

    def test_cancel_delete_preserves_settings_hotkeys_and_selection(self):
        presets = deepcopy(self.window.presets)
        selected = self.window.selected_preset_id
        disk = ui.PRESETS_PATH.read_bytes()
        with patch.object(ui, 'AppMessageDialog') as dialog, patch.object(self.window.hotkeys, 'remove') as remove:
            dialog.return_value.exec.return_value = 0
            self.window.delete_selected_preset()
            self.assertTrue(dialog.call_args.kwargs['confirm'])
            remove.assert_not_called()
        self.assertEqual(self.window.presets, presets)
        self.assertEqual(self.window.selected_preset_id, selected)
        self.assertEqual(ui.PRESETS_PATH.read_bytes(), disk)

    def test_accepted_delete_removes_only_selected_registration(self):
        selected = self.window.selected_preset_id
        with patch.object(ui.AppMessageDialog, 'exec', return_value=1), patch.object(self.window.hotkeys, 'remove') as remove:
            self.window.delete_selected_preset()
            remove.assert_called_once_with(selected)
        self.assertNotIn(selected, [p['id'] for p in self.window.presets])
        self.assertEqual(json.loads(ui.PRESETS_PATH.read_text()), self.window.presets)

    def test_narrow_footer_controls_stay_inside_and_do_not_overlap(self):
        for width in (620, 760, 900, 1100):
            self.window._layout_footer(width, 'compact')
            frame = self.window.footer_frame
            control = self.window.footer_control_group.geometry()
            metrics = self.window.footer_metrics_group.geometry()
            self.assertGreaterEqual(control.left(), 0)
            self.assertLessEqual(control.right(), frame.width())
            self.assertLessEqual(metrics.bottom(), frame.height())
            self.assertFalse(control.intersects(metrics))


class MonitorReviewTests(unittest.TestCase):
    def test_prepared_engine_applies_live_controls_without_loading_or_opening(self):
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / 'mock.pth'
            model.touch()
            index = Path(folder) / 'voice.index'
            index.touch()
            old = backend.RealtimeSettings.from_state({'model_path': str(model), 'index_path': str(index),
                                                     'audio_input': 'Mic', 'audio_output': 'Main'})
            engine = backend.HeadlessRealtimeEngine()
            engine.settings = old
            engine.rvc = MagicMock(adaptive_f0_runtime=None)
            # A real prepare records the model file identity next to the settings signature.
            engine._prepared_file_signature = backend._model_file_signatures(old)
            latest = replace(old, pitch=7, formant=1.2, index_rate=.3, threhold=-42)
            with patch.object(engine, 'prepare') as prepare, patch.object(engine, 'start_stream') as start:
                engine.update_settings(latest, prepared=True)
                prepare.assert_not_called()
                start.assert_not_called()
            engine.rvc.change_key.assert_called_once_with(7)
            engine.rvc.change_formant.assert_called_once_with(1.2)
            engine.rvc.change_index_rate.assert_called_once_with(.3)
            self.assertEqual(engine.settings.threhold, -42)
            self.assertTrue(engine.is_prepared_for(latest))

    def test_deferred_monitor_memory_is_bounded(self):
        m = MonitorOutput(FakeAudio(), 1, 48000, 480, low_latency=True)
        self.addCleanup(m.close)
        m.set_enabled(True)
        with m._lock:
            for i in range(20):
                m.feed(np.full(m._capacity * 2, i / 32, dtype=np.float32))
        queued = m._pending.queue
        self.assertEqual((len(queued), queued.maxlen), (3, 3))
        for i, (_, _, samples, cue) in enumerate(queued, start=17):
            self.assertTrue(samples.flags.owndata)
            self.assertEqual(len(samples), m._capacity)
            np.testing.assert_array_equal(samples, i / 32)
        # Evictions are confirmed by the consumer using sequence numbers.
        out = np.empty((480, 2), dtype=np.float32)
        m._callback(out, 480, None, None)
        self.assertFalse(queued)
        self.assertEqual(m.dropped_blocks, 17)
        self.assertEqual(m.queue_dropped_samples, 17 * m._capacity)
        self.assertEqual(m.dropped_samples, 2 * m._capacity)
        np.testing.assert_array_equal(out, 19 / 32)

    def test_disabling_monitor_discards_deferred_audio(self):
        m = MonitorOutput(FakeAudio(), 1, 48000, 480, low_latency=True)
        self.addCleanup(m.close)
        m.set_enabled(True)
        with m._lock:
            m.feed(np.ones(20, dtype=np.float32))
        m.set_enabled(False)
        m.set_enabled(True)
        out = np.empty((20, 2), dtype=np.float32)
        m._callback(out, 20, None, None)
        np.testing.assert_array_equal(out, 0)

    def test_actual_device_disconnect_still_reports_error(self):
        engine = backend.HeadlessRealtimeEngine()
        engine._running = engine._stream_started = True
        engine.stream = MagicMock(active=False)
        with patch.object(engine, '_queue_runtime_error') as error:
            engine.check_output_health()
            error.assert_called_once()

    def test_contended_feed_keeps_owned_copy_and_order(self):
        m = MonitorOutput(FakeAudio(), 1, 48000, 480, low_latency=True)
        self.addCleanup(m.close)
        m.set_enabled(True)
        source = np.arange(12, dtype=np.float32)
        with m._lock:
            m.feed(source)
        source[:] = -1  # Reused caller buffer must not mutate queued data.
        m.feed(np.full(3, 20, dtype=np.float32))
        out = np.empty((15, 2), dtype=np.float32)
        m._callback(out, 15, None, None)
        np.testing.assert_array_equal(out[:, 0], np.r_[np.arange(12), [20]*3])
        self.assertEqual(m.deferred_blocks, 2)  # every block is queued for the callback
        self.assertEqual(m.dropped_blocks, 0)

    def test_monitor_callback_drains_deferred_block_without_another_feed(self):
        m = MonitorOutput(FakeAudio(), 1, 48000, 480, low_latency=True)
        self.addCleanup(m.close)
        m.set_enabled(True)
        with m._lock:
            m.feed(np.ones(20, dtype=np.float32))
        out = np.empty((20, 2), dtype=np.float32)
        m._callback(out, 20, None, None)
        np.testing.assert_array_equal(out, 1)

    def test_stop_racing_health_check_does_not_report_disconnect(self):
        engine = backend.HeadlessRealtimeEngine()
        engine._running = engine._stream_started = True
        class ClosingStream:
            @property
            def active(self):
                engine.stream = None
                engine._running = False
                raise RuntimeError('closed during check')
        engine.stream = ClosingStream()
        with patch.object(engine, '_queue_runtime_error') as error:
            engine.check_output_health()
            error.assert_not_called()


class ReviewTranslationTests(unittest.TestCase):
    def test_shortcut_name_changes_without_changing_japanese(self):
        self.addCleanup(set_language, 'ja_JP')
        for language, expected in (('ko_KR', '단축키'), ('en_US', 'Shortcut'), ('ja_JP', 'ホットキー')):
            set_language(language)
            self.assertEqual(tr('ホットキー'), expected)

    def test_new_prompts_and_device_hint_are_translated(self):
        self.addCleanup(set_language, 'ja_JP')
        for language in ('ko_KR', 'en_US'):
            set_language(language)
            for text in ('モデル登録の削除', '設定ファイルの保護', 'オーディオ更新',
                         '入力デバイスが見つかりません: AG06\nオーディオの更新ボタンを押して、デバイスを選び直してください。'):
                self.assertNotEqual(tr(text), text)

