"""Isolate ONNX preparation and keep private input and paths out of diagnostics."""
from concurrent.futures import CancelledError
import os
from pathlib import Path
import re
import subprocess
import tempfile


def _reason(log):
    # Never forward arbitrary stderr, command lines, file names or model contents.
    log.seek(0, os.SEEK_END)
    log.seek(max(0, log.tell() - 8192))
    tail = log.read().decode("utf-8", "replace")
    classes = re.findall(r"(?m)^(?:[\w.]+\.)?([A-Z]\w{0,64}(?:Error|Exception|Failure))(?::|$)", tail)
    kind = classes[-1] if classes else "Worker failure"
    for pattern, reason in (
        (r"out of memory|not enough memory|bad_alloc", "out of memory"),
        (r"no space left|not enough space|disk full|winerror 112\b", "disk full"),
        (r"permission denied|access is denied|winerror 5\b", "access denied"),
        (r"no module named|dll load failed|specified module could not be found", "missing dependency"),
        (r"no such file|cannot find the file", "missing file"),
        (r"timeout|timed out", "timeout"),
        (r"opset|unsupported operator", "unsupported operator or opset"),
        (r"not close|mismatched elements", "numerical validation failed"),
        (r"shape mismatch|invalid dimensions", "shape mismatch"),
    ):
        if re.search(pattern, tail, re.I):
            return f"{kind} ({reason})"
    return kind


class WorkerFailure(subprocess.CalledProcessError):
    def __str__(self):
        return f"{self.cmd} failed ({self.returncode}): {self.stderr}"


def run_worker(command, work, stage, cancel):
    if cancel():
        raise CancelledError(stage)
    work = Path(work).resolve(strict=True)
    env = dict(os.environ, TEMP=str(work), TMP=str(work), TMPDIR=str(work),
               HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
               OMP_NUM_THREADS="2", MKL_NUM_THREADS="2")
    # A disk-backed handle avoids a full pipe blocking the child; closed on all exits.
    with tempfile.TemporaryFile(dir=work, mode="w+b") as log:
        with subprocess.Popen(command, cwd=work, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=log,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as child:
            try:
                while child.poll() is None:
                    if cancel():
                        raise CancelledError(stage)
                    try:
                        child.wait(timeout=0.1)
                    except subprocess.TimeoutExpired:
                        continue
                if cancel():
                    raise CancelledError(stage)
                if child.returncode:
                    raise WorkerFailure(child.returncode, stage, stderr=_reason(log))
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
