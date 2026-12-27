"""Pair the automatic installer with its exact source attachments. Does not upload."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import zipfile
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from check_portaudio import GPL_ASIO, GPL_NOTICE, GPL_NOTICE_SHA256, check_audio
from verify_source_archive import CODE, SOURCE, inspect as verify_application, safe

APP = "Blackwhale-RVC-4.0-App-sources.zip"
INDEX = "Blackwhale-RVC-4.0-SHA256SUMS.txt"
NAMES = {APP} | {f"Blackwhale-RVC-4.0-{label}-sources.zip"
                 for label in ("FAISS", "FFmpeg", "Qt", "SoundFile", "Audio")}
RELEASE_SCRIPTS = ("check_portaudio.py", "source_delivery.py", "verify_source_archive.py",
                   "compile_installer.ps1", "build_launcher.ps1", "build_setup_wizard.ps1",
                   "build_uninstall_wizard.ps1", "installer.iss", "Launcher.cs", "LauncherText.cs",
                   "CompatibilityLauncher.cs", "launcher.manifest", "SetupWizard.cs", "SetupAdmin.cs",
                   "UninstallWizard.cs", "OnlineSetup.cs", "online/Catalog.cs", "online/Runner.cs",
                   "online/Storage.cs", "online/WebTransfer.cs", "online/OnlineBuild.ps1",
                   "online/pack_release.py", "build_upgrade_inputs.py", "upgrade_migration.py",
                   "legacy-releases.json", "verify_installed.py", "payload_manifest.py",
                   "online/automatic/join_setup.py", "online/automatic/build_auto_setup.ps1",
                   "online/automatic/ReadFacts.cs", "online/automatic/SetupDisplay.cs",
                   "online/automatic/verify_auto_setup.py", "verify_updated_release.ps1", "release_evidence.ps1")
AUDIO = "Blackwhale-RVC-4.0-Audio-sources.zip"
PORTAUDIO_INDEX = "portaudio/SHA256SUMS.txt"
PORTAUDIO_SHA256 = "26173ca6edc80b1ce1e17d2d54fcfed62d0f9152129b9171d42938d09efabf77"


def check_portaudio_sources(archive):
    """Tie the GPLv3 DLL to its reviewed subset of the shared Audio archive."""
    with zipfile.ZipFile(archive) as z:
        names = [item.filename for item in z.infolist() if not item.is_dir()
                 and item.filename.replace("\\", "/").casefold().startswith("portaudio/")]
        if PORTAUDIO_INDEX not in names or len(names) != len({n.casefold() for n in names}):
            raise ValueError("Missing or duplicate PortAudio source entry")
        index = z.read(PORTAUDIO_INDEX)
        if hashlib.sha256(index).hexdigest() != PORTAUDIO_SHA256:
            raise ValueError("Wrong PortAudio source index")
        expected = {}
        for line in index.decode("utf-8").splitlines():
            value, name = line.split("  ", 1)
            if not safe(name).startswith("portaudio/") or name in expected or name == PORTAUDIO_INDEX:
                raise ValueError(f"Invalid PortAudio source name: {name}")
            expected[name] = value
        if not expected or set(names) != set(expected) | {PORTAUDIO_INDEX}:
            raise ValueError("Incomplete or unexpected PortAudio sources")
        for name, value in expected.items():
            if stat.S_ISLNK(z.getinfo(name).external_attr >> 16):
                raise ValueError(f"Unexpected PortAudio symlink: {name}")
            with z.open(name) as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != value:
                    raise ValueError(f"Wrong PortAudio source file: {name}")


def regular(file):
    info = file.lstat()
    if (not stat.S_ISREG(info.st_mode) or file.resolve() != file.absolute()
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError(f"Expected an ordinary file: {file}")
    return file


def digest(file):
    with regular(file).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_sources(folder, *, stage=None, source=None, manifests=(), asio_confirmed=False):
    folder = Path(folder).absolute()
    if not folder.is_dir() or folder.resolve() != folder:
        raise ValueError("Missing source release directory")
    lines = regular(folder / INDEX).read_text("utf8").splitlines()
    sums = {}
    for line in lines:
        value, name = line.split("  ", 1)
        if name not in NAMES or name in sums:
            raise ValueError(f"Unexpected or duplicate source name: {name}")
        sums[name] = value
    if set(sums) != NAMES:
        raise ValueError("Incomplete source kit: " + str(sorted(NAMES - sums.keys())))
    for name, expected in sums.items():
        if digest(folder / name) != expected:
            raise ValueError(f"Wrong source archive: {name}")
        with zipfile.ZipFile(folder / name) as z:
            if not z.namelist() or z.testzip() is not None:
                raise ValueError(f"Damaged source archive: {name}")
    report = verify_application(folder / APP, stage=stage, source=source)
    if manifests:
        build = HERE.parent / "build_package.ps1"
        if digest(build) != report["files"].get(build.name):
            raise ValueError("Release file selection does not match the source archive")
        for name in RELEASE_SCRIPTS:
            if digest(HERE / name) != report["files"].get("packaging/" + name):
                raise ValueError(f"Release script missing or out of date: {name}")
    # A source-only check uses the GPL notice as its build marker. When signing,
    # the actual DLLs in both manifests determine which sources must be present.
    needs_portaudio = not manifests and GPL_NOTICE in report["files"]
    for path in manifests:
        files = json.loads(regular(Path(path)).read_bytes())
        by_path = {row["path"].replace("\\", "/"): row["sha256"].lower() for row in files}
        if len(files) != len(by_path):
            raise ValueError("Duplicate installer file")
        audio = check_audio(by_path, asio_confirmed=asio_confirmed)
        needs_portaudio |= audio == GPL_ASIO
        installed = set(report["stage"])
        for key in by_path:
            normalized = key.casefold()
            if normalized.startswith(SOURCE) and normalized.endswith(CODE) and key not in installed:
                raise ValueError(f"Code outside the release source inventory: {key}")
        for key in installed:
            if by_path.get(key) != report["files"][key]:
                raise ValueError(f"App sources do not match installation content: {key}")
    if needs_portaudio:
        if report["files"].get(GPL_NOTICE) != GPL_NOTICE_SHA256:
            raise ValueError("Missing or changed PortAudio notice in application sources")
        check_portaudio_sources(folder / AUDIO)
    return sums


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    choice = p.add_mutually_exclusive_group()
    choice.add_argument("--source", type=Path)
    choice.add_argument("--stage", type=Path)
    p.add_argument("--manifest", action="append", type=Path, default=[])
    p.add_argument("--asio-confirmed", action="store_true")
    args = p.parse_args()
    sums = check_sources(args.folder, stage=args.stage, source=args.source, manifests=args.manifest, asio_confirmed=args.asio_confirmed)
    print("Verified corresponding source attachments:", len(sums))


if __name__ == "__main__":
    main()
