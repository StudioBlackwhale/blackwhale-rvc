import unittest
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch
import realtime_backend as backend


class FakePortAudioError(Exception):
    pass


class AutoDeviceRateTests(unittest.TestCase):
    def engine(self, enabled=True, rate=40000, target=48000):
        engine=backend.HeadlessRealtimeEngine.__new__(backend.HeadlessRealtimeEngine)
        engine.settings=SimpleNamespace(auto_device_sample_rate=enabled,sample_rate_mode='model',sample_rate=rate)
        engine.samplerate=rate
        engine._is_asio_stream=Mock(return_value=False)
        engine._cancelled=Mock(return_value=False)
        engine.get_device_samplerate=Mock(return_value=target)
        engine._close_stream_now=Mock()
        engine._close_input_enhancer=Mock()
        engine._prepared_signature=('old',)
        def prepare(settings, warmup):
            self.assertIsNone(engine._prepared_signature)
            self.assertTrue(warmup)
            engine.settings=settings
            engine.samplerate=settings.sample_rate
            return True
        engine.prepare=Mock(side_effect=prepare)
        fake=patch.object(backend,'sd',SimpleNamespace(PortAudioError=FakePortAudioError))
        fake.start()
        self.addCleanup(fake.stop)
        return engine

    def error(self,code=-9997):
        cause=FakePortAudioError('localized driver detail',code)
        error=backend.BackendError('wrapped UI detail')
        error.__cause__=cause
        return error

    def test_rebuilds_once_before_retry_and_preserves_requested_object(self):
        engine=self.engine()
        original=engine.settings
        engine._start_stream_once=Mock(side_effect=[self.error(),True])
        self.assertTrue(engine.start_stream())
        self.assertEqual(engine._start_stream_once.call_count,2)
        engine.prepare.assert_called_once()
        engine._close_stream_now.assert_called_once()
        engine._close_input_enhancer.assert_called_once()
        self.assertEqual(engine.settings.sample_rate_mode,'device')
        self.assertEqual(engine.sample_rate_fallback,(40000,48000))
        self.assertEqual(original.sample_rate_mode,'model')

    def test_other_audio_errors_never_trigger_fallback(self):
        for code in (-9996,-9998,-9999):
            engine=self.engine()
            engine._start_stream_once=Mock(side_effect=self.error(code))
            with self.assertRaises(backend.BackendError): engine.start_stream()
            engine.prepare.assert_not_called()
            self.assertIsNone(engine.sample_rate_fallback)

    def test_disabled_same_rate_and_asio_do_not_retry(self):
        for args,asio in [({'enabled':False},False),({'rate':48000},False),({},True)]:
            engine=self.engine(**args)
            engine._is_asio_stream.return_value=asio
            engine._start_stream_once=Mock(side_effect=self.error())
            with self.assertRaises(backend.BackendError): engine.start_stream()
            engine.prepare.assert_not_called()

    def test_second_failure_is_reported_without_loop_or_success_warning(self):
        engine=self.engine()
        engine._start_stream_once=Mock(side_effect=self.error())
        with self.assertRaises(backend.BackendError): engine.start_stream()
        self.assertEqual(engine._start_stream_once.call_count,2)
        self.assertIsNone(engine.sample_rate_fallback)

    def test_cancelled_prepare_never_opens_second_stream(self):
        engine=self.engine()
        engine.prepare.side_effect=None
        engine.prepare.return_value=False
        engine._start_stream_once=Mock(side_effect=self.error())
        self.assertFalse(engine.start_stream())
        self.assertEqual(engine._start_stream_once.call_count,1)

    def test_success_clears_stale_warning_and_does_not_rebuild(self):
        engine=self.engine()
        engine.sample_rate_fallback=(40000,48000)
        engine._start_stream_once=Mock(return_value=True)
        self.assertTrue(engine.start_stream())
        self.assertIsNone(engine.sample_rate_fallback)
        engine.prepare.assert_not_called()

    def test_generic_exception_with_same_number_does_not_qualify(self):
        self.engine()
        self.assertFalse(backend.HeadlessRealtimeEngine._is_invalid_sample_rate(ValueError('fake',-9997)))

    def test_invalid_device_rate_is_not_used(self):
        for target in (0, -1, None, 999999):
            engine=self.engine(target=target)
            engine._start_stream_once=Mock(side_effect=self.error())
            with self.assertRaises(backend.BackendError): engine.start_stream()
            engine.prepare.assert_not_called()

    def test_preload_clears_previous_stream_fallback(self):
        engine=self.engine()
        engine.sample_rate_fallback=(40000,48000)
        engine.is_prepared_for=Mock(return_value=True)
        engine.lock=threading.Lock()
        engine._function_for_settings=Mock(return_value='vc')
        self.assertTrue(backend.HeadlessRealtimeEngine.prepare(engine,engine.settings))
        self.assertIsNone(engine.sample_rate_fallback)


class SharedWasapiTests(unittest.TestCase):
    def setUp(self):
        self.rates = [192000, 48000, 192000]
        self.host = 'Windows WASAPI'
        self.sd = Mock(PortAudioError=FakePortAudioError)
        self.sd.query_devices.side_effect = lambda index, kind: dict(
            hostapi=0, default_samplerate=self.rates[index], max_output_channels=2)
        self.sd.query_hostapis.side_effect = lambda index: {'name': self.host}

        def check(device, samplerate, extra_settings=None, **kwargs):
            if samplerate != self.rates[device] and extra_settings is None:
                raise FakePortAudioError('invalid rate', -9997)

        self.sd.check_input_settings.side_effect = check
        self.sd.check_output_settings.side_effect = check
        self.sd.WasapiSettings.side_effect = lambda **kwargs: SimpleNamespace(**kwargs)
        audio = patch.object(backend, 'sd', self.sd)
        audio.start()
        self.addCleanup(audio.stop)
        self.engine = backend.HeadlessRealtimeEngine.__new__(backend.HeadlessRealtimeEngine)
        self.engine.settings = SimpleNamespace(audio_host=self.host, wasapi_exclusive=False,
                                               auto_device_sample_rate=True)
        self.engine.input_device_index, self.engine.output_device_index = 0, 1
        self.engine.channels, self.engine.samplerate = 2, 192000

    def test_rate_matrix_uses_conversion_only_where_needed(self):
        for requested in (16000, 24000, 32000, 40000, 44100, 48000, 88200, 96000, 176400, 192000):
            for src, dst in ((44100, 48000), (96000, 44100), (48000, 48000), (192000, 96000)):
                with self.subTest(requested=requested, src=src, dst=dst):
                    self.rates[:2] = [src, dst]
                    self.engine.samplerate = requested
                    flags = self.engine._validate_stream_settings() or (None, None)
                    self.assertEqual(tuple(bool(getattr(f, 'auto_convert', False)) for f in flags),
                                     (src != requested, dst != requested))

    def test_fractional_device_rates_bridge_before_engine_preparation(self):
        self.engine.rvc = SimpleNamespace(tgt_sr=40000)
        self.engine.settings.sample_rate_mode = 'device'
        self.sd.query_devices.side_effect = lambda device, kind=None: dict(
            hostapi=0, default_samplerate=self.rates[device])
        for src, dst, expected in ((22050, 48000, 48000), (11025, 44100, 44100),
                                   (22050, 11025, 44100), (44100, 22050, 44100)):
            self.rates[:2] = [src, dst]
            actual = self.engine._select_stream_samplerate(self.engine.settings)
            self.assertEqual(actual, expected)
            backend.check_stream_samplerate(actual)
            self.engine.samplerate = actual
            flags = self.engine._validate_stream_settings()
            self.assertEqual(tuple(f is not None for f in flags), (src != actual, dst != actual))
        self.engine.settings.sample_rate_mode = 'model'
        self.engine.rvc.tgt_sr = 22050
        self.assertEqual(self.engine._select_stream_samplerate(self.engine.settings), 44100)
        for enabled, exclusive, host in [(False, False, self.host), (True, True, self.host),
                                         (True, False, 'MME')]:
            self.engine.settings.auto_device_sample_rate = enabled
            self.engine.settings.wasapi_exclusive = exclusive
            self.engine.settings.audio_host = host
            self.assertEqual(self.engine._select_stream_samplerate(self.engine.settings), 22050)

    def test_only_output_needs_conversion_at_input_device_rate(self):
        inp, out = self.engine._validate_stream_settings()
        self.assertIsNone(inp)
        self.assertTrue(out.auto_convert)
        self.assertEqual(self.sd.check_input_settings.call_count, 1)
        self.assertIs(self.sd.check_output_settings.call_args.kwargs['extra_settings'], out)
        self.assertEqual(self.engine.samplerate, 192000)

    def test_input_and_monitor_convert_independently_at_48k(self):
        from rvc_ui_layout_prototype.monitor_output import MonitorOutput
        self.engine.samplerate = 48000
        inp, out = self.engine._validate_stream_settings()
        self.assertTrue(inp.auto_convert)
        self.assertIsNone(out)
        monitor = MonitorOutput(self.sd, 2, 48000, 480, auto_device_rate=True)
        self.addCleanup(monitor.close)
        extra = self.sd.OutputStream.call_args.kwargs['extra_settings']
        self.assertTrue(extra.auto_convert)
        self.assertIs(self.sd.check_output_settings.call_args.kwargs['extra_settings'], extra)
        self.sd.OutputStream.return_value.start.assert_called_once()

    def test_distinct_converters_when_both_mismatch(self):
        self.engine.samplerate = 40000
        inp, out = self.engine._validate_stream_settings()
        self.assertIsNot(inp, out)
        self.assertTrue(inp.auto_convert and out.auto_convert)

    def test_matching_rates_do_not_request_conversion_or_extra_queries(self):
        self.rates[1] = 192000
        self.assertIsNone(self.engine._validate_stream_settings())
        self.sd.WasapiSettings.assert_not_called()
        self.sd.query_devices.assert_not_called()

    def test_disabled_exclusive_and_other_hosts_keep_original_error(self):
        for enabled, exclusive, host in [(False, False, self.host), (True, True, self.host),
                                         (True, False, 'MME')]:
            self.engine.settings.auto_device_sample_rate = enabled
            self.engine.settings.wasapi_exclusive = exclusive
            self.engine.settings.audio_host = host
            with self.assertRaises(backend.BackendError) as caught:
                self.engine._validate_stream_settings()
            self.assertTrue(self.engine._is_invalid_sample_rate(caught.exception))
        self.sd.WasapiSettings.assert_not_called()

    def test_other_errors_do_not_enable_conversion(self):
        for code in (-9998, -9996, -9999):
            self.sd.check_output_settings.side_effect = FakePortAudioError('problem', code)
            with self.assertRaises(backend.BackendError):
                self.engine._validate_stream_settings()
        self.sd.WasapiSettings.assert_not_called()

    def test_converter_failure_does_not_mask_device_error(self):
        self.sd.check_output_settings.side_effect = [FakePortAudioError('rate', -9997),
                                                     FakePortAudioError('device', -9996)]
        with self.assertRaises(backend.BackendError) as caught:
            self.engine._validate_stream_settings()
        self.assertFalse(self.engine._is_invalid_sample_rate(caught.exception))

    def test_monitor_uses_its_own_host_and_respects_disabled_toggle(self):
        from rvc_ui_layout_prototype.monitor_output import MonitorOutput
        for enabled, host in [(False, 'Windows WASAPI'), (True, 'MME')]:
            self.host = host
            with self.assertRaises(RuntimeError):
                MonitorOutput(self.sd, 2, 48000, 480, auto_device_rate=enabled)
        self.sd.WasapiSettings.assert_not_called()
        self.sd.OutputStream.assert_not_called()

    def test_bundled_portaudio_legacy_flag_only_on_mismatch(self):
        self.sd.__version__ = '0.4.6'
        self.sd.get_portaudio_version.return_value = (0x130700, '19.7')
        self.sd.WasapiSettings.side_effect = lambda: SimpleNamespace(_streaminfo=SimpleNamespace(flags=0))
        inp, out = self.engine._validate_stream_settings()
        self.assertIsNone(inp)
        self.assertEqual(out._streaminfo.flags, 64)

    def test_exclusive_and_asio_streams_do_not_gain_shared_flags(self):
        self.rates[1] = 192000
        self.engine.settings.wasapi_exclusive = True
        self.assertTrue(self.engine._validate_stream_settings().exclusive)
        self.engine.settings.audio_host = 'ASIO'
        self.engine.output_device_index = 0
        self.assertIsNone(self.engine._validate_stream_settings())
        self.sd.WasapiSettings.assert_called_once_with(exclusive=True)
