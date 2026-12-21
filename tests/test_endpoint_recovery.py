"""No actual PortAudio devices are opened by these tests."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import realtime_backend as rb


class EndpointRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.sd = sd = self.enterContext(patch.object(rb, 'sd'))
        sd._initialized = 1
        sd.default.device = [0, 0]
        sd.query_hostapis.return_value = [{'name': 'ASIO'}]
        self.device = dict(name='Virtual test', hostapi=0, max_input_channels=2,
                           max_output_channels=2, default_samplerate=48000)
        sd.query_devices.side_effect = lambda device=None: [self.device] if device is None else self.device
        self.e = e = rb.HeadlessRealtimeEngine()
        e.settings = SimpleNamespace(audio_host='ASIO', audio_input='Virtual test',
            audio_output='Virtual test', audio_input_index=0, audio_output_index=0,
            dpdfnet_enabled=False, monitor_enabled=False, auto_device_sample_rate=True,
            audio_monitor='', audio_monitor_host='', audio_monitor_index=None,
            wasapi_exclusive=False)
        e.samplerate = 48000
        e.channels = 2
        e.block_frame = 4800
        e._warmup_phase_vocoder = Mock()
        e._emit_metrics = Mock()
        self.addCleanup(e.stop)

    def test_cancel_during_failed_asio_open_does_not_reset_or_reopen(self):
        def cancel_and_fail(**kwargs):
            self.e._cancel_event.set()
            raise RuntimeError('cancelled')
        self.sd.Stream.side_effect = cancel_and_fail
        self.assertFalse(self.e.start_stream())
        self.sd._terminate.assert_not_called()
        self.sd._initialize.assert_not_called()
        self.assertEqual(self.sd.Stream.call_count, 1)

    def test_cancel_during_asio_reset_skips_second_open(self):
        self.sd.Stream.side_effect = [RuntimeError('stale driver'), Mock()]
        self.sd._initialize.side_effect = self.e._cancel_event.set
        self.assertFalse(self.e.start_stream())
        self.assertEqual(self.sd.Stream.call_count, 1)

    def test_asio_retry_rebuilds_for_new_rate_and_channel_count(self):
        e = self.e
        def reconfigure():
            self.device.update(default_samplerate=44100, max_input_channels=1)
        def prepare(settings, warmup):
            e.samplerate = e.get_device_samplerate()
            e.channels = e.get_device_channels()
            e.block_frame = e.samplerate // 10
            return True
        e.prepare = Mock(side_effect=prepare)
        self.sd.Stream.side_effect = [RuntimeError('stale driver'), Mock()]
        self.sd._initialize.side_effect = reconfigure
        self.assertTrue(e.start_stream())
        self.sd._initialize.assert_called_once()
        self.assertEqual(self.sd.Stream.call_count, 2)
        kwargs = self.sd.Stream.call_args.kwargs
        self.assertEqual((kwargs['samplerate'], kwargs['channels'], kwargs['blocksize']),
                         (44100, 1, 4410))
        e.prepare.assert_called_once_with(e.settings, warmup=True)

    def test_asio_retry_is_bounded(self):
        self.sd.Stream.side_effect = RuntimeError('driver unavailable')
        with self.assertRaises(rb.BackendError):
            self.e.start_stream()
        self.assertEqual(self.sd.Stream.call_count, 2)
        self.sd._initialize.assert_called_once()

    def test_manual_refresh_can_recover_after_failed_reinitialization(self):
        sd = self.sd
        def terminate():
            if not sd._initialized:
                raise RuntimeError('PortAudio not initialized')
            sd._initialized -= 1
        def initialize():
            if sd._initialize.call_count == 1:
                raise RuntimeError('temporarily unavailable')
            sd._initialized += 1
        sd._terminate.side_effect = terminate
        sd._initialize.side_effect = initialize
        with self.assertRaisesRegex(RuntimeError, 'temporarily unavailable'):
            self.e.update_devices(reset=True)
        self.e.update_devices(reset=True)
        self.assertEqual(sd._initialized, 1)
        sd._terminate.assert_called_once()
        self.assertEqual(sd._initialize.call_count, 2)

    def test_wasapi_exclusive_uses_same_flags_for_both_probes_and_stream(self):
        e = self.e
        e.settings.audio_host = 'Windows WASAPI'
        e.settings.wasapi_exclusive = True
        e.input_device_index, e.output_device_index = 0, 1
        extra = self.sd.WasapiSettings.return_value
        def only_exclusive(extra_settings=None, **kwargs):
            if extra_settings is not extra:
                raise RuntimeError('format supported only in exclusive mode')
        self.sd.check_input_settings.side_effect = only_exclusive
        self.sd.check_output_settings.side_effect = only_exclusive
        self.assertTrue(e.start_stream())
        self.sd.WasapiSettings.assert_called_once_with(exclusive=True)
        self.sd.check_input_settings.assert_called_once()
        self.sd.check_output_settings.assert_called_once()
        self.assertIs(self.sd.Stream.call_args.kwargs['extra_settings'], extra)
