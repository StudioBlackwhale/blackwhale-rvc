import os
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path[:0] = [str(ROOT / 'tests'), str(ROOT / 'rvc_ui_layout_prototype'), str(ROOT)]
import test_model_settings as fixtures
import realtime_backend as backend


class EngineRefreshTests(unittest.TestCase):
    def setUp(self):
        self.audio = MagicMock()
        self.audio.query_hostapis.return_value = [{'name': 'Windows WASAPI'}]
        self.audio.query_devices.return_value = [dict(name='Mic', hostapi=0, max_input_channels=1, max_output_channels=0)]
        self.patcher = patch.object(backend, 'sd', self.audio)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.engine = backend.HeadlessRealtimeEngine()

    def test_normal_enumeration_never_resets(self):
        for _ in range(3):
            self.engine.update_devices('Windows WASAPI')
        self.audio._terminate.assert_not_called()
        self.audio._initialize.assert_not_called()

    def test_explicit_refresh_resets_once_before_query(self):
        self.engine.update_devices(reset=True)
        self.assertEqual([c[0] for c in self.audio.mock_calls][:4],
                         ['_terminate', '_initialize', 'query_devices', 'query_hostapis'])

    def test_detached_stream_still_owns_the_driver_until_close_returns(self):
        entered, release = threading.Event(), threading.Event()
        stream = self.engine.stream = MagicMock()

        def close():
            entered.set()
            release.wait(5)

        stream.close.side_effect = close
        worker = threading.Thread(target=self.engine.stop)
        worker.start()
        try:
            self.assertTrue(entered.wait(3))
            self.assertIsNone(self.engine.stream)
            self.assertTrue(self.engine._closing_stream)
            # The other stopper must not clear the original owner's guard.
            self.engine.stop()
            self.assertFalse(self.engine.begin_operation())
            with self.assertRaises(backend.BackendError):
                self.engine.update_devices(reset=True)
            self.audio._terminate.assert_not_called()
        finally:
            release.set()
            worker.join(3)
        self.assertFalse(worker.is_alive())
        stream.close.assert_called_once_with()
        self.assertFalse(self.engine._closing_stream)
        self.engine.update_devices(reset=True)
        self.audio._terminate.assert_called_once_with()
        self.assertTrue(self.engine.begin_operation())

    def test_stop_blocks_reentry_for_monitor_and_filter_and_model_release(self):
        for phase in ("monitor", "enhancer", "model"):
            with self.subTest(phase=phase):
                self.audio.reset_mock()
                self.engine.monitor_output = MagicMock()
                observations = []

                def reenter():
                    observations.append(self.engine.begin_operation())
                    try:
                        self.engine.update_devices(reset=True)
                    except backend.BackendError:
                        observations.append("blocked")

                if phase == "monitor":
                    self.engine.monitor_output.close.side_effect = reenter
                    self.engine.stop()
                elif phase == "enhancer":
                    with patch.object(self.engine, "_close_input_enhancer", side_effect=reenter):
                        self.engine.stop()
                else:
                    with patch.object(self.engine, "_release_model_resources", side_effect=reenter):
                        self.engine.release()
                self.assertEqual(observations, [False, "blocked"])
                self.audio._terminate.assert_not_called()
                self.assertFalse(self.engine._closing_stream)
                self.assertTrue(self.engine.begin_operation())

    def test_teardown_guard_is_released_after_an_exception(self):
        with patch.object(self.engine, "_close_input_enhancer", side_effect=RuntimeError("filter")):
            with self.assertRaisesRegex(RuntimeError, "filter"):
                self.engine.stop()
        self.assertFalse(self.engine._closing_stream)
        self.assertTrue(self.engine.begin_operation())

    def test_live_stream_or_closing_worker_blocks_reset(self):
        for field, value in [('stream', object()), ('monitor_output', object()), ('_closing_stream', True)]:
            with self.subTest(field=field):
                old = getattr(self.engine, field)
                setattr(self.engine, field, value)
                with self.assertRaises(backend.BackendError):
                    self.engine.update_devices(reset=True)
                setattr(self.engine, field, old)
        self.audio._terminate.assert_not_called()


class ControllerRefreshTests(unittest.TestCase):
    def controller(self, running=True):
        c = SimpleNamespace(_starting=False, _preloading=False, _thread=None,
            _preload_thread=None, _worker_lock=threading.Lock(), _diagnostics=MagicMock())
        c.engine = SimpleNamespace(is_running=running, _closing_stream=False,
            _prepared_signature=('cached',), update_devices=MagicMock())
        c.stop = MagicMock(side_effect=lambda: setattr(c.engine, 'is_running', False))
        return c

    def test_stop_invalidate_reset_and_return_prior_state(self):
        for running in (False, True):
            c = self.controller(running)
            with patch.object(backend, 'sd', MagicMock()):
                result = backend.RealtimeBackendController.reset_audio_devices(c)
            self.assertIs(result, running)
            c.stop.assert_called_once()
            self.assertIsNone(c.engine._prepared_signature)
            c.engine.update_devices.assert_called_once_with(reset=True)
            self.assertFalse(c._worker_lock.locked())

    def test_loading_starting_closing_and_alive_worker_are_rejected(self):
        for field in ('_starting', '_preloading', '_closing_stream', '_thread'):
            c = self.controller()
            if field == '_closing_stream':
                c.engine._closing_stream = True
            elif field == '_thread':
                c._thread = SimpleNamespace(is_alive=lambda: True)
            else:
                setattr(c, field, True)
            with self.assertRaises(backend.BackendError):
                backend.RealtimeBackendController.reset_audio_devices(c)
            c.stop.assert_not_called()

    def test_contended_lock_does_not_stop_audio(self):
        c = self.controller()
        c._worker_lock.acquire()
        with self.assertRaises(backend.BackendError):
            backend.RealtimeBackendController.reset_audio_devices(c)
        c.stop.assert_not_called()

    def test_reset_failure_releases_lock_without_restart(self):
        c = self.controller()
        c.engine.update_devices.side_effect = RuntimeError('driver failure')
        with patch.object(backend, 'sd', MagicMock()), self.assertRaises(RuntimeError):
            backend.RealtimeBackendController.reset_audio_devices(c)
        self.assertFalse(c._worker_lock.locked())
        self.assertFalse(c.engine.is_running)


class UiRefreshTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ModelSettingsUiTests()
        self.fixture.setUpClass()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.window = self.fixture.window
        self.controller = self.window.backend_controller

    def test_button_resets_then_resumes_with_restored_selections(self):
        self.controller.reset_audio_devices.return_value = True
        self.window.refresh_devices_button.click()
        self.controller.reset_audio_devices.assert_called_once()
        self.controller.start.assert_called_once()
        state = self.controller.start.call_args[0][0]
        self.assertEqual(state['audio_input'], 'Test mic')
        self.assertEqual(state['audio_output'], 'Test speaker')
        self.assertTrue(self.window.refresh_devices_button.isEnabled())

    def test_stopped_refresh_stays_stopped(self):
        self.controller.reset_audio_devices.return_value = False
        self.window.refresh_devices_button.click()
        self.controller.start.assert_not_called()

    def test_busy_error_does_not_refresh_or_start(self):
        self.controller.reset_audio_devices.side_effect = backend.BackendError('busy')
        with patch.object(self.window, 'refresh_monitor_devices') as refresh:
            self.window.refresh_devices_button.click()
        refresh.assert_not_called()
        self.controller.start.assert_not_called()
        self.assertTrue(self.window.refresh_devices_button.isEnabled())

    def test_missing_device_does_not_restart_with_other_device(self):
        self.controller.reset_audio_devices.return_value = True
        with patch.object(self.window, '_load_audio_device_data', return_value=([{'name': 'MME', 'index': 0}], [])):
            self.window.refresh_devices_button.click()
        self.controller.start.assert_not_called()
        self.assertTrue(self.window.refresh_devices_button.isEnabled())


if __name__ == '__main__':
    unittest.main(verbosity=2)
