"""Offline RVC HuBERT inference with a verified, locally prepared ONNX encoder.

Export and validation are separate processes. Only call prepare_hubert on a
preparation worker, before entering real-time processing. No network access,
installation writes or alternate checkpoints are needed.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
from concurrent.futures import CancelledError
from types import SimpleNamespace

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from configs.compute_backend import ComputeUnavailableError
from infer.lib import hubert
from infer.modules.onnx import graph_cache_guard
from infer.modules.onnx import artifact_cache, export_compat, graph_verification, vendor_ep, winml_session

_FILES = ("encoder.onnx", "encoder.onnx.data")
_OPSET = 18
_LENGTHS = (400, 720, 12800, 13120)


def _open_session(path, device_id):
    return winml_session.open_session(path, device_id)


class HubertEncoder:
    """Fairseq-style interface used by extract_hubert_features for a single waveform."""

    def __init__(self, session, path, reused):
        self.session = session
        self.path = path
        self.reused = reused

    def extract_features(self, source, padding_mask=None, output_layer=12):
        import numpy as np
        import torch

        if (source.ndim != 2 or source.shape[0] != 1 or source.shape[1] < 400
                or source.device.type != "cpu" or source.dtype != torch.float32):
            raise ValueError("ONNX HuBERT needs one CPU float32 waveform with at least 400 samples")
        if padding_mask is not None and (
                padding_mask.dtype != torch.bool or padding_mask.shape != source.shape
                or padding_mask.device.type != "cpu" or padding_mask.any().item()):
            raise ValueError("ONNX HuBERT does not accept padded audio")
        if output_layer not in (9, 12):
            raise ValueError("ONNX HuBERT supports only RVC layers 9 and 12")
        name, width = ("v1", 256) if output_layer == 9 else ("v2", 768)
        wave = source.detach().contiguous().numpy()
        (features,) = self.session.run([name], {"waveform": wave})
        if (features.shape != (1, 1 + (wave.shape[1] - 400) // 320, width)
                or features.dtype != np.float32 or not np.isfinite(features).all()):
            raise ValueError("Invalid ONNX HuBERT features")
        return torch.from_numpy(features), None

    @staticmethod
    def final_proj(features):
        # The v1 output already contains the checkpoint's layer-9 projection.
        if features.ndim != 3 or features.shape[-1] != 256:
            raise ValueError("Expected projected RVC v1 features")
        return features

    def to(self, device):
        if str(device).split(":", 1)[0] != "cpu":
            raise ValueError("The ONNX provider is selected when the session is prepared")
        return self

    def half(self):
        raise ValueError("The ONNX HuBERT graph requires float32")

    def float(self):
        return self

    def eval(self):
        return self

    def close(self):
        self.session.close()
        graph_cache_guard.release(self)


def _identity(source, device_id):
    hubert.verify_hubert_assets(source)
    return dict(schema=2, graph="hubert-v1-v2", precision="fp32", opset=_OPSET,
                device_id=device_id, device=graph_verification.provider_identity(device_id),
                assets=dict(hubert.HUBERT_SHA256),
                versions=winml_session.graph_versions("transformers", "safetensors"),
                code={p.name: artifact_cache.digest(p) for p in
                      map(Path, (__file__, hubert.__file__, export_compat.__file__,
                                 graph_verification.__file__, winml_session.__file__, vendor_ep.__file__))})


def _check_cancel(cancel):
    if cancel():
        raise CancelledError("HuBERT preparation cancelled")


def _worker(work, stage, source, device_id, cancel):
    _check_cancel(cancel)
    command = [sys.executable, "-I", "-B", str(Path(__file__).resolve()), stage, str(source), str(work.resolve(strict=True))]
    if device_id is not None:
        command.append(str(device_id))
    env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
               TEMP=str(work), TMP=str(work), OMP_NUM_THREADS="2", MKL_NUM_THREADS="2")
    with (work / "worker.log").open("w+b") as log:
        with subprocess.Popen(command, cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
            try:
                while process.poll() is None:
                    _check_cancel(cancel)
                    try:
                        process.wait(timeout=0.1)
                    except subprocess.TimeoutExpired:
                        pass
                if process.returncode:
                    log.seek(max(0, log.tell() - 2048))
                    detail = log.read().decode("utf-8", "replace").strip()
                    error = RuntimeError if device_id is None else ComputeUnavailableError
                    raise error(f"HuBERT {stage} failed ({process.returncode}): {detail}")
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()


def prepare_hubert(source_dir, cache_root, *, device_id=None, cancel=None, progress=None):
    """Build or reuse both output layers, then open the requested execution provider."""
    if device_id is not None and (type(device_id) is not int or device_id < 0):
        raise ValueError("Invalid HuBERT adapter")
    if cancel is None:
        cancel = lambda: False
    if progress is None:
        progress = lambda stage: None
    _check_cancel(cancel)
    progress("identify")
    source = Path(source_dir).resolve(strict=True)
    identity = _identity(source, device_id)

    def build(work, payload):
        progress("export")
        _worker(work, "export", source, None, cancel)

    def verify(work, payload):
        progress("verify-cpu")
        _worker(work, "verify", source, None, cancel)
        if device_id is not None:
            progress("verify-winml")
            _worker(work, "verify", source, device_id, cancel)
            report = json.loads((work / "winml.json").read_text(encoding="utf-8"))
            if report["device"] != identity["device"]:
                raise ComputeUnavailableError("The selected GPU changed during HuBERT verification")
        if identity != _identity(source, device_id):
            raise ValueError("HuBERT source or exporter changed during preparation")

    with graph_cache_guard.session_access(cache_root, cancel) as retain:
        folder, reused = artifact_cache.prepare(Path(cache_root).resolve(), graph_verification.cache_key(identity),
                                                 build, verify, cancel=cancel, files=_FILES)
        progress("reused" if reused else "created")
        _check_cancel(cancel)
        path = folder / _FILES[0]
        session = _open_session(path, device_id)
        try:
            _check_cancel(cancel)
            graph_verification.check_device(session, identity["device"])
            return retain(HubertEncoder(session, path, reused))
        except BaseException:
            session.close()
            raise


def _export(source, payload):
    import numpy as np
    import onnx
    import torch
    import torch.nn.functional as F

    class Encoder(torch.nn.Module):
        def __init__(self, model):
            super().__init__()
            self.hubert = model

        def forward(self, waveform):
            model = self.hubert
            enc = model.encoder
            h = model.feature_projection(model.feature_extractor(waveform).transpose(1, 2))
            h = enc.dropout(enc.layer_norm(h + enc.pos_conv_embed(h)))
            n = h.shape[1]
            # Match Fairseq's padding *after* positional embedding at odd lengths.
            end = n + n % 2
            h = F.pad(h, (0, 0, 0, 1))[:, :end]
            mask = F.pad(h.new_zeros((1, 1, 1, n)), (0, 1), value=float("-inf"))[:, :, :, :end]
            for i, layer in enumerate(enc.layers, 1):
                h = layer(h, attention_mask=mask, output_attentions=False)[0]
                if i == 9:
                    v1 = model.final_proj(h[:, :n])
            return v1, h[:, :n]

    torch.set_num_threads(2)
    config = SimpleNamespace(device="cpu", is_half=False)
    model = hubert.load_hubert(config, source, attention="sdpa")
    references = {}
    with torch.no_grad():
        for n in _LENGTHS:
            t = torch.arange(n, dtype=torch.float32) / 16000
            wave = (0.14 * torch.sin(2 * torch.pi * (173 * t + 21 * t.square()))).reshape(1, n)
            references[f"{n}_wave"] = wave.numpy()
            for version in ("v1", "v2"):
                features = hubert.extract_hubert_features(model, wave, version)
                references[f"{n}_{version}"] = features.numpy()
    np.savez(payload.parent / "reference.npz", **references)
    del model
    wrapper = Encoder(hubert.load_hubert(config, source, attention="eager")).eval()
    path = payload / _FILES[0]
    torch.onnx.export(wrapper, (torch.from_numpy(references["12800_wave"]),), str(path),
                      input_names=["waveform"], output_names=["v1", "v2"],
                      dynamic_shapes=({1: torch.export.Dim.AUTO},), opset_version=_OPSET,
                      dynamo=True, external_data=True, optimize=True, verbose=False)
    graph = onnx.load(str(path), load_external_data=False)
    if not any(not item.domain and item.version == _OPSET for item in graph.opset_import):
        raise ValueError("Unexpected HuBERT opset")
    export_compat.normalize_constant_reshapes(graph)
    onnx.save_model(graph, str(path))
    onnx.checker.check_model(str(path))


def _verify(payload, device_id):
    import numpy as np
    path = payload / _FILES[0]
    with graph_verification.probe_session(path, device_id, payload.parent) as (session, report):
        with np.load(payload.parent / "reference.npz", allow_pickle=False) as refs:
            for n in _LENGTHS:
                outputs = session.run(["v1", "v2"], {"waveform": refs[f"{n}_wave"]})
                for name, value in zip(("v1", "v2"), outputs, strict=True):
                    expected = refs[f"{n}_{name}"]
                    if value.shape != expected.shape or value.dtype != np.float32:
                        raise ValueError("Invalid HuBERT output dimensions or precision")
                    np.testing.assert_allclose(value, expected, atol=0.002, rtol=0, equal_nan=False)
    if device_id is not None:
        (payload.parent / "winml.json").write_text(json.dumps(report), encoding="utf-8")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("export", "verify"))
    parser.add_argument("source", type=Path)
    parser.add_argument("work", type=Path)
    parser.add_argument("device_id", nargs="?", type=int)
    args = parser.parse_args()
    # The Windows launchers reset the working directory to the application root.
    if not args.work.is_absolute() or not (args.work / "graph").is_dir():
        parser.error("A prepared absolute workspace is required")
    target = args.work / "graph"
    if args.stage == "export":
        _export(args.source, target)
    else:
        _verify(target, args.device_id)
