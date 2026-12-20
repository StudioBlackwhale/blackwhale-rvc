"""Explicit ONNX GPU inference for local v2 F0 validation, with no device auto-selection."""
from concurrent.futures import CancelledError
from dataclasses import dataclass
from functools import lru_cache
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace

from configs.compute_backend import ComputeUnavailableError
from . import graph_cache_guard
from .winml_session import device_info, open_session


def _check(cancel):
    if cancel is not None and cancel():
        raise CancelledError()


def _progress(callback, prefix):
    def emit(stage):
        if callback is not None:
            callback(prefix + "/" + stage)
    return emit


@lru_cache(maxsize=8)
def _probe_pitch(path, size, modified, index, provider, luid, version, cache_root):
    """Require measured RMVPE work on this GPU once per process and model revision."""
    import numpy as np
    from .graph_verification import probe_session

    cache_root.mkdir(parents=True, exist_ok=True)
    try:
        with TemporaryDirectory(prefix="pitch-", dir=cache_root) as folder:
            with probe_session(path, index, folder) as (session, report):
                if any(report["device"][k] != v for k, v in (
                        ("provider", provider), ("LUID", luid), ("version", version))):
                    raise ComputeUnavailableError("Adapter changed while verifying RMVPE")
                name = session.get_inputs()[0].name
                result, = session.run(None, {name: np.zeros((1, 128, 64), dtype=np.float32)})
                if result.shape != (1, 64, 360) or not np.isfinite(result).all():
                    raise ComputeUnavailableError("Invalid RMVPE GPU output")
    except RuntimeError as exc:
        raise ComputeUnavailableError(f"RMVPE validation failed on {provider}: {exc}") from exc


class OnnxPitch:
    """Use RVC's original CPU mel and pitch decoding around the local RMVPE graph."""
    def __init__(self, session):
        from infer.lib.rmvpe import RMVPE
        self.session = session
        self._pitch = RMVPE(None, False, device="cpu", onnx_session=session)

    def infer_from_audio(self, *args, **kwargs):
        return self._pitch.infer_from_audio(*args, **kwargs)

    def close(self):
        self.session.close()


@dataclass(frozen=True)
class WindowsML:
    """A device number refers to an explicit DXGI index. None requests test-only ORT CPU."""
    cache_root: Path
    device_id: int | None

    def __post_init__(self):
        if not Path(self.cache_root).is_absolute():
            raise ValueError("Use an absolute, private cache directory")
        object.__setattr__(self, "cache_root", Path(self.cache_root).resolve())
        if self.device_id is not None:
            if type(self.device_id) is not int or self.device_id < 0:
                raise ValueError("Invalid DXGI index")

    def prepare_shared(self, assets, *, cancel=None, progress=None):
        from .hubert_runtime import prepare_hubert
        _check(cancel)
        assets = Path(assets)
        before = device_info(self.device_id) if self.device_id is not None else None
        encoder = prepare_hubert(assets / "hubert/hubert_base", self.cache_root,
                                 device_id=self.device_id, cancel=cancel,
                                 progress=_progress(progress, "hubert"))
        session = None
        try:
            _check(cancel)
            _progress(progress, "rmvpe")("load")
            path = assets / "rmvpe/rmvpe.onnx"
            if before:
                stat = path.stat()
                _probe_pitch(path, stat.st_size, stat.st_mtime_ns, self.device_id, before["provider"],
                             before["LUID"], before["version"], self.cache_root)
                _check(cancel)
            session = open_session(path, self.device_id)
            pitch = OnnxPitch(session)
            if before and any(before[k] != session.device[k] for k in ("LUID", "provider", "version")):
                raise ComputeUnavailableError("Adapter changed while loading the shared models")
            _check(cancel)
            return encoder, pitch
        except BaseException:
            if session is not None:
                session.close()
            encoder.close()
            raise

    def prepare_file(self, path, *, cancel=None, progress=None):
        from tools.prepare_onnx_cache import prepare_synth
        from .artifact_cache import digest
        _check(cancel)
        path = Path(path).resolve(strict=True)
        before = device_info(self.device_id) if self.device_id is not None else None
        model_hash = digest(path)
        voice = FileSynth(path)
        _check(cancel)
        with graph_cache_guard.session_access(self.cache_root, cancel) as retain:
            graph, reused = prepare_synth(path, self.cache_root, self.device_id,
                                          cancel=cancel or (lambda: False),
                                          progress=_progress(progress, "synth"))
            if digest(path) != model_hash:
                raise RuntimeError("Voice model changed while preparing the graph")
            _check(cancel)
            session = open_session(graph, self.device_id)
            try:
                _check(cancel)
                if before and any(before[k] != session.device[k] for k in ("LUID", "provider", "version")):
                    raise ComputeUnavailableError("Adapter changed while loading the voice model")
                voice.bind(session, reused)
                return retain(voice)
            except BaseException:
                session.close()
                raise

    @staticmethod
    def file_config():
        # Match the existing FP32 file pipeline. Only neural inference is on the adapter.
        # Avoid changing the app's global Config singleton when comparing backends.
        return SimpleNamespace(device="cpu", is_half=False, x_pad=1, x_query=6,
                               x_center=38, x_max=41, use_jit=False, cuda_graph=False)


class FileSynth:
    """Supply unscaled noise and the original source module to the cached synthesis graph."""
    def __init__(self, path):
        from .winml_voice import load_source
        self.source, self.sample_rate, self.channels = load_source(path)
        self.upp = self.sample_rate // 100
        self.session = None

    def bind(self, session, reused):
        names = {value.name for value in session.get_inputs()}
        if names != {"phone", "lengths", "pitch", "sid", "noise", "harmonic"}:
            raise ValueError("Unexpected synthesis graph signature")
        self.session, self.reused = session, reused

    def infer(self, phone, lengths, pitch, pitchf, sid):
        import numpy as np
        import torch
        n = int(lengths.item())
        if (not 12 <= n <= 16384 or phone.shape != (1, n, 768)
                or pitch.shape != (1, n) or pitchf.shape != (1, n)):
            raise ValueError("Misaligned or unsupported file synthesis segment")
        with torch.no_grad():
            noise = torch.randn(1, self.channels, n, dtype=torch.float32, device="cpu")
            harmonic = self.source(pitchf.float(), self.upp)[0]
            feed = dict(phone=phone.float(), lengths=lengths.long(), pitch=pitch.long(),
                        sid=sid.long(), noise=noise, harmonic=harmonic)
            audio, = self.session.run(None, {k: v.detach().contiguous().numpy() for k, v in feed.items()})
        if audio.shape != (1, 1, n * self.upp) or not np.isfinite(audio).all():
            raise RuntimeError("Invalid synthesis output")
        return (torch.from_numpy(audio),)

    def close(self):
        if self.session is not None:
            self.session.close()
            graph_cache_guard.release(self)
