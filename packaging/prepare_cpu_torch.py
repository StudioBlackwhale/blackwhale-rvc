"""Create a fresh CPU-torch runtime in an empty, private build stage. No network access.

Both builds use CPython 3.14 x64, the same torchaudio and the same AMD and Intel
providers. Only the Windows torch wheel differs. Copy assets and notices separately.
The build host needs Python 3.11+. Never run against a destination in use.
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tempfile
import zipfile


WHEEL = "torch-2.15.0+cpu-cp314-cp314-win_amd64.whl"
WHEEL_SHA256 = "8c145170f1ad54edd1ef1da3c872a4a8ada202e24894893df4ed2fc75a8322af"
CPU_DIST = "torch-2.15.0+cpu.dist-info"
GPU_DIST = "torch-2.15.0+cu132.dist-info"
RECORD = CPU_DIST + "/RECORD"
RECORD_SHA256 = "d42ed4afd8a7cd5eb1bfa00cc1665fc8a92e012e4edd1aa8d1b5f4a103c145aa"
SITE = "Lib/site-packages"
TORCH = frozenset(("torch", "functorch", "torchgen"))
# Only torch console-script wrappers, never other packages' bin entries.
WRAPPERS = frozenset(("bin/torchfrtrace.exe", "bin/torchrun.exe"))
CUDA_LIBRARY = re.compile(
    r"^(?:c10_cuda|torch_cuda(?:_linalg)?|caffe2_nvrtc|nvcuda|nvperf_host|"
    r"(?:cuda(?:rt)?|cudnn|cublas|cufft|curand|cusolver|cusparse|cupti|"
    r"nvjitlink|nvrtc|nvtoolsext|nvtx|nvfatbin|nvjpeg|npp|cufile|cublaslt)[\w.-]*)\.dll$",
    re.IGNORECASE,
)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check_path(path):
    if not path.is_absolute() or ".." in path.parts or path.drive.startswith("\\\\"):
        raise ValueError(f"Expected a local absolute path: {path}")
    for part in (*reversed(path.parents), path):
        if not part.exists() and not part.is_symlink():
            continue
        st = part.lstat()
        if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"Redirected path: {part}")
    if path.resolve() != path:
        raise ValueError(f"Unexpected path alias: {path}")


def walk(folder):
    """Check and enumerate exact files, refusing links and junctions."""
    with os.scandir(folder) as entries:
        for entry in entries:
            path = Path(entry.path)
            st = entry.stat(follow_symlinks=False)
            if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
                raise ValueError(f"Unexpected reparse point in stage: {path}")
            if stat.S_ISDIR(st.st_mode):
                yield from walk(path)
            elif stat.S_ISREG(st.st_mode):
                yield path, st.st_size
            else:
                raise ValueError(f"Unexpected non-file in stage: {path}")


def wheel_entries(record):
    if hashlib.sha256(record).hexdigest() != RECORD_SHA256:
        raise ValueError("CPU torch wheel RECORD changed")
    entries = {}
    for name, checksum, size in csv.reader(io.StringIO(record.decode("utf-8"))):
        parts = PurePosixPath(name).parts
        if not parts or parts[0] not in TORCH | {CPU_DIST} or ".." in parts or "\\" in name or ":" in name:
            raise ValueError(f"Unexpected wheel path: {name}")
        if name != RECORD:
            if not checksum.startswith("sha256="):
                raise ValueError(f"Unpinned CPU wheel entry: {name}")
            entries[name] = int(size), base64.urlsafe_b64decode(checksum[7:] + "=").hex()
    entries[RECORD] = len(record), RECORD_SHA256
    return entries


def verify_cpu_runtime(runtime):
    """Pin all Windows CPU torch files, including extension modules and DLLs."""
    check_path(runtime)
    site = runtime / SITE
    record = site / RECORD
    check_path(record)
    entries = wheel_entries(record.read_bytes())
    for p, size in walk(site):
        key = p.relative_to(site).as_posix()
        top = key.split("/", 1)[0]
        if (top.lower().startswith("torch-") and top.lower().endswith(".dist-info")
                and top != CPU_DIST) or key.lower() in WRAPPERS:
            raise ValueError(f"Conflicting torch version or launcher: {p}")
        if top in TORCH or top == CPU_DIST:
            if p.suffix == ".pyc" and "__pycache__" in p.parts:
                continue
            if entries.pop(key, None) != (size, digest(p)):
                raise ValueError(f"Unexpected CPU torch file or digest: {p}")
    if entries:
        raise ValueError(f"Missing CPU torch files: {sorted(entries)[:3]}")


def check_for_cuda(root, components):
    """Detect leftover SDK DLLs outside torch and renamed copies of reviewed binaries."""
    check_path(root)
    pinned = {}
    for item in components["files"]:
        pinned.setdefault(item["size"], set()).add(item["sha256"])
    for p, size in walk(root):
        if CUDA_LIBRARY.fullmatch(p.name) or (size in pinned and digest(p) in pinned[size]):
            raise ValueError(f"CUDA runtime file in CPU payload: {p}")
        if p.name.casefold() in {"cuda_fp16.h", "cuda_fp16.hpp"}:
            raise ValueError(f"Unexpected CUDA half-precision header in CPU payload: {p}")


def prepare(source, dest, wheel):
    for path in (source, dest, wheel):
        check_path(path)
    if dest.is_relative_to(source) or source.is_relative_to(dest):
        raise ValueError("Use a fresh, separate CPU stage")
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise ValueError("CPU stage must be new or empty")
    if wheel.name != WHEEL or digest(wheel) != WHEEL_SHA256:
        raise ValueError("Incorrect CPU wheel or SHA-256")
    runtime = source / "runtime"
    site = runtime / SITE
    if (not (runtime / "python314.dll").is_file() or not (runtime / "python.exe").is_file()
            or list(site.glob("torch-*.dist-info")) != [site / GPU_DIST]):
        raise ValueError("Expected a single torch 2.15.0+cu132 source runtime for Python 3.14")
    # Source-only scripts are excluded by fixed directory names, never by
    # following paths supplied in the source distribution's RECORD.
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".building-", dir=dest) as temp:
        output = Path(temp) / "runtime"
        output.mkdir()
        for p, _ in walk(runtime):
            rel = p.relative_to(runtime)
            if "__pycache__" in rel.parts or p.suffix.lower() in (".pyc", ".pyo"):
                continue
            if rel.is_relative_to(SITE):
                key = rel.relative_to(SITE)
                if key.parts[0] in TORCH | {GPU_DIST} or key.as_posix() in WRAPPERS:
                    continue
            target = output / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, target)
        with zipfile.ZipFile(wheel) as z:
            files = wheel_entries(z.read(RECORD))
            if set(files) != {m.filename for m in z.infolist() if not m.is_dir()}:
                raise ValueError("CPU wheel inventory differs from RECORD")
            for name in files:
                target = output / SITE / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(name) as src, target.open("xb") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
        verify_cpu_runtime(output)
        if (dest / "runtime").exists():
            raise FileExistsError("CPU stage destination changed during preparation")
        output.rename(dest / "runtime")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("source", "dest", "wheel"):
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    prepare(args.source, args.dest, args.wheel)
    print("CPU torch runtime prepared. Verify notices, other libraries and staged assets before release.")
