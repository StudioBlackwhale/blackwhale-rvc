"""File denoising adapters: alignment, boundaries, cancellation and safe failure."""
import dataclasses
import json
import os
from pathlib import Path
import types
import unittest
from unittest.mock import patch, MagicMock
import numpy as np
import file_denoise as noise
import file_conversion as conversion


class DelayEnhancer:
    is_ready = True
    latency_samples = 2879
    last_error = None
    def __init__(self, **kwargs):
        self.pending = np.zeros(self.latency_samples, dtype=np.float32)
        self.closed = False
    def process_exact(self, audio):
        data = np.concatenate((self.pending, audio))
        self.pending = data[len(audio):]
        return data[:len(audio)]
    def close(self):
        self.closed = True


class InputDenoiseTests(unittest.TestCase):
    def test_delay_removed_and_tail_flushed_for_short_and_partial_blocks(self):
        for count in (1, 80, 2878, 23999, 24000, 24001, 48013):
            with self.subTest(count=count):
                audio = np.random.default_rng(1).normal(0, .1, count).astype('float32')
                engine = DelayEnhancer()
                factory = MagicMock(return_value=engine)
                result = noise.denoise_input(audio, 48000, 'unused.onnx', factory=factory)
                np.testing.assert_array_equal(result, audio)
                self.assertTrue(engine.closed)
                self.assertEqual(factory.call_args.kwargs['wet_mix'], 1.0)

    def test_cuda_fallback_keeps_audio_and_notifies_once(self):
        audio = np.linspace(-.2, .2, 48017, dtype="float32")
        engine = DelayEnhancer()
        engine.take_backend_warning = MagicMock(return_value="no memory")
        factory = MagicMock(return_value=engine)
        callback = MagicMock()
        result = noise.denoise_input(audio, 48000, "unused.onnx", factory=factory,
                                     cuda_device="cuda:1", on_fallback=callback)
        np.testing.assert_array_equal(audio, result)
        self.assertEqual(factory.call_args.kwargs["cuda_device"], "cuda:1")
        callback.assert_called_once_with("no memory")
        self.assertTrue(engine.closed)

    def test_failed_initialization_is_not_silent_bypass(self):
        for detail, expected in (('missing model', 'missing model'), (None, 'DPDFNet unavailable')):
            with self.subTest(detail=detail):
                engine = DelayEnhancer()
                engine.is_ready = False
                engine.last_error = detail
                with self.assertRaisesRegex(RuntimeError, expected):
                    noise.denoise_input(np.ones(10), 48000, 'missing', factory=lambda **kw: engine)
                self.assertTrue(engine.closed)

    def test_midstream_bypass_fails_and_closes(self):
        engine = DelayEnhancer()
        def failed(audio):
            engine.is_ready = False
            engine.last_error = 'failed inference'
            return audio
        engine.process_exact = failed
        with self.assertRaisesRegex(RuntimeError, 'failed inference'):
            noise.denoise_input(np.ones(10), 48000, 'x', factory=lambda **kw: engine)
        self.assertTrue(engine.closed)

    def test_cancel_midstream_closes_and_propagates(self):
        engine = DelayEnhancer()
        checks = []
        def check():
            checks.append(1)
            if len(checks) == 3:
                raise conversion.FileConversionAborted()
        with self.assertRaises(conversion.FileConversionAborted):
            noise.denoise_input(np.ones(48000), 48000, 'x', check, lambda **kw: engine)
        self.assertTrue(engine.closed)


class OutputDenoiseTests(unittest.TestCase):
    def test_identity_has_no_seams_lost_tail_or_length_change_at_every_rate(self):
        for rate in (16000, 22050, 32000, 40000, 44100, 48000, 96000):
            for count in (1, 213, rate * 3 + 117):
                with self.subTest(rate=rate, count=count):
                    audio = np.random.default_rng(2).normal(0, .1, count).astype('float32')
                    calls = []
                    def identity(x, reference):
                        calls.append(len(x))
                        return x
                    factory = lambda **kw: (identity, 'torchgate')
                    result = noise.denoise_output(audio, rate, 'cpu', factory=factory)
                    np.testing.assert_allclose(result, audio, atol=6e-8)
                    self.assertLessEqual(max(calls), 4*rate+rate//100)

    def test_actual_cpu_torchgate_short_and_non_hop_aligned_audio(self):
        for count in (1, 961, 48017):
            audio = np.random.default_rng(3).normal(0, .03, count).astype('float32')
            result = noise.denoise_output(audio, 48000, 'cpu')
            self.assertEqual(result.shape, audio.shape)
            self.assertTrue(np.isfinite(result).all())
            self.assertFalse(np.array_equal(result, audio))

    def test_cancel_between_windows(self):
        checks = []
        def check():
            checks.append(1)
            if len(checks) == 3:
                raise conversion.FileConversionAborted()
        with self.assertRaises(conversion.FileConversionAborted):
            noise.denoise_output(np.ones(48000*3), 48000, 'cpu', check,
                                 lambda **kw: (lambda x, ref: x, 'torchgate'))


class FileIntegrationTests(unittest.TestCase):
    def test_cuda_device_resolved_before_first_track_and_not_retried_after_fallback(self):
        cb = conversion.compute_backend
        engine = conversion.FileConversionEngine()
        settings = conversion.FileSettings("model", dpdfnet_enabled=True)
        audio = np.ones(4800, dtype="float32") * .1
        engine._ensure_runtime = MagicMock(
            side_effect=lambda: setattr(engine, "config", types.SimpleNamespace(device="cuda:1")))
        env = {cb.ENV_BACKEND: cb.CUDA, cb.ENV_DPDFNET_CUDA: "1", cb.ENV_BLOCKED: ""}
        with patch.dict(os.environ, env), patch.object(noise, "denoise_input", return_value=audio) as denoise:
            engine._prepare_input_audio(audio, 48000, settings)
            self.assertEqual(denoise.call_args.kwargs["cuda_device"], "cuda:1")
            denoise.call_args.kwargs["on_fallback"]("no memory")
            engine._prepare_input_audio(audio, 48000, settings)
            self.assertIsNone(denoise.call_args.kwargs.get("cuda_device"))
            engine._ensure_runtime.assert_called_once()
            self.assertTrue(engine.dpdfnet_cpu_fallback)

    def test_all_video_tracks_denoised_at_48k_without_duration_change(self):
        import tempfile
        from file_media import probe
        from test_file_media import make_video
        with tempfile.TemporaryDirectory() as folder:
            source,target=Path(folder)/'in.mp4',Path(folder)/'out.mkv'
            make_video(source,audio_tracks=3)
            engine=conversion.FileConversionEngine()
            engine._infer_audio=MagicMock(side_effect=lambda audio,source,settings:
                                         (np.repeat(audio,3),48000))
            with patch.object(noise,'denoise_input',side_effect=lambda audio,*args: audio.copy()) as processor:
                engine.convert(conversion.FileJob(str(source),str(target),'all'),
                    conversion.FileSettings('fake',output_format='flac',video_format='mkv',dpdfnet_enabled=True))
                self.assertEqual(processor.call_count,3)
                self.assertTrue(all(c.args[1]==48000 for c in processor.call_args_list))
                self.assertEqual(engine._infer_audio.call_count,3)
            original,output=probe(source),probe(target)
            self.assertEqual(len(output.tracks),3)
            for before,after in zip(original.tracks,output.tracks):
                self.assertAlmostEqual(float(before.start),float(after.start),delta=.002)
            self.assertAlmostEqual(original.duration,output.duration,delta=.03)

    def test_input_failure_does_not_publish_a_file_or_infer(self):
        import tempfile
        import soundfile as sf
        with tempfile.TemporaryDirectory() as folder:
            source,target=Path(folder)/'in.wav',Path(folder)/'out.wav'
            sf.write(str(source),np.ones(48000)*.1,48000)
            engine=conversion.FileConversionEngine()
            engine._infer_audio=MagicMock()
            with patch.object(noise,'denoise_input',side_effect=RuntimeError('model missing')):
                with self.assertRaises(conversion.FileConversionError):
                    engine.convert(conversion.FileJob(str(source),str(target)),
                                   conversion.FileSettings('fake',dpdfnet_enabled=True))
            self.assertFalse(target.exists())
            engine._infer_audio.assert_not_called()

    def test_off_defaults_and_input_identity(self):
        settings = conversion.FileSettings('model')
        self.assertFalse(settings.dpdfnet_enabled)
        self.assertFalse(settings.output_noise_cancel)
        audio = np.ones(17, dtype='float32')
        with patch.object(noise, 'denoise_input') as processor:
            self.assertIs(conversion.FileConversionEngine()._prepare_input_audio(audio,16000,settings), audio)
            processor.assert_not_called()

    def test_input_resamples_only_after_denoising_and_wraps_errors(self):
        engine = conversion.FileConversionEngine()
        settings = conversion.FileSettings('model', dpdfnet_enabled=True)
        audio = np.ones(48000, dtype='float32') * .1
        with patch.object(noise, 'denoise_input', return_value=audio) as processor:
            result = engine._prepare_input_audio(audio, 48000, settings)
            self.assertEqual(len(result), 16000)
            self.assertIs(processor.call_args.args[0], audio)
            self.assertEqual(processor.call_args.args[1], 48000)
        with patch.object(noise, 'denoise_input', side_effect=RuntimeError('failure')):
            with self.assertRaisesRegex(conversion.FileConversionError, 'AI入力'):
                engine._prepare_input_audio(audio, 48000, settings)
        with patch.object(noise, 'denoise_input', side_effect=conversion.FileConversionAborted()):
            with self.assertRaises(conversion.FileConversionAborted):
                engine._prepare_input_audio(audio, 48000, settings)

    def test_output_after_pipeline_at_actual_output_rate_and_peak_limited(self):
        import sys
        engine = conversion.FileConversionEngine()
        engine.prepare = MagicMock()
        engine.hubert, engine.net_g, engine.target_sr = 'hubert', 'model', 40000
        engine.config = types.SimpleNamespace(device='cpu')
        engine.pipeline = MagicMock()
        converted = np.ones(16000, dtype='float32') * .5
        engine.pipeline.pipeline.return_value = converted
        module = types.ModuleType('infer.modules.vc')
        module.pipeline = types.SimpleNamespace(input_audio_path2wav={}, cache_harvest_f0=MagicMock())
        settings = conversion.FileSettings('model', output_noise_cancel=True, resample_sr=16000)
        with patch.dict(sys.modules, {'infer.modules.vc': module}), \
             patch.object(noise, 'denoise_output', return_value=converted*3) as processor:
            result, rate = engine._infer_audio(np.ones(16000,dtype='float32')*.1, 'source', settings)
            self.assertIs(processor.call_args.args[0], converted)
            self.assertEqual(processor.call_args.args[1:3], (16000,'cpu'))
            self.assertEqual(rate,16000)
            self.assertLessEqual(result.max(), .990001)

    def test_all_new_text_translated_in_five_languages(self):
        import ui_i18n

        self.addCleanup(ui_i18n.set_language, ui_i18n.language)
        keys = [noise.INPUT_ERROR, noise.OUTPUT_ERROR] + [tip for _, _, tip in noise.NOISE_CONTROLS]
        detail = 'DSP-42'
        for language in ui_i18n.SUPPORTED_LANGUAGES:
            ui_i18n.set_language(language)
            path = ui_i18n.LOCALE_ROOT / (language + '.json')
            desktop = json.loads(path.read_text(encoding='utf-8'))['desktop']
            for key in keys:
                with self.subTest(language=language, message=key):
                    template = desktop.get(key)
                    self.assertTrue(template, 'Missing desktop translation')
                    source = key.format(error=detail)
                    rendered = ui_i18n.tr(source)
                    self.assertEqual(rendered, template.format(error=detail))
                    if '{error}' in key:
                        self.assertIn(detail, rendered)
                    if language != 'ja_JP':
                        self.assertNotEqual(rendered, source)
