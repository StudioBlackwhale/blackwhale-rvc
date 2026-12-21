"""Build immutable GitHub Release assets and a local Blackwhale downloader catalog.

This is an offline, producer-side tool. It never installs, signs, uploads, or
downloads anything. Inputs should be the final bytes users are meant to receive.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import unicodedata

MIB = 1 << 20
MAX_FILE_BYTES = 1 << 40
MAX_PARTS = 999  # Leave one GitHub Release attachment for the downloader EXE.
PACKAGE_ID = re.compile(r"[a-z0-9_-]{1,48}")
REPOSITORY = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9_.-]{1,100}")
TAG = re.compile(r"v?[0-9]+(?:\.[0-9]+){1,3}(?:-[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*)?")
DEVICE = re.compile(r"CON|PRN|AUX|NUL|(?:COM|LPT)[0-9¹²³]|CONIN\$|CONOUT\$|CLOCK\$", re.I)


def check_text(value, limit, label):
    if (not value or value.strip() != value or len(value.encode("utf-16-le")) > 2 * limit
            or any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in value)):
        raise ValueError(f"Invalid {label} (1–{limit} UTF-16 units)")
    return value


def check_name(name):
    """Only a single basename goes into the catalog; never an input directory."""
    check_text(name, 160, "filename")
    if (name.endswith(".") or ".bw-" in name.casefold() or any(c in name for c in '<>:"/\\|?*')
            or DEVICE.fullmatch(name.partition(".")[0].rstrip())):
        raise ValueError(f"Unsafe Windows filename: {name!r}")
    return unicodedata.normalize("NFC", name).casefold()


def source_file(value):
    path = Path(value)
    if PureWindowsPath(value).drive.startswith("\\") or value.endswith(("/", "\\")):
        raise ValueError("Only local, regular input files are supported")
    key = check_name(path.name)
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError(f"Expected a regular file: {path}")
    if not 0 < info.st_size <= MAX_FILE_BYTES:
        raise ValueError(f"File size must be greater than zero and at most 1 TiB: {path}")
    return key, path, info


def release_url(repo, tag):
    if (not REPOSITORY.fullmatch(repo) or ".." in repo or repo.endswith(".")
            or repo.lower().endswith(".git") or "--" in repo.partition("/")[0]):
        raise ValueError("Use --repo OWNER/REPO, without a URL or .git suffix")
    if len(tag) > 64 or not TAG.fullmatch(tag):
        raise ValueError("Use a fixed version tag such as v4.0.0 or v4.0.0-rc.1")
    return f"https://github.com/{repo}/releases/download/{tag}/"


def plan(args, part_size):
    groups = {}
    inputs = []
    used = set()
    parts = 0
    for arg in args.file:
        key, sep, value = arg.partition("=")
        if not PACKAGE_ID.fullmatch(key) or not sep or not value:
            raise ValueError("Use --file PACKAGE_ID=FILE with an ID matching [a-z0-9_-]{1,48}")
        name, path, info = source_file(value)
        if name in used:
            raise ValueError(f"Duplicate download filename: {path.name}")
        used.add(name)
        parts += (info.st_size + part_size - 1) // part_size
        if parts > MAX_PARTS:
            raise ValueError(f"More than {MAX_PARTS} assets; increase --part-mib or reduce the release")
        if key not in groups:
            if len(groups) >= 128:
                raise ValueError("Maximum 128 packages")
            title = "Blackwhale RVC 설치 파일" if key == "setup" else key
            groups[key] = dict(id=key, title=title, description=path.name if len(path.name) <= 55 else path.name[:54] + "…", files=[])
        inputs.append((groups[key], path, info))

    defined = set()
    for key, title, description in args.package:
        if key in defined or key not in groups:
            raise ValueError(f"Unknown or repeated --package ID: {key}")
        defined.add(key)
        groups[key]["title"] = check_text(title, 60, "package title")
        groups[key]["description"] = check_text(description, 140, "description")

    title = args.title if args.title is not None else f"Blackwhale RVC {args.tag}"
    catalog = dict(version=1, title=check_text(title, 60, "title"), packages=list(groups.values()))
    return catalog, inputs


def ensure_same_file(info, current, path):
    if (not os.path.samestat(info, current) or current.st_size != info.st_size
            or current.st_mtime_ns != info.st_mtime_ns):
        raise ValueError(f"Source changed during packaging: {path}")


def split_file(number, source, info, assets, url, part_size):
    """Bound memory usage independently of file or asset size."""
    parts = []
    whole = hashlib.sha256()
    with source.open("rb") as stream:
        ensure_same_file(info, os.fstat(stream.fileno()), source)
        for start in range(0, info.st_size, part_size):
            size = min(info.st_size - start, part_size)
            pending = assets / ".incomplete"
            digest = hashlib.sha256()
            with pending.open("xb") as output:
                remaining = size
                while remaining:
                    block = stream.read(min(remaining, MIB))
                    if not block:
                        raise ValueError(f"Unexpected end of file: {source}")
                    output.write(block)
                    whole.update(block)
                    digest.update(block)
                    remaining -= len(block)
            sha = digest.hexdigest()
            name = f"bw-{number:04d}-{len(parts) + 1:04d}-{sha}.part"
            target = assets / name
            if target.exists():
                raise FileExistsError(target)
            pending.rename(target)
            parts.append(dict(url=url + name, size=size, sha256=sha))
        ensure_same_file(info, os.fstat(stream.fileno()), source)
    return dict(path=source.name, size=info.st_size, sha256=whole.hexdigest(), parts=parts)


def build(args):
    if not 1 <= args.part_mib < 2048:
        raise ValueError("--part-mib must be between 1 and 2047 inclusive")
    part_size = args.part_mib * MIB
    url = release_url(args.repo, args.tag)
    catalog, inputs = plan(args, part_size)
    root = args.output
    root.mkdir(parents=True, exist_ok=False)
    assets = root / "assets"
    assets.mkdir()
    for number, (group, path, info) in enumerate(inputs, 1):
        group["files"].append(split_file(number, path, info, assets, url, part_size))
    for _, path, info in inputs:
        ensure_same_file(info, path.lstat(), path)
    # A complete catalog is the final step; ignore interrupted output directories.
    pending = root / "catalog.tmp"
    with pending.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(catalog, out, indent=2, ensure_ascii=False)
        out.write("\n")
    target = root / "catalog.json"
    if target.exists():
        raise FileExistsError(target)
    pending.rename(target)
    return target


def make_parser():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--repo", required=True, help="GitHub OWNER/REPO")
    parser.add_argument("--tag", required=True, help="fixed version tag, e.g. v4.0.0")
    parser.add_argument("--output", type=Path, required=True, help="a new directory for catalog.json and assets/")
    parser.add_argument("--title", help="downloader catalog title")
    parser.add_argument("--part-mib", type=int, default=1024, help="MiB per asset (default 1024, max 2047)")
    parser.add_argument("--file", action="append", required=True, metavar="ID=PATH",
                        help="repeat for each required file, using IDs to label groups")
    parser.add_argument("--package", action="append", nargs=3, default=[], metavar=("ID", "TITLE", "DESCRIPTION"),
                        help="override the title and description for a package ID")
    return parser


if __name__ == "__main__":
    parser = make_parser()
    try:
        print(build(parser.parse_args()))
    except (OSError, ValueError) as error:
        parser.error(str(error))
