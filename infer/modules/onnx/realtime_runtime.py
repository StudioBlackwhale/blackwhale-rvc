"""Fixed-window v2 F0 ONNX synthesis for the realtime CPU and vendor GPU paths.

Prepare on a worker before stream startup. An adapter owns one session and only
accepts its prepared geometry. Keep the normal resampling and SOLA in the caller.
"""
from concurrent.futures import CancelledError
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
import subprocess
import sys
import threading

import numpy as np
import torch
from torch import nn

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from infer.modules.onnx import graph_cache_guard
from infer.modules.onnx import artifact_cache, graph_verification, winml_voice
from infer.modules.onnx.winml_voice import load_source as _source, read_checkpoint as _checkpoint

_INPUTS = ("phone", "lengths", "pitch", "sid", "noise", "harmonic")


@dataclass(frozen=True)
class Window:
    frames: int
    skip_head: int
    return_length: int
    return_length2: int

    def __post_init__(self):
        if not all(type(v) is int for v in vars(self).values()):
            raise ValueError("Expected integral realtime frame counts")
        if (self.skip_head < 0 or self.return_length < 1 or self.return_length2 < 1
                or self.skip_head + self.return_length > self.frames):
            raise ValueError("Invalid realtime synthesis window")

    @property
    def flow_head(self):
        # Mirror the original synthesizer's 24-frame lookback for reverse flow.
        return max(0, self.skip_head - 24)


def _excitation(source, window, channels, upp, f0):
    # Draw unit noise before the NSF generator, exactly as in net.infer. The
    # graph applies infer_noise_scale once. The caller already corrected f0.
    noise = torch.randn(1, channels, window.frames - window.flow_head,
                        device="cpu", dtype=torch.float32)
    head = window.skip_head
    harmonic = source(f0[:, head:head + window.return_length], upp)[0]
    return noise, harmonic


class _RealtimeGraph(nn.Module):
    def __init__(self, net, window):
        super().__init__()
        from infer.modules.onnx.synthesis_probe import SuppliedSource

        self.net = net
        self.window = window
        self.net.dec.m_source = SuppliedSource()

    def forward(self, phone, lengths, pitch, sid, noise, harmonic):
        w = self.window
        g = self.net.emb_g(sid).unsqueeze(-1)
        mean, logs, mask = self.net.enc_p.forward_cuda_graph(phone, pitch, lengths, w.flow_head)
        sample = (mean + torch.exp(logs) * noise * self.net.infer_noise_scale) * mask
        z = self.net.flow(sample, mask, g=g, reverse=True)
        start = w.skip_head - w.flow_head
        end = start + w.return_length
        latent = z[:, :, start:end] * mask[:, :, start:end]
        return self.net.dec.forward_cuda_graph(latent, harmonic, g=g, n_res=w.return_length2)


def _save_graph(graph, dest, weights_path):
    """Write the whole sidecar once, within the unpublished cache generation."""
    from onnx.external_data_helper import set_external_data

    with weights_path.open("xb") as stream:
        for tensor in graph.graph.initializer:
            if not tensor.HasField("raw_data"):
                continue
            data = tensor.raw_data
            if len(data) < 1024:
                continue
            set_external_data(tensor, location=weights_path.name, offset=stream.tell(), length=len(data))
            stream.write(data)
            tensor.ClearField("raw_data")
    dest.write_bytes(graph.SerializeToString())


@torch.no_grad()
def _export(model, work, window):
    """Child only. Validate with the original torch path before replacing its source."""
    import onnx
    from infer.lib.infer_pack.models import SynthesizerTrnMs768NSFsid
    from infer.modules.onnx.export_compat import normalize_constant_reshapes, omit_default_output_padding

    torch.set_num_threads(2)
    torch.manual_seed(8675309)
    checksum = artifact_cache.digest(model)
    config, weights = _checkpoint(model)
    net = SynthesizerTrnMs768NSFsid(*config, is_half=False)
    del net.enc_q
    ignored = [k for k in weights if k.startswith("enc_q.")]
    loaded = net.load_state_dict({k: v for k, v in weights.items() if k not in ignored}, strict=True)
    del weights
    net.eval()
    net.remove_weight_norm()
    phone = torch.randn(1, window.frames, 768) * 0.1
    lengths = torch.tensor([window.frames])
    pitch = torch.full((1, window.frames), 64, dtype=torch.long)
    f0 = torch.linspace(120, 216, window.frames).unsqueeze(0)
    sid = torch.zeros(1, dtype=torch.long)
    rng = torch.get_rng_state()
    ref = net.infer_cuda_graph(phone, lengths, pitch, f0, sid, window.skip_head,
                               window.return_length, window.return_length2)
    torch.set_rng_state(rng)
    noise, harmonic = _excitation(net.dec.m_source, window, net.inter_channels, net.dec.upp, f0)
    args = phone, lengths, pitch, sid, noise, harmonic
    wrapper = _RealtimeGraph(net, window).eval()
    torch.testing.assert_close(ref, wrapper(*args), rtol=1e-5, atol=1e-6)
    inputs = work / "block.npz"
    np.savez(inputs, expected=ref.numpy(), **{k: v.numpy() for k, v in zip(_INPUTS, args)})
    dest = work / "graph" / artifact_cache.FILES[0]
    weights_path = dest.parent / artifact_cache.FILES[1]
    torch.onnx.export(wrapper, args, str(dest), opset_version=18, dynamo=True, external_data=False,
                      input_names=list(_INPUTS), output_names=["output"], verbose=False)
    graph = onnx.load(str(dest))
    normalize_constant_reshapes(graph)
    omit_default_output_padding(graph)
    onnx.checker.check_model(graph)
    _save_graph(graph, dest, weights_path)
    onnx.checker.check_model(str(dest))
    report = dict(model_sha256=checksum, sha256=artifact_cache.digest(dest),
                  external_sha256=artifact_cache.digest(weights_path),
                  opsets={op.domain: op.version for op in graph.opset_import},
                  noise_scale=net.infer_noise_scale, ignored_training_keys=ignored,
                  missing=loaded.missing_keys, unexpected=loaded.unexpected_keys,
                  checks=[dict(file=inputs.name, sha256=artifact_cache.digest(inputs))])
    (work / "synth.json").write_text(json.dumps(report, allow_nan=False), encoding="utf-8")


def _run_export(model, work, window, cancel):
    command = [sys.executable, "-I", "-B", str(Path(__file__).resolve()), str(model),
               str(work), json.dumps(asdict(window))]
    with subprocess.Popen(command, cwd=work, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                          stdout=subprocess.DEVNULL) as child:
        try:
            while child.poll() is None:
                if cancel():
                    raise CancelledError("Realtime export cancelled")
                try:
                    child.wait(timeout=0.1)
                except subprocess.TimeoutExpired:
                    pass
            if child.returncode:
                raise subprocess.CalledProcessError(child.returncode, command)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()


def _identity(model, window, device_id):
    from tools.prepare_onnx_cache import identity

    key = identity(model, device_id)
    key.update(graph="synth-v2-f0-realtime", window=asdict(window),
               voice_loader=artifact_cache.digest(Path(winml_voice.__file__)),
               realtime_exporter=artifact_cache.digest(Path(__file__)))
    return key


def _frame_count(value):
    if isinstance(value, torch.Tensor):
        if value.device.type != "cpu" or value.dtype != torch.long or value.numel() != 1:
            raise ValueError("Expected one CPU int64 frame count")
        return value.item()
    return value


class RealtimeSynth:
    def __init__(self, session, source, sample_rate, channels, window, reused, verification):
        self._session = session
        self._source = source
        self._channels = channels
        self.sample_rate = sample_rate
        self.window = window
        self.reused = reused
        self.verification = verification
        self._guard = threading.Lock()

    @property
    def session(self):
        return self._session

    def close(self):
        # Close outside the callback. Do not release an in-flight session.
        with self._guard:
            if self._session is not None:
                self._session.close()
                self._session = None
                graph_cache_guard.release(self)

    @torch.no_grad()
    def infer(self, phone, lengths, pitch, pitchf, sid, skip_head, return_length, return_length2):
        if not self._guard.acquire(blocking=False):
            raise RuntimeError("Realtime synthesis session already in use")
        try:
            if self._session is None:
                raise RuntimeError("Realtime synthesis session closed")
            w = self.window
            if Window(*map(_frame_count, (lengths, skip_head, return_length, return_length2))) != w:
                raise ValueError("Realtime window changed, prepare a new session outside the stream")
            for value, shape, dtype in ((phone, (1, w.frames, 768), torch.float32),
                                        (lengths, (1,), torch.long),
                                        (pitch, (1, w.frames), torch.long),
                                        (pitchf, (1, w.frames), torch.float32),
                                        (sid, (1,), torch.long)):
                if (not isinstance(value, torch.Tensor) or value.device.type != "cpu"
                        or value.shape != shape or value.dtype != dtype):
                    raise ValueError("Invalid realtime synthesis input")
            if sid.item() != 0 or pitch.min().item() < 0 or pitch.max().item() >= 256:
                raise ValueError("Expected speaker zero and valid coarse pitch")
            upp = self.sample_rate // 100
            noise, harmonic = _excitation(self._source, w, self._channels, upp, pitchf)
            values = phone, lengths, pitch, sid, noise, harmonic
            feed = {k: v.detach().contiguous().numpy() for k, v in zip(_INPUTS, values)}
            output, = self._session.run(None, feed)
            if (output.dtype != np.float32 or output.shape != (1, 1, w.return_length2 * upp)
                    or not np.isfinite(output).all()):
                raise ValueError("Invalid realtime synthesis output")
            return (torch.from_numpy(output),)
        finally:
            self._guard.release()


def prepare_realtime(model_path, cache_root, *, frames, skip_head, return_length, return_length2,
                     device_id=None, cancel=None, progress=None, refresh=False):
    """Create or reuse a verified graph and open a single-stream inference session."""
    from infer.modules.onnx.winml_session import open_session
    from tools.prepare_onnx_cache import verify_synth

    cancel = cancel if cancel is not None else lambda: False
    progress = progress if progress is not None else lambda phase: None
    if device_id is not None and (type(device_id) is not int or device_id < 0):
        raise ValueError("Invalid adapter")
    window = Window(frames, skip_head, return_length, return_length2)
    artifact_cache._check(cancel)
    model = Path(model_path).resolve(strict=True)
    progress("identify")
    key = _identity(model, window, device_id)
    source, rate, channels = _source(model)
    verification = {}

    def build(work, payload):
        progress("export")
        _run_export(model, work, window, cancel)

    def verify(work, payload):
        verification.update(verify_synth(work, payload, key, cancel, progress))
        if _identity(model, window, device_id) != key:
            raise ValueError("Realtime model or exporter changed")

    with graph_cache_guard.session_access(cache_root, cancel) as retain:
        folder, hit = artifact_cache.prepare(Path(cache_root).resolve(), graph_verification.cache_key(key),
                                             build, verify, cancel=cancel, refresh=refresh)
        if hit and _identity(model, window, device_id) != key:
            raise ValueError("Realtime model or exporter changed")
        progress("reused" if hit else "created")
        artifact_cache._check(cancel)
        session = open_session(folder / artifact_cache.FILES[0], device_id)
        try:
            artifact_cache._check(cancel)
            graph_verification.check_device(session, key["device"])
            if {i.name for i in session.get_inputs()} != set(_INPUTS):
                raise ValueError("Realtime graph input names changed")
            return retain(RealtimeSynth(session, source, rate, channels, window, hit, verification))
        except BaseException:
            session.close()
            raise


if __name__ == "__main__":
    _export(Path(sys.argv[1]), Path(sys.argv[2]), Window(**json.loads(sys.argv[3])))
