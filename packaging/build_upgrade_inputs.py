"""Build trusted inputs for the legacy -> 4.0 Inno upgrade."""
import argparse
import hashlib
import json
from pathlib import Path, PureWindowsPath
import re
import stat


BASELINE_SHA256 = "5ae194ecf9379f347ff545b03376b22c0a6a26cb5a19277abd8e3fcb92e5b5cd"
LEGACY_SHA256 = "0dcc3890763182026d21421d2852c0459bbba98b5afe74f532673848034c9db0"
RUNTIME = (
    "python.exe", "python314.dll", "python314.zip", "vcruntime140.dll", "vcruntime140_1.dll",
    "_hashlib.pyd", "libcrypto-3.dll", "_queue.pyd", "_ctypes.pyd", "libffi-8.dll", "_bz2.pyd", "_lzma.pyd", "_zstd.pyd",
)
SCRIPTS = ("upgrade_migration.py", "verify_installed.py", "legacy-releases.json")


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _require_plain(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError(f"Expected a regular file: {path}")


def _check_runtime(stage, data):
    rows = json.loads(data.decode("utf-8-sig"))
    lookup = {}
    for row in rows:
        key = row["path"].replace("\\", "/").lower()
        if (PureWindowsPath(key).anchor or ":" in key or "\x00" in key
                or any(part in ("", ".", "..") or part.endswith((" ", ".")) for part in key.split("/"))
                or key in lookup or not re.fullmatch("[0-9a-fA-F]{64}", row["sha256"])
                or type(row["size"]) is not int or row["size"] < 0):
            raise ValueError(f"Bad manifest row: {key}")
        if key.startswith("runtime-dml/") or key.startswith("runtime/python39."):
            raise ValueError("Only unified 4.0 payloads can use this upgrade")
        lookup[key] = row
    if not {".env", "blackwhalervc.exe"}.issubset(lookup):
        raise ValueError("Missing client or environment")
    for name in RUNTIME:
        row = lookup.get("runtime/" + name)
        source = stage / "runtime" / name
        _require_plain(source)
        if (source.resolve() != source or row is None or source.stat().st_size != row["size"]
                or _digest(source) != row["sha256"].lower()):
            raise ValueError(f"Runtime file differs from staged manifest: {source}")


def build(stage, previous, current, output):
    """Return the number of private temporary files to extract before migration."""
    stage = stage.resolve(strict=True)
    scripts = Path(__file__).resolve().parent
    output = output.resolve()
    if output.is_relative_to(stage) or output.is_relative_to(scripts):
        raise ValueError("Choose a fresh, independent build directory")
    for path in (previous, current):
        _require_plain(path)
    old = previous.read_bytes()
    if hashlib.sha256(old).hexdigest() != BASELINE_SHA256:
        raise ValueError("Unrecognized 3.1.3 payload manifest")
    candidate = current.read_bytes()
    _check_runtime(stage, candidate)
    artifacts = {
        "previous.json": old,
        "current.json": candidate,
        # Do not use the app's ._pth file. No site, .pth files or user packages.
        "python314._pth": b"python314.zip\r\n.\r\n",
    }
    for name in SCRIPTS:
        path = scripts / name
        _require_plain(path)
        data = path.read_bytes()
        if name == 'legacy-releases.json':
            data = data.replace(b'\r\n', b'\n')
            if hashlib.sha256(data).hexdigest() != LEGACY_SHA256:
                raise ValueError('Unrecognized legacy release catalog')
        artifacts[name] = data
    output.mkdir(parents=True, exist_ok=False)
    for name, data in artifacts.items():
        (output / name).write_bytes(data)

    # Use the original runtime source paths to let Inno share compressed file data.
    # Include only fixed local filenames. Never turn a manifest row into Inno code.
    inputs = [r"{#Payload}\runtime" + "\\" + name for name in RUNTIME]
    inputs.extend(r"{#UpgradeInputs}" + "\\" + name for name in artifacts)
    lines = [f"#define BWUpgradeFileCount {len(inputs)}"]
    for source in inputs:
        lines.append(f'Source: "{source}"; DestDir: "{{tmp}}\\bw-migration"; Flags: dontcopy noencryption')
    (output / "files.iss").write_text("\n".join(lines) + "\n", encoding="ascii")
    return len(inputs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path)
    parser.add_argument("previous", type=Path)
    parser.add_argument("current", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print("Embedded migration files:", build(args.stage, args.previous, args.current, args.output))


if __name__ == "__main__":
    main()
