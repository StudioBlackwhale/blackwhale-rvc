"""Prepare or reuse the local, experimental v2 F0 synthesis graph outside audio threads."""
import argparse
import hashlib
import json
import subprocess
import sys
from concurrent.futures import CancelledError
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(PROJECT))
from configs.compute_backend import ComputeUnavailableError
from infer.modules.onnx import graph_verification, vendor_ep, winml_session
from infer.modules.onnx.artifact_cache import FILES, digest, prepare

EXPORTER = PROJECT / "tools/verify_onnx_export.py"


def identity(model, device_id):
    code = hashlib.sha256()
    sources = [EXPORTER, Path(__file__).resolve(), PROJECT / "infer/modules/onnx/synthesis_probe.py",
               PROJECT / "infer/modules/onnx/export_compat.py", Path(graph_verification.__file__),
               Path(winml_session.__file__), Path(vendor_ep.__file__)]
    sources.extend(sorted((PROJECT / "infer/lib/infer_pack").rglob("*.py")))
    for src in sources:
        code.update(src.relative_to(PROJECT).as_posix().encode())
        code.update(bytes.fromhex(digest(src)))
    return dict(schema=2, graph="synth-v2-f0-file", model=digest(model), exporter=code.hexdigest(),
                opset=18, precision="fp32", device_id=device_id,
                device=graph_verification.provider_identity(device_id),
                versions=winml_session.graph_versions())


def _run(work, cancel, *args):
    command = [sys.executable, "-I", "-B", str(EXPORTER), *map(str, args)]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with subprocess.Popen(command, cwd=work, creationflags=flags, stdout=subprocess.DEVNULL) as proc:
        try:
            while proc.poll() is None:
                if cancel():
                    raise CancelledError()
                try:
                    proc.wait(timeout=0.1)
                except subprocess.TimeoutExpired:
                    pass
            if proc.returncode:
                raise subprocess.CalledProcessError(proc.returncode, command)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def verify_synth(work, payload, key, cancel, progress):
    """Verify file and realtime exports identically, including actual GPU placement."""
    results = {}
    for target in (["cpu"] if key["device_id"] is None else ["cpu", "winml"]):
        progress("verify-" + target)
        report = work / (target + ".json")
        options = ["--winml", "--device-id", key["device_id"]] if target == "winml" else []
        try:
            _run(work, cancel, "check", "synth", work, "--graph-dir", payload, "--report", report, *options)
        except subprocess.CalledProcessError as exc:
            if target == "cpu":
                raise
            provider = key["device"]["provider"]
            raise ComputeUnavailableError(f"Synthesis verification failed on {provider} ({exc.returncode})") from exc
        data = json.loads(report.read_text(encoding="utf-8"))
        if data["model_sha256"] != key["model"] or data["opsets"][""] != key["opset"]:
            raise ValueError("Export inputs mismatch")
        if target == "winml" and data["device"] != key["device"]:
            raise ComputeUnavailableError("The selected GPU changed during synthesis verification")
        results[target] = data
    return results


def prepare_synth(model, root, device_id=None, *, cancel=lambda: False, progress=lambda s: None,
                  refresh=False):
    model = Path(model).resolve(strict=True)
    if device_id is not None and (type(device_id) is not int or device_id < 0):
        raise ValueError("Invalid adapter")
    progress("identify")
    key = identity(model, device_id)

    def build(work, payload):
        progress("export")
        _run(work, cancel, "export", "synth", work, "--external", "--winml", "--model", model)
        for name in FILES:
            (work / name).rename(payload / name)

    def verify(work, payload):
        verify_synth(work, payload, key, cancel, progress)
        if identity(model, device_id) != key:
            raise ValueError("Model or exporter changed during preparation")

    path, hit = prepare(Path(root).resolve(), graph_verification.cache_key(key), build, verify,
                        cancel=cancel, refresh=refresh)
    if hit and graph_verification.provider_identity(device_id) != key["device"]:
        raise ComputeUnavailableError("The selected GPU changed while opening the synthesis cache")
    progress("reused" if hit else "created")
    return path / FILES[0], hit


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("cache", type=Path)
    parser.add_argument("--device-id", type=int, help="Also verify this AMD or Intel GPU")
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    path, hit = prepare_synth(args.model, args.cache, args.device_id, refresh=args.refresh,
                              progress=lambda s: print(s, file=sys.stderr, flush=True))
    print(json.dumps({"path": str(path), "reused": hit}))
