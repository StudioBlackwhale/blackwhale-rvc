"""Offline, separate-process test of the new exporter. No model is downloaded."""
import argparse
import hashlib
import importlib.metadata as meta
import json
from pathlib import Path
import sys
import time
import numpy as np

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def checksum(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def export(args):
    import torch
    import onnx
    torch.set_num_threads(2)
    torch.manual_seed(8675309)
    name = args.kind
    report = {"python": sys.executable, "version": sys.version,
              "packages": {k: meta.version(k) for k in ("onnx", "onnxscript", "onnx-ir", "torch", "numpy")},
              "type": name, "checks": [], "trace_frames": 48}
    frames = torch.export.Dim("frames", min=12, max=16384)
    if name == "tiny":
        class Tiny(torch.nn.Module):
            def forward(self, features):
                return torch.tanh(features * 0.75) + features.mean(dim=-1, keepdim=True)
        model = Tiny().eval()
        def prepare(t):
            features = torch.randn(1, t, 16)
            return (features,), model(features)
        shapes = ({1: frames},)
        names = ["features"]
    else:
        from infer.modules.onnx.synthesis_probe import make_synthesis_probe
        report["model_sha256"] = checksum(args.model)
        report["features_sha256"] = checksum(args.features) if args.features else None
        model, prepare, shapes, names, info = make_synthesis_probe(args.model, args.features, frames)
        report.update(info)

    onnx_path = args.output / (name + ".onnx")
    if onnx_path.exists():
        raise FileExistsError(onnx_path)
    with torch.no_grad():
        for t in (16, 48, 96):
            inputs, expected = prepare(t)
            actual = model(*inputs)
            torch.testing.assert_close(expected, actual, rtol=1e-5, atol=1e-6)
            arrays = dict(zip(names, [v.detach().cpu().numpy() for v in inputs], strict=True))
            target = args.output / f"{name}_{t}.npz"
            np.savez(target, expected=expected.cpu().numpy(), **arrays)
            report["checks"].append({"frames": t, "file": target.name,
                "wrapper_max_error": float((actual-expected).abs().max()), "sha256": checksum(target)})
            if t == report["trace_frames"]:
                trace_inputs = inputs
        start = time.monotonic()
        torch.onnx.export(model, trace_inputs, str(onnx_path), dynamo=True, dynamic_shapes=shapes,
                          opset_version=18, external_data=False, input_names=names,
                          output_names=["output"], verbose=False)
        report["seconds"] = time.monotonic() - start
    onnx.checker.check_model(str(onnx_path))
    graph = onnx.load(str(onnx_path))
    if args.winml:
        from infer.modules.onnx.export_compat import normalize_constant_reshapes, omit_default_output_padding
        report["original_sha256"] = checksum(onnx_path)
        report["normalized_reshapes"] = normalize_constant_reshapes(graph)
        report["omitted_zero_padding"] = omit_default_output_padding(graph)
        onnx.checker.check_model(graph)
        onnx.save_model(graph, str(onnx_path))
    if args.external:
        data = onnx_path.with_suffix(".onnx.data")
        if data.exists():
            raise FileExistsError(data)
        onnx.save_model(graph, str(onnx_path), save_as_external_data=True,
                        all_tensors_to_one_file=True, location=data.name, size_threshold=1024)
        onnx.checker.check_model(str(onnx_path))
        report["external_sha256"] = checksum(data)
    report["opsets"] = {item.domain: item.version for item in graph.opset_import}
    if report["opsets"].get("") != 18:
        raise RuntimeError(report["opsets"])
    report["sha256"] = checksum(onnx_path)
    report["size"] = onnx_path.stat().st_size
    report["inputs"] = {v.name: [d.dim_param or d.dim_value for d in v.type.tensor_type.shape.dim]
                        for v in graph.graph.input}
    save(args.output / (name + ".json"), report)
    print(json.dumps(report, ensure_ascii=True))


def check(args):
    import onnxruntime as ort
    report = json.loads((args.output / (args.kind + ".json")).read_text(encoding="utf-8"))
    onnx_path = (args.graph_dir or args.output) / (args.kind + ".onnx")
    if checksum(onnx_path) != report["sha256"]:
        raise ValueError("model hash mismatch")
    if "external_sha256" in report:
        if checksum(onnx_path.with_suffix(".onnx.data")) != report["external_sha256"]:
            raise ValueError("external weights hash mismatch")
    from infer.modules.onnx.graph_verification import probe_session
    device_id = args.device_id if args.winml else None
    with probe_session(onnx_path, device_id, args.output) as (session, placement):
        for entry in report["checks"]:
            path = args.output / entry["file"]
            if checksum(path) != entry["sha256"]:
                raise ValueError("input hash mismatch")
            with np.load(path, allow_pickle=False) as data:
                feed = {v.name: data[v.name] for v in session.get_inputs()}
                ref = data["expected"]
                start = time.monotonic()
                actual, = session.run(None, feed)
            if (actual.dtype != np.float32 or actual.shape != ref.shape
                    or not np.isfinite(actual).all() or not np.isfinite(ref).all()):
                raise ValueError((actual.shape, ref.shape))
            diff = actual.astype("float64") - ref
            entry.update(seconds=time.monotonic()-start, shape=list(actual.shape),
                         max_error=float(abs(diff).max()), rmse=float(np.sqrt(np.mean(diff**2))),
                         reference_rms=float(np.sqrt(np.mean(ref.astype("float64")**2))))
            print(entry)
    report.update(placement, device_id=device_id, ort=ort.__version__, reloaded_by=sys.executable)
    save(args.report, report)
    for entry in report["checks"]:
        if entry["max_error"] > (1e-6 if args.kind == "tiny" else 1e-3):
            raise AssertionError(entry)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["export", "check"])
    p.add_argument("kind", choices=["tiny", "synth"])
    p.add_argument("output", type=Path)
    p.add_argument("--winml", action="store_true", help="normalize for export or verify the selected vendor GPU")
    p.add_argument("--device-id", type=int, default=0)
    p.add_argument("--external", action="store_true", help="export synth weights in a sidecar file")
    p.add_argument("--graph-dir", type=Path, help="verify staged graph separately from scratch input files")
    p.add_argument("--report", type=Path)
    p.add_argument("--model", type=Path)
    p.add_argument("--features", type=Path)
    args = p.parse_args()
    if args.external and (args.kind != "synth" or args.action != "export"):
        p.error("--external only applies to synthesis export")
    if args.device_id < 0:
        p.error("Invalid device ID")
    if args.action == "check" and not args.report:
        p.error("--report required for check")
    if args.action == "export" and args.kind == "synth" and not args.model:
        p.error("--model required for synthesis")
    args.output.mkdir(parents=True, exist_ok=True)
    (export if args.action == "export" else check)(args)


if __name__ == "__main__":
    main()
