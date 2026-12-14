import os
import sys
import threading
import time
import importlib.util
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'rvc_ui_layout_prototype')]
from PySide6.QtCore import QCoreApplication
import realtime_backend as b

class FakeEngine:
    def __init__(self):
        self.is_running = False
        self._cancel_event = threading.Event()
        self._prepared_signature = None
        self.dpdfnet_status = 'disabled'
        self.adaptive_f0_status = 'disabled'
        self._closing_stream = False
        self.entered = threading.Event()
        self.release_load = threading.Event()
        self.calls = []
        self.block = 'A'
        self.ignore_cancel = False
        self.fail = False
        self.concurrent = 0
        self.max_concurrent = 0
        self.settings = None
        self.stream_starts = 0
    def stop(self):
        self._cancel_event.set()
        self.is_running = False
        return True
    def begin_operation(self):
        self._cancel_event.clear()
    def is_prepared_for(self, settings):
        return False  # This fake always executes its load to exercise cancellation.
    def prepare(self, settings, warmup=True):
        self.calls.append(settings.model_path)
        self.concurrent += 1
        self.max_concurrent = max(self.max_concurrent, self.concurrent)
        try:
            if settings.model_path == self.block:
                self.entered.set()
                if not self.release_load.wait(3):
                    raise RuntimeError('test timeout')
                if self.fail:
                    raise RuntimeError('old load failed')
            if self._cancel_event.is_set() and not self.ignore_cancel:
                return False
            self._prepared_signature = (settings.model_path,)
            self.settings = settings
            return True
        finally:
            self.concurrent -= 1
    def start(self, settings):
        ok = self.prepare(settings)
        self.is_running = ok
        return ok
    def sample_accounting_snapshot(self):
        return {}
    def start_stream(self):
        self.stream_starts += 1
        self.is_running = not self._cancel_event.is_set()
        return self.is_running
    def update_settings(self, settings, *, prepared=False):
        self.settings = settings
    def release(self):
        pass

class LatestModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])
    def setUp(self):
        self.signature = patch.object(b, '_settings_signature', lambda s: (s.model_path,))
        self.signature.start()
        self.addCleanup(self.signature.stop)
        self.c = b.RealtimeBackendController()
        self.c._metrics_timer.stop()
        self.c.engine = self.e = FakeEngine()
        self.c.refresh_processing_status = MagicMock()
        self.c._diagnostic_snapshot = MagicMock(return_value={})
        self.c._diagnostics = MagicMock()
        self.c._diagnostics.bind.side_effect = lambda f, request: f
        self.events = []
        self.c.preloaded.connect(lambda: self.events.append('prepared'))
        self.c.started.connect(lambda: self.events.append('started'))
        self.c.error.connect(lambda e: self.events.append('error:' + e))
        self.c.preload_error.connect(lambda e: self.events.append('error:' + e))
    def tearDown(self):
        self.e.release_load.set()
        self.c.shutdown(2)
        self.app.processEvents()
    def submit(self, model, convert=False):
        self.c._submit_model_request(SimpleNamespace(model_path=model), convert=convert)
    def wait_done(self):
        limit = time.monotonic() + 3
        while self.c._model_worker_active and time.monotonic() < limit:
            time.sleep(.005)
        self.assertFalse(self.c._model_worker_active)
        self.app.processEvents()
    def begin_a(self, convert=False):
        self.submit('A', convert)
        self.assertTrue(self.e.entered.wait(1))
    def test_rapid_a_b_c_loads_only_a_and_c(self):
        self.begin_a()
        self.submit('B')
        self.submit('C')
        self.assertTrue(self.e._cancel_event.is_set())
        self.e.release_load.set()
        self.wait_done()
        self.assertEqual(self.e.calls, ['A', 'C'])
        self.assertEqual(self.events, ['prepared'])
        self.assertEqual(self.e.max_concurrent, 1)

    def test_invalid_new_selection_cancels_active_and_pending_load(self):
        self.e.ignore_cancel = True
        self.begin_a(True)
        self.submit('B', True)
        with patch.object(b.RealtimeSettings, 'from_state', side_effect=b.BackendError('invalid C')):
            self.c.update({'model_path': 'C'})
        self.e.release_load.set()
        self.wait_done()
        self.assertEqual(self.e.calls, ['A'])
        self.assertFalse(self.e.is_running)
        self.assertEqual(self.events, ['error:invalid C'])

    def test_invalid_update_reports_error_and_cancels_delayed_restart(self):
        old = SimpleNamespace(model_path='A')
        self.e.settings = old
        self.e.is_running = True
        self.c._pending_restart_settings = SimpleNamespace(model_path='B')
        self.c._restart_timer.start()
        with patch.object(b.RealtimeSettings, 'from_state', side_effect=b.BackendError('invalid C')):
            self.c.update({'model_path': 'C'})
        self.assertIs(self.e.settings, old)
        self.assertTrue(self.e.is_running)
        self.assertIsNone(self.c._pending_restart_settings)
        self.assertFalse(self.c._restart_timer.isActive())
        self.assertEqual(self.events, ['error:invalid C'])
        self.e.is_running = False

    def test_invalid_start_and_preload_retire_older_requests(self):
        for method in ('start', 'preload'):
            with self.subTest(method=method):
                self.e.entered.clear()
                self.e.release_load.clear()
                self.begin_a()
                self.events.clear()
                with patch.object(b.RealtimeSettings, 'from_state', side_effect=b.BackendError('invalid')):
                    getattr(self.c, method)({'model_path': 'missing.pth'})
                self.e.release_load.set()
                self.wait_done()
                self.assertEqual(self.events, ['error:invalid'])

    def test_invalid_update_invalidates_already_queued_success(self):
        self.e.block = ''
        self.submit('B', True)
        self.c._thread.join(1)
        with patch.object(b.RealtimeSettings, 'from_state', side_effect=b.BackendError('invalid C')):
            self.c.update({'model_path': 'C'})
        self.app.processEvents()
        self.assertEqual(self.events, ['error:invalid C'])
        self.assertEqual(self.e.settings.model_path, 'B')
        self.e.is_running = False
    def test_late_success_cannot_win_over_new_selection(self):
        self.e.ignore_cancel = True
        self.begin_a(True)
        self.submit('C', True)
        self.e.release_load.set()
        self.wait_done()
        self.assertEqual(self.e._prepared_signature, ('C',))
        self.assertEqual(self.events, ['started'])
    def test_old_failure_does_not_report_error_for_new_model(self):
        self.e.fail = True
        self.begin_a()
        self.submit('C')
        self.e.release_load.set()
        self.wait_done()
        self.assertEqual(self.events, ['prepared'])
    def test_stop_discards_pending_and_no_automatic_restart(self):
        self.begin_a(True)
        self.submit('C', True)
        self.c.stop()
        self.e.release_load.set()
        self.wait_done()
        self.assertEqual(self.e.calls, ['A'])
        self.assertFalse(self.e.is_running)
        self.assertEqual(self.events, [])
    def test_identical_request_does_not_cancel_active_load(self):
        self.begin_a()
        self.submit('A')
        self.assertFalse(self.e._cancel_event.is_set())
        self.e.release_load.set()
        self.wait_done()
        self.assertEqual(self.e.calls, ['A'])
    def test_queued_qt_notification_is_ignored_after_new_selection(self):
        self.e.block = ''
        self.submit('A')
        self.c._thread.join(1)
        self.submit('C')
        self.c._thread.join(1)
        self.app.processEvents()
        self.assertEqual(self.events, ['prepared'])
        self.assertEqual(self.e._prepared_signature, ('C',))
    def test_preload_replacement_keeps_start_intent(self):
        self.begin_a(True)
        settings = SimpleNamespace(model_path='C')
        with patch.object(b.RealtimeSettings, 'from_state', return_value=settings):
            self.c.preload({'model_path': 'C'})
        self.e.release_load.set()
        self.wait_done()
        self.assertTrue(self.e.is_running)
        self.assertEqual(self.events, ['started'])
    def test_active_failure_is_reported(self):
        self.e.fail = True
        self.begin_a()
        self.e.release_load.set()
        self.wait_done()
        self.assertEqual(self.events, ['error:old load failed'])

    def test_start_promotes_preload_without_second_load(self):
        self.begin_a()
        self.submit('A', True)
        self.assertFalse(self.e._cancel_event.is_set())
        self.e.release_load.set()
        self.wait_done()
        self.assertEqual(self.e.calls, ['A'])
        self.assertEqual(self.e.stream_starts, 1)
        self.assertEqual(self.events, ['started'])

    def test_stop_then_same_model_start_is_not_deduplicated(self):
        self.begin_a(True)
        self.c.stop()
        self.assertFalse(self.c.is_starting)
        self.assertFalse(self.c.is_preloading)
        self.submit('A', True)
        self.e.release_load.set()
        self.wait_done()
        self.assertEqual(self.e.calls, ['A', 'A'])
        self.assertTrue(self.e.is_running)
        self.assertEqual(self.events, ['started'])

    def test_live_controls_merge_into_preload_and_start(self):
        self.begin_a()
        self.c._submit_model_request(SimpleNamespace(model_path='A', pitch=7), convert=True)
        self.assertFalse(self.e._cancel_event.is_set())
        self.e.release_load.set()
        self.wait_done()
        self.assertEqual(self.e.calls, ['A'])
        self.assertEqual(self.e.settings.pitch, 7)
        self.assertTrue(self.e.is_running)

    def test_live_controls_merge_during_start(self):
        self.begin_a(True)
        for pitch in (1, 3, 7):
            self.c._submit_model_request(SimpleNamespace(model_path='A', pitch=pitch), convert=True)
        self.e.release_load.set()
        self.wait_done()
        self.assertEqual(self.e.calls, ['A'])
        self.assertEqual(self.e.settings.pitch, 7)

    def test_structural_device_change_still_reloads(self):
        self.begin_a(True)
        self.c._submit_model_request(SimpleNamespace(model_path='A', audio_input='new'), convert=True)
        self.assertTrue(self.e._cancel_event.is_set())
        self.e.release_load.set()
        self.wait_done()
        self.assertEqual(self.e.calls, ['A', 'A'])

    def test_latest_pending_controls_do_not_restore_cancelled_model(self):
        self.begin_a(True)
        self.submit('B', True)
        self.c._submit_model_request(SimpleNamespace(model_path='B', pitch=9), convert=True)
        self.e.release_load.set()
        self.wait_done()
        self.assertEqual(self.e.calls, ['A', 'B'])
        self.assertEqual(self.e.settings.pitch, 9)

class PreparedStartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.model = Path(folder.name) / 'voice.pth'
        self.index = Path(folder.name) / 'voice.index'
        self.model.touch()
        self.index.touch()
        self.state = dict(model_path=str(self.model), index_path=str(self.index),
                          audio_input='Mic', audio_output='Out', dpdfnet_enabled=True,
                          parameters={'Index使用率': .3})
        self.controller = b.RealtimeBackendController()
        self.controller._metrics_timer.stop()
        self.addCleanup(self.controller.shutdown)
        self.engine = self.controller.engine
        settings = b.RealtimeSettings.from_state(self.state)
        # State immediately after a successful preload. Start still uses the actual
        # controller worker, cached prepare, stream reset and stream ownership code.
        self.engine.settings = settings
        self.engine._prepared_signature = b._settings_signature(settings)
        self.engine._prepared_file_signature = b._model_file_signatures(settings)
        self.engine.rvc = MagicMock(adaptive_f0_runtime=None)
        self.engine.input_enhancer = self.enhancer = MagicMock(failed=False)
        self.engine.samplerate, self.engine.block_frame, self.engine.channels = 48000, 4800, 2
        self.engine.input_device_index, self.engine.output_device_index = 0, 1
        self.engine._validate_stream_settings = MagicMock()
        self.engine.input_wav = MagicMock()

    def test_start_reuses_preloaded_enhancer_and_index_and_applies_idle_pitch_edit(self):
        self.state['parameters']['ピッチ'] = 1
        with patch.object(b, '_load_runtime_modules') as cold, patch.object(b, 'sd') as audio:
            self.controller.start(self.state)
            self.controller._thread.join(3)
            self.assertTrue(self.engine.is_running)
            cold.assert_not_called()
            self.engine.rvc.change_key.assert_called_once_with(1)
            self.engine.rvc.change_index_rate.assert_not_called()
            self.assertEqual(self.engine.settings.pitch, 1)
            self.assertIs(self.engine.input_enhancer, self.enhancer)
            self.enhancer.reset.assert_called_once()
            self.engine.input_wav.zero_.assert_called_once()
            self.enhancer.close.assert_not_called()
            self.controller.stop()
            self.enhancer.close.assert_called_once()
            audio.Stream.return_value.close.assert_called_once()

    def test_changed_device_or_replaced_index_invalidates_preload(self):
        self.state['audio_output'] = 'Other'
        self.assertFalse(self.engine.is_prepared_for(b.RealtimeSettings.from_state(self.state)))
        self.index.write_bytes(b'new index')
        self.assertFalse(self.engine.is_prepared_for(self.engine.settings))

    def test_replaced_index_only_invalidates_a_loaded_index(self):
        from dataclasses import replace

        enabled = self.engine.settings
        disabled = replace(enabled, index_rate=0)
        self.engine.update_settings(disabled, prepared=True)
        self.index.write_bytes(b'an unused replacement')
        self.assertTrue(self.engine.is_prepared_for(disabled))
        self.engine.update_settings(enabled, prepared=True)
        self.engine.rvc.change_index_rate.assert_called_with(enabled.index_rate)
        self.assertTrue(self.engine.is_prepared_for(enabled))
        self.engine.update_settings(replace(enabled, index_rate=.5), prepared=True)
        self.index.write_bytes(b'a replacement after enabling')
        self.assertFalse(self.engine.is_prepared_for(self.engine.settings))
        self.engine.update_settings(disabled, prepared=True)
        self.model.write_bytes(b'a replacement voice')
        self.engine.update_settings(enabled, prepared=True)
        self.assertFalse(self.engine.is_prepared_for(enabled))

    def test_unavailable_model_has_no_prepared_identity(self):
        self.index.unlink()
        self.engine._prepared_file_signature = b._model_file_signatures(self.engine.settings)
        self.assertFalse(self.engine.is_prepared_for(self.engine.settings))
        self.model.unlink()
        for absent in (self.model, self.index.parent, ''):
            with self.subTest(absent=absent):
                self.assertIsNone(b.model_file_signature(absent))

    def test_failed_enhancer_reset_replaces_only_that_enhancer(self):
        self.enhancer.reset.return_value = False
        with patch.object(b, 'sd'), patch.object(self.engine, '_initialize_input_enhancer') as initialize:
            self.controller.start(self.state)
            self.controller._thread.join(3)
            self.assertTrue(self.engine.is_running)
            initialize.assert_called_once()
            self.assertIs(self.engine.input_enhancer, initialize.return_value)
            self.enhancer.close.assert_called_once()

    def test_failed_prepared_edit_invalidates_cache_and_never_opens_audio(self):
        self.state['parameters']['ピッチ'] = 1
        self.engine.rvc.change_key.side_effect = ValueError('test failure')
        with patch.object(b, 'sd') as audio:
            self.controller.start(self.state)
            self.controller._thread.join(3)
            audio.Stream.assert_not_called()
        self.assertIsNone(self.engine._prepared_signature)
        self.enhancer.close.assert_called_once()

if __name__ == '__main__':
    unittest.main(verbosity=2)
