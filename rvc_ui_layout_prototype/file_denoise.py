"""Offline adapters for existing denoisers; no changes to the live callback.

Fresh DPDFNet history per track; flush and remove its exact signal/delivery
latency. TorchGate uses bounded overlapping windows, not realtime history.
"""
from pathlib import Path
import numpy as np

INPUT_ERROR = 'ファイルのAI入力ノイズ除去に失敗しました: {error}'
OUTPUT_ERROR = 'ファイルの出力ノイズ除去に失敗しました: {error}'
NOISE_CONTROLS = (
    ('dpdfnet_enabled', 'AI入力ノイズ除去',
     'ファイルの音声をRVC変換前にAIでノイズ除去します。処理遅延を補正し、音声の長さを維持します。'),
    ('output_noise_cancel', '出力ノイズキャンセル',
     '変換後の音声にTorchGateを適用します。長いファイルは重ね合わせて処理します。弱い声や息にも影響する場合があります。'),
)


def _check_audio(audio):
    value = np.ascontiguousarray(audio, dtype=np.float32)
    if value.ndim != 1 or not len(value) or not np.isfinite(value).all():
        raise ValueError('Invalid denoiser audio')
    return value


def denoise_input(audio, sample_rate, model_path, check=lambda: None, factory=None, *,
                  cuda_device=None, on_fallback=None):
    """Exactly len(audio) samples, fresh history, no startup lag or lost tail."""
    from tools.dpdfnet_stream import create_dpdfnet_input_enhancer, DPDFNET_MODEL_SHA256
    audio = _check_audio(audio)
    check()
    block = max(1, int(sample_rate) // 2)
    enhancer = (factory or create_dpdfnet_input_enhancer)(
        sample_rate=sample_rate, max_callback_frames=block,
        model_path=Path(model_path), expected_sha256=DPDFNET_MODEL_SHA256,
        wet_mix=1.0, enabled=True, cuda_device=cuda_device)
    try:
        if enhancer is None or not enhancer.is_ready:
            raise RuntimeError(getattr(enhancer, 'last_error', None) or 'DPDFNet unavailable')
        delay = int(enhancer.latency_samples)
        if delay < 0 or delay > sample_rate * 2:
            raise RuntimeError('Invalid DPDFNet latency')
        result = np.empty_like(audio)
        for start in range(0, len(audio) + delay, block):
            check()
            chunk = np.zeros(block, dtype=np.float32)
            available = max(0, min(block, len(audio) - start))
            chunk[:available] = audio[start:start + available]
            wet = enhancer.process_exact(chunk)
            if not enhancer.is_ready:
                raise RuntimeError(enhancer.last_error or 'DPDFNet bypassed')
            if cuda_device and on_fallback:
                warning = enhancer.take_backend_warning()
                if warning:
                    on_fallback(warning)
                    on_fallback = None
            wet = _check_audio(wet)
            if len(wet) != block:
                raise RuntimeError('DPDFNet returned the wrong sample count')
            left, right = max(start, delay), min(start + block, len(audio) + delay)
            if left < right:
                result[left-delay:right-delay] = wet[left-start:right-start]
        check()
        return result
    finally:
        if enhancer is not None:
            enhancer.close()


def denoise_output(audio, sample_rate, device, check=lambda: None, factory=None):
    """2 s windows, 1 s hops, 1 s context, normalized overlap-add.

    Pad STFT inputs to whole hops: existing TorchGate drops a partial final hop.
    Crop only context and padding, never the user's final samples.
    """
    import torch
    from tools.realtime_denoise import create_realtime_denoiser
    audio = _check_audio(audio)
    check()
    rate = int(sample_rate)
    n_fft = max(16, 4 * (rate // 100))
    fft_hop = n_fft // 4
    processor, backend = (factory or create_realtime_denoiser)(
        sr=rate, n_fft=n_fft, device=device, backend='torchgate', prop_decrease=0.9)
    if backend != 'torchgate':
        raise RuntimeError('Unexpected output denoiser')
    core, hop, context = 2 * rate, rate, rate
    weights = np.sin(np.pi * (np.arange(core) + 0.5) / core).astype(np.float32) ** 2
    result, weight_sum = np.zeros_like(audio), np.zeros_like(audio)
    try:
        with torch.no_grad():
            for start in range(-hop, len(audio), hop):
                check()
                left, right = max(0, start-context), min(len(audio), start+core+context)
                before = left - (start-context)
                padded_length = ((core + 2*context + fft_hop - 1) // fft_hop) * fft_hop
                chunk = np.zeros(padded_length, dtype=np.float32)
                chunk[before:before+right-left] = audio[left:right]
                tensor = torch.from_numpy(chunk).to(device=device, dtype=torch.float32)
                wet = processor(tensor, tensor).detach().cpu().numpy()
                wet = _check_audio(wet)
                if len(wet) < context + core:
                    raise RuntimeError('TorchGate returned too few samples')
                left, right = max(0, start), min(len(audio), start+core)
                a, b = left-start, right-start
                result[left:right] += wet[context+a:context+b] * weights[a:b]
                weight_sum[left:right] += weights[a:b]
        check()
        result /= weight_sum
        return _check_audio(result)
    finally:
        del processor
