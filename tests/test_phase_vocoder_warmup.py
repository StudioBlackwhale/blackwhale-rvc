"""The phase vocoder must be ready before the first live callback."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch
import numpy as np

import realtime_backend as backend


class PhaseWarmupTests(TestCase):
    def setUp(self):
        self.engine = backend.HeadlessRealtimeEngine()
        self.engine.rvc = MagicMock()
        self.engine.settings = self.settings = SimpleNamespace(
            use_pv=True, dpdfnet_enabled=False, audio_host='Windows WASAPI',
            model_path='sample.pth', f0method='rmvpe')
        self.engine.sola_buffer = SimpleNamespace(is_cuda=True, device='cuda:1')
        self.engine.sola_buffer_frame = 7680
        self.engine.fade_in_window = np.linspace(0, 1, 7680, dtype=np.float32)
        self.engine.fade_out_window = 1 - self.engine.fade_in_window
        self.silence = MagicMock(device='cuda:1')
        self.silence.__getitem__.side_effect = np.zeros(7680, dtype=np.float32).__getitem__
        torch = MagicMock()
        torch.zeros_like.return_value = self.silence
        self.torch = torch
        def start_patch(name, value):
            p = patch.object(backend, name, value)
            self.addCleanup(p.stop)
            return p.start()
        start_patch('torch', torch)
        self.phase = start_patch('phase_vocoder', MagicMock())

    def test_exact_length_fft_and_small_phase_before_stream(self):
        e = self.engine
        e.config = SimpleNamespace(device='cuda:1', cuda_graph=False)
        e.samplerate, e.zc, e.block_frame = 192000, 1920, 153600
        e.resampler, e.resampler2 = MagicMock(), None
        e.block_frame_16k, e.skip_head, e.return_length = 12800, 500, 85
        e.input_wav_res = MagicMock()
        with patch.object(e, '_run_resampler'):
            e._warmup_vc(self.settings)
        self.torch.fft.rfft.assert_called_once_with(self.silence)
        self.phase.assert_called_once()
        a, b, fade_out, fade_in = self.phase.call_args.args
        self.assertIs(a, b)
        self.assertEqual(a.size, 256)
        self.assertFalse(a.any())
        np.testing.assert_array_equal(fade_out, e.fade_out_window[:256])
        np.testing.assert_array_equal(fade_in, e.fade_in_window[:256])
        self.torch.cuda.current_stream.assert_called_once_with('cuda:1')
        self.torch.cuda.current_stream.return_value.synchronize.assert_called_once()
        e._warmup_phase_vocoder(self.settings)
        self.phase.assert_called_once()
        e.sola_buffer_frame = 3840
        e._warmup_phase_vocoder(self.settings)
        self.assertEqual(self.phase.call_count, 2)

    def test_disabled_cancelled_and_non_cuda_do_not_warm(self):
        e = self.engine
        self.settings.use_pv = False
        e._warmup_phase_vocoder(self.settings)
        self.settings.use_pv = True
        e.sola_buffer.is_cuda = False
        e._warmup_phase_vocoder(self.settings)
        e.sola_buffer.is_cuda = True
        e._cancel_event.set()
        e._warmup_phase_vocoder(self.settings)
        self.torch.zeros_like.assert_not_called()
        self.phase.assert_not_called()

    def test_enabled_after_preload_warms_before_stream_creation(self):
        e = self.engine
        self.settings.use_pv = False
        e._warmup_phase_vocoder(self.settings)
        self.settings.use_pv = True
        with patch.object(e, '_is_asio_stream', return_value=False), \
                patch.object(e, '_validate_stream_settings'), \
                patch.object(e, '_reset_audio_history', side_effect=InterruptedError('test stop')), \
                patch.object(backend, 'sd') as audio:
            with self.assertRaises(InterruptedError):
                e._start_stream_once()
            audio.Stream.assert_not_called()
        self.phase.assert_called_once()

    def test_error_retries_and_short_overlap_skips_second_fft(self):
        e = self.engine
        e.sola_buffer_frame = 128
        self.phase.side_effect = [RuntimeError('no plan'), None]
        with self.assertRaisesRegex(RuntimeError, 'no plan'):
            e._warmup_phase_vocoder(self.settings)
        self.assertIsNone(e._pv_warmed)
        e._warmup_phase_vocoder(self.settings)
        self.assertEqual(self.phase.call_count, 2)
        self.torch.fft.rfft.assert_not_called()
