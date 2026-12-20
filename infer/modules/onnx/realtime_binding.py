"""Prepared ONNX GPU resources owned by one opt-in realtime engine."""
from concurrent.futures import CancelledError
from contextlib import ExitStack
from dataclasses import dataclass
import math

from configs.compute_backend import ComputeUnavailableError


@dataclass(frozen=True)
class RealtimeBinding:
    hubert: object
    pitch: object
    synth: object
    shape: tuple
    _resources: ExitStack

    def close(self):
        self._resources.close()


def synthesis_shape(timing, formant):
    # RVC.infer uses one frame per 160 samples at 16 kHz. Only the decoder's
    # output span is stretched; past context and lookahead must stay intact.
    length = timing.return_length
    return (timing.total // timing.quantum, timing.skip_head, length,
            math.ceil(length * pow(2, formant / 12)))


def validate_settings(settings):
    if settings.f0method != "rmvpe":
        raise ValueError("ONNX GPU realtime currently requires RMVPE")
    if not math.isfinite(settings.formant):
        raise ValueError("Invalid realtime formant")


def prepare_binding(backend, assets, settings, config, timing, *, cancel, progress=None):
    """Create private sessions off the callback. No session crosses engine boundaries."""
    validate_settings(settings)
    if str(config.device) != "cpu" or config.is_half or config.use_jit:
        raise ValueError("ONNX GPU requires CPU FP32 preprocessing without JIT")
    shape = synthesis_shape(timing, settings.formant)
    frames, skip, length, adjusted = shape

    def check():
        if cancel():
            raise CancelledError()

    def notify(stage):
        if progress:
            progress(stage)
        check()

    check()
    # Validate and export the voice model before allocating the shared encoders.
    from .realtime_runtime import prepare_realtime
    from .winml_session import device_info
    adapter = device_info(backend.device_id) if backend.device_id is not None else None
    with ExitStack() as resources:
        synth = prepare_realtime(
            settings.model_path, backend.cache_root, frames=frames, skip_head=skip,
            return_length=length, return_length2=adjusted, device_id=backend.device_id,
            cancel=cancel, progress=lambda stage: notify("synth/" + stage),
        )
        resources.callback(synth.close)
        check()
        hubert, pitch = backend.prepare_shared(assets, cancel=cancel, progress=notify)
        resources.callback(hubert.close)
        resources.callback(pitch.close)
        check()
        if adapter is not None:
            for obj in (hubert, pitch, synth):
                if not obj.session.device or obj.session.device.get("LUID") != adapter["LUID"]:
                    raise ComputeUnavailableError("ONNX GPU adapter changed during realtime preparation")
        return RealtimeBinding(hubert, pitch, synth, shape, resources.pop_all())
