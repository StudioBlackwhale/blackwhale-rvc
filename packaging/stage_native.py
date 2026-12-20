"""Assemble or check the pinned Windows GPU files in an offline staging runtime."""
import argparse
import base64
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parent
ORT_FILES = {"onnxruntime.dll", "onnxruntime_pybind11_state.pyd", "onnxruntime_providers_shared.dll"}


def load_lock():
    lock = json.loads((ROOT / "native-components.json").read_text(encoding="utf-8"))
    pins = json.loads((ROOT / "runtime-pins.json").read_text(encoding="utf-8"))
    if (lock["version"] != 1 or lock["onnxruntime"] != pins["runtime"]["onnxruntime"]
            or set(lock["files"]) != ORT_FILES):
        raise ValueError("Update the native component lock for this ONNX Runtime version")
    return dict(lock, dpdfnet=pins["runtime"]["dpdfnet"])


def plain(path):
    path = path.absolute()
    for p in (path, *path.parents):
        try:
            info = p.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"Unexpected link or junction: {p}")
    if path.resolve() != path:
        raise ValueError(f"Unexpected path: {path}")
    return path


def require_hash(path, expected):
    with plain(path).open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError(f"Unexpected file content: {path}")


def check_tree(root, expected):
    if not plain(root).is_dir():
        raise ValueError(f"Missing vendor folder: {root}")
    found = set()
    for directory, subdirs, files in os.walk(root, onerror=raise_walk_error):
        for name in subdirs:
            plain(Path(directory) / name)
        for name in files:
            found.add((Path(directory) / name).relative_to(root).as_posix())
    if found != set(expected):
        raise ValueError(f"Vendor inventory differs: {sorted(found ^ set(expected))}")
    for name, digest in expected.items():
        require_hash(root / name, digest)


def raise_walk_error(error):
    raise error


def unpack(archive, output, expected):
    with ZipFile(archive) as src:
        if sorted(src.namelist()) != sorted(expected):
            raise ValueError("Unexpected, missing or repeated component in archive")
        for rel in expected:
            parts = rel.split("/")
            if (parts[0] not in ("amd", "intel") or any(s in ("", ".", "..") for s in parts)
                    or "\\" in rel or ":" in rel):
                raise ValueError(f"Invalid locked path: {rel}")
            dest = output / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            with src.open(rel) as inp, dest.open("xb") as out:
                shutil.copyfileobj(inp, out, 1024 * 1024)
            require_hash(dest, expected[rel])


def verify_ort(runtime, lock):
    """Verify the stock wheel, including its own shared provider library, without modifying it."""
    site = plain(runtime / "Lib/site-packages")
    capi = plain(site / "onnxruntime/capi")
    record = plain(site / f"onnxruntime-{lock['onnxruntime']}.dist-info/RECORD")
    binaries = {p.name for p in capi.iterdir() if p.suffix.lower() in {".dll", ".pyd"}}
    if binaries != set(lock["files"]):
        raise ValueError(f"Unexpected ONNX Runtime files: {sorted(binaries ^ set(lock['files']))}")

    expected = []
    for name, digest in lock["files"].items():
        path = capi / name
        require_hash(path, digest)
        encoded = base64.urlsafe_b64encode(bytes.fromhex(digest)).rstrip(b"=").decode("ascii")
        expected.append([f"onnxruntime/capi/{name}", "sha256=" + encoded, str(path.stat().st_size)])
    with record.open(encoding="utf-8", newline="") as stream:
        actual = [row for row in csv.reader(stream) if row and row[0].lower().endswith((".dll", ".pyd"))]
    if sorted(actual) != sorted(expected):
        raise ValueError("Incorrect or duplicate ONNX Runtime file ownership in RECORD")


def generated_files(runtime, lock, staging=None):
    """Plan removal of uv's build-host launchers and cache entries or check a finished runtime."""
    site = plain(runtime / "Lib/site-packages")
    moves = []
    for package, launcher in (("dpdfnet", "dpdfnet.exe"), ("onnxruntime", "onnxruntime_test.exe")):
        info = f"{package}-{lock[package]}.dist-info"
        record = plain(site / info / "RECORD")
        with record.open(encoding="utf-8", newline="") as src:
            rows = list(csv.reader(src))
        names = {f"bin/{launcher}", f"{info}/uv_cache.json"}
        generated = [row for row in rows if row and row[0] in names]
        for name in names:
            path = plain(site / name)
            claims = [row for row in generated if row[0] == name]
            if not claims and not path.exists():
                continue
            if staging is None:
                raise ValueError(f"Unexpected build-host file: {name}")
            data = path.read_bytes()
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")
            if claims != [[name, "sha256=" + digest, str(len(data))]]:
                raise ValueError(f"Invalid RECORD entry for {name}")
            moves.append((path, staging / f"{package}-{path.name}"))
        if generated:
            updated = staging / f"{package}-new"
            with updated.open("x", encoding="utf-8", newline="") as dst:
                csv.writer(dst, lineterminator="\n").writerows(row for row in rows if row not in generated)
            moves.extend([(record, staging / f"{package}-original"), (updated, record)])
    return moves


def verify(runtime, lock):
    verify_ort(runtime, lock)
    generated_files(runtime, lock)
    check_tree(runtime / "vendor-ep", lock["components"])


def prepare(runtime, archive, lock):
    """Add the two offline providers to an independent staging runtime."""
    runtime = plain(runtime)
    if runtime.name != "runtime" or runtime == Path(sys.prefix).resolve() or (
        runtime.parent / "rvc-build.json"
    ).exists():
        raise ValueError("Use an independent staging runtime")
    verify_ort(runtime, lock)
    vendors = plain(runtime / "vendor-ep")
    if vendors.exists():
        raise FileExistsError("Existing vendor files. Use verify or start with a fresh runtime")
    with tempfile.TemporaryDirectory(dir=runtime.parent, prefix="native-") as folder:
        staged = Path(folder) / "vendor-ep"
        unpack(archive, staged, lock["components"])
        moves = generated_files(runtime, lock, Path(folder))
        moves.append((staged, vendors))
        done = []
        try:
            for src, dst in moves:
                if dst.exists():
                    raise FileExistsError(dst)
                src.rename(dst)
                done.append((src, dst))
            verify(runtime, lock)
        except BaseException:
            for src, dst in reversed(done):
                dst.rename(src)
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    build = sub.add_parser("prepare")
    build.add_argument("--bundle", type=Path, required=True)
    for cmd in (build, sub.add_parser("verify")):
        cmd.add_argument("--runtime", type=Path, required=True)
    args = parser.parse_args()
    lock = load_lock()
    runtime = plain(args.runtime)
    if args.cmd == "prepare":
        prepare(runtime, args.bundle, lock)
    else:
        verify(runtime, lock)
    print(f"Verified ONNX Runtime {lock['onnxruntime']}, bridge and {len(lock['components'])} vendor files")


if __name__ == "__main__":
    main()
