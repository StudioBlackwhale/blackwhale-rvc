"""Opt-in real DirectML smoke test. No audio devices or user settings are opened/written."""
import argparse
import gc
import json
import os
from pathlib import Path
import sys
import time


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--onnx', required=True)
    parser.add_argument('--report', required=True)
    parser.add_argument('--model', help='Optional existing trusted RVC sample model for end-to-end inference')
    parser.add_argument('--hubert', help='Existing HuBERT weights, read-only')
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import numpy as np
    import torch
    import torch_directml as dml
    from configs import compute_backend as cb
    from infer.lib.rmvpe import RMVPE
    from tools.realtime_denoise import create_realtime_denoiser

    torch.set_num_threads(2)
    os.environ['rmvpe_root'] = str(Path(args.onnx).resolve().parent)
    names = [dml.device_name(i) for i in range(dml.device_count())]
    adapters = cb.enumerate_adapters()
    if not names:
        raise RuntimeError('No DirectML GPU; this is not a passing real-device test')
    results = []
    for index, name in enumerate(names):
        device = dml.device(index)
        ort_index = cb.directml_onnx_index(names, index, adapters)
        os.environ[cb.ENV_DML_ORT_DEVICE] = str(ort_index)
        started = time.perf_counter()
        rate = 48000
        generator = torch.Generator().manual_seed(7)
        reference = torch.randn(rate, generator=generator) * 0.01
        signal = reference + 0.2 * torch.sin(torch.arange(rate) * (2 * np.pi * 220 / rate))
        gate, backend = create_realtime_denoiser(rate, 4 * (rate // 100), device)
        with torch.no_grad():
            source, noise = signal.to(device), reference.to(device)
            output = gate(source, noise).cpu()
            assert output.shape == signal.shape
            assert torch.isfinite(output).all()
            assert not torch.allclose(output, signal), 'Noise reduction was bypassed'
            warm = time.perf_counter()
            for _ in range(5):
                assert torch.isfinite(gate(source, noise).cpu()).all()
            block_ms = (time.perf_counter() - warm) * 1000 / 5
        del gate, source, noise
        gc.collect()
        model = RMVPE('unused.pt', is_half=False, device=device)
        f0 = model.infer_from_audio((np.sin(np.arange(16000) * 2 * np.pi * 220 / 16000) * .2).astype('float32'))
        assert len(f0) > 0 and np.isfinite(f0).all()
        assert 'DmlExecutionProvider' in model.model.get_providers()
        item = dict(gpu=name, torch_index=index, onnx_index=ort_index,
                    output_noise_backend=backend, output_noise_samples=len(output),
                    output_noise_1s_ms=block_ms, rmvpe_frames=len(f0),
                    rmvpe_median_hz=float(np.median(f0[f0 > 0])) if (f0 > 0).any() else 0,
                    seconds=time.perf_counter() - started)
        results.append(item)
        print(json.dumps(item), flush=True)
        del model
        gc.collect()
    if args.model:
        if not args.hubert:
            parser.error('--model requires --hubert')
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'rvc_ui_layout_prototype'))
        sys.argv = [sys.argv[0]]  # Config's legacy argument parser must not see this tool's flags.
        os.environ[cb.ENV_BACKEND] = cb.DIRECTML
        import file_conversion
        file_conversion.HUBERT_PATH = str(Path(args.hubert).resolve())
        engine = file_conversion.FileConversionEngine()
        settings = file_conversion.FileSettings(model_path=str(Path(args.model).resolve()), index_rate=0,
                                                f0method='rmvpe')
        signal = (.2 * np.sin(np.arange(16000) * 2 * np.pi * 220 / 16000)).astype('float32')
        started = time.perf_counter()
        converted, rate = engine._infer_audio(signal, 'generated-sine-smoke', settings)
        assert len(converted) > 0 and np.isfinite(converted).all()
        assert 'privateuseone' in str(engine.config.device)
        results.append(dict(test='sample_model_inference', device=str(engine.config.device),
                            output_samples=len(converted), output_rate=rate,
                            seconds=time.perf_counter() - started))
        engine.release()
        print(json.dumps(results[-1]), flush=True)
        # Exercise the real block engine as well, replacing only physical device discovery.
        import realtime_backend as backend
        from fairseq import checkpoint_utils
        from unittest.mock import patch
        load_hubert = checkpoint_utils.load_model_ensemble_and_task
        realtime = backend.HeadlessRealtimeEngine()
        realtime.update_devices = lambda *a: None
        realtime.set_devices = lambda *a: None
        realtime._select_stream_samplerate = lambda settings: 48000
        realtime.get_device_channels = lambda: 2
        realtime._initialize_input_enhancer = lambda settings: None
        state = dict(model_path=str(Path(args.model).resolve()), audio_input='Smoke input',
                     audio_output='Smoke output', algorithm='rmvpe', output_noise_cancel=True,
                     parameters={'サンプリング長さ': 0.25, '追加推論時間': 0.5})
        settings = backend.RealtimeSettings.from_state(state)
        started = time.perf_counter()
        with patch.object(checkpoint_utils, 'load_model_ensemble_and_task',
                          side_effect=lambda paths, **kwargs: load_hubert([args.hubert], **kwargs)):
            assert realtime.prepare(settings, warmup=True)
        assert realtime.output_denoiser is not None
        assert realtime.noise_reduce_backend == 'torchgate'
        for _ in range(3):
            block = (.2 * np.sin(np.arange(realtime.block_frame) * 2 * np.pi * 220 / 48000)).astype('float32')
            with torch.no_grad():
                output = realtime._process_rvc_block(block, settings)
            assert len(output) == realtime.block_frame and np.isfinite(output).all()
        results.append(dict(test='realtime_blocks_with_output_noise', blocks=3,
                            samples_per_block=realtime.block_frame, device=str(realtime.config.device),
                            seconds=time.perf_counter() - started))
        realtime.stop()
        print(json.dumps(results[-1]), flush=True)
    Path(args.report).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
