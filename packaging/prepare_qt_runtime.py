"""Prepare a Qt Widgets runtime from the locked Windows PySide6 Essentials wheel.

Run before packaging, never at application startup. Use a fresh, idle runtime
and an unused, same-volume backup folder outside the payload. No changes are
made without --apply. Kept wheel files stay byte-identical (except RECORD).
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import sys

VERSION = '6.12.1'
MODULES = ('Core', 'Gui', 'Network', 'Widgets', 'Svg', 'OpenGL', 'Test')
PLUGINS = (
    'generic/qtuiotouchplugin', 'iconengines/qsvgicon',
    'imageformats/qgif', 'imageformats/qicns', 'imageformats/qico', 'imageformats/qjpeg',
    'imageformats/qsvg', 'imageformats/qtga', 'imageformats/qtiff',
    'imageformats/qwbmp', 'imageformats/qwebp', 'networkinformation/qnetworklistmanager',
    'platforms/qdirect2d', 'platforms/qminimal', 'platforms/qoffscreen', 'platforms/qwindows',
    'styles/qmodernwindowsstyle', 'tls/qcertonlybackend', 'tls/qopensslbackend',
    'tls/qschannelbackend',
)
KEPT = {
    '__init__.py', '__feature__.pyi', '_config.py', '_git_pyside_version.py', 'py.typed',
    'pyside6.abi3.dll', 'resources/icudtl.dat', 'opengl32sw.dll',
    'support/__init__.py', 'support/auto_property_helper.py', 'support/deprecated.py',
    'msvcp140.dll', 'msvcp140_1.dll', 'msvcp140_2.dll', 'vcruntime140.dll', 'vcruntime140_1.dll',
    *(f'Qt6{name}.dll' for name in MODULES),
    *(f'Qt{name}.{suffix}' for name in MODULES for suffix in ('pyd', 'pyi')),
    *(f'plugins/{name}.dll' for name in PLUGINS),
}
DIST = f'pyside6_essentials-{VERSION}.dist-info'
RECORD = DIST + '/RECORD'
BASES = ('PySide6', DIST)
ENTRY = DIST + '/entry_points.txt'


def safe_type(path: Path, directory: bool) -> None:
    info = path.lstat()
    if (getattr(info, 'st_file_attributes', 0) & 0x400 or
            not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode)):
        raise ValueError(f'Expected a regular local file or directory: {path}')


def checked_dir(path: Path) -> Path:
    if not path.is_absolute() or '..' in path.parts or path.drive.startswith('\\\\'):
        raise ValueError(f'Expected an absolute local path: {path}')
    for part in (*reversed(path.parents), path):
        safe_type(part, True)
    if path.resolve(strict=True) != path:
        raise ValueError(f'Unexpected alias: {path}')
    return path


def retained(name: str) -> bool:
    if name.startswith(DIST + '/'):
        return name != ENTRY
    if name.startswith('PySide6/'):
        rel = name[len('PySide6/'):]
        return rel in KEPT or (rel.startswith('translations/qtbase_') and rel.endswith('.qm'))
    return False


def scan(site: Path):
    # Only these package-owned directories and pyside6-*.exe launchers can change.
    # No locations are taken from RECORD until they match on-disk names exactly.
    current = {}
    for base in BASES:
        location = checked_dir(site / base)
        for parent, dirs, files in os.walk(location, onerror=_raise):
            for d in dirs:
                safe_type(Path(parent) / d, True)
            for name in files:
                path = Path(parent) / name
                safe_type(path, False)
                if name.endswith('.pyc') and path.parent.name == '__pycache__':
                    continue
                current[path.relative_to(site).as_posix()] = path
    bin_dir = site / 'bin'
    if os.path.lexists(bin_dir):
        checked_dir(bin_dir)
        for path in bin_dir.glob('pyside6-*.exe'):
            safe_type(path, False)
            current[path.relative_to(site).as_posix()] = path
    return current


def _raise(exc):
    raise exc


def inspect(site: Path):
    files = scan(site)
    with (site / RECORD).open(encoding='utf-8', newline='') as stream:
        rows = list(csv.reader(stream))
    owned = {}
    absent_launchers = []
    for row in rows:
        if len(row) != 3 or row[0] in owned:
            raise ValueError(f'Invalid or duplicate {RECORD} row: {row}')
        name, digest, size = row
        owned[name] = row
        if name == RECORD:
            continue
        if name not in files:
            # Some staging tools already omit console launchers.
            parts = PurePosixPath(name).parts
            if (len(parts) == 2 and parts[0] == 'bin' and name.startswith('bin/pyside6-')
                    and name.endswith('.exe') and '\\' not in name):
                absent_launchers.append(name)
                continue
            raise ValueError(f'Missing file in pinned Qt runtime: {name}')
        if digest.startswith('sha256='):
            with files[name].open('rb') as stream:
                sig = hashlib.file_digest(stream, 'sha256').digest()
            actual = 'sha256=' + base64.urlsafe_b64encode(sig).decode().rstrip('=')
            if digest != actual or size != str(files[name].stat().st_size):
                raise ValueError(f'Pinned Qt file changed: {name}')
        elif name not in (DIST + '/INSTALLER', DIST + '/REQUESTED'):
            raise ValueError(f'Missing SHA-256 for {name}')
    extra = sorted(set(files) - set(owned))
    if extra:
        raise ValueError(f'Untracked Qt file or incompatible wheel in stage: {extra[:3]}')
    required = {f'PySide6/{name}' for name in KEPT} | {DIST + '/METADATA', RECORD}
    if required - set(owned):
        raise ValueError(f'Pinned Qt runtime incomplete: {sorted(required - set(owned))}')
    remove = sorted(name for name in owned if not retained(name))
    # Refuse other variants or partially stripped input. Listing a package name is
    # insufficient to authorize removal of arbitrary files in a damaged RECORD.
    if remove and not {'PySide6/Qt6Lottie.dll', 'PySide6/Qt6QuickTimeline.dll',
                       'PySide6/designer.exe', ENTRY}.issubset(remove):
        raise ValueError('Expected the complete pinned wheel or the prepared runtime')
    return files, [row for row in rows if retained(row[0])], remove, absent_launchers


def apply(site: Path, backup: Path, files, kept) -> None:
    checked_dir(backup.parent)
    runtime = site.parents[1]
    if (not backup.is_absolute() or '..' in backup.parts or backup.drive != site.drive or
            backup.resolve().is_relative_to(runtime) or os.path.lexists(backup)):
        raise ValueError('Backup must be a fresh folder on this volume outside runtime')
    backup.mkdir()
    store = backup / 'original'
    ready = backup / 'prepared'
    store.mkdir()
    for key, _, _ in kept:
        target = ready / key
        target.parent.mkdir(parents=True, exist_ok=True)
        if key != RECORD:
            shutil.copy2(files[key], target)
    with (ready / RECORD).open('x', encoding='utf-8', newline='') as stream:
        csv.writer(stream, lineterminator='\n').writerows(kept)
    if inspect(ready)[2]:
        raise ValueError('Prepared Qt payload is not clean')
    moved = []
    def move(start, end):
        end.parent.mkdir(parents=True, exist_ok=True)
        if os.path.lexists(end):
            raise FileExistsError(end)
        start.rename(end)
        moved.append((start, end))
    try:
        for name in (*BASES, *(key for key in files if key.startswith('bin/'))):
            move(site / name, store / name)
        for name in BASES:
            move(ready / name, site / name)
        if inspect(site)[2]:
            raise ValueError('Qt runtime still contains unselected files')
    except BaseException:
        for start, end in reversed(moved):
            end.rename(start)
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true')
    mode.add_argument('--check', action='store_true')
    parser.add_argument('--backup', type=Path)
    args = parser.parse_args(argv)
    if args.apply != bool(args.backup):
        parser.error('--apply and --backup must be used together')
    runtime = checked_dir(args.runtime)
    safe_type(runtime / 'python314.dll', False)
    site = checked_dir(runtime / 'Lib/site-packages')
    safe_type(checked_dir(site / 'shiboken6') / 'Shiboken.pyd', False)
    safe_type(checked_dir(site / f'shiboken6-{VERSION}.dist-info') / 'METADATA', False)
    files, kept, remove, missing = inspect(site)
    before = sum(f.stat().st_size for f in files.values())
    status = 'ready' if not remove else 'requires-preparation'
    if remove and args.apply:
        apply(site, args.backup, files, kept)
        status = 'prepared'
    print(json.dumps(dict(status=status, version=VERSION, retained_files=len(kept),
        removed_entries=len(remove), already_absent=len(missing),
        original_bytes=before, current_bytes=sum(p.stat().st_size for p in scan(site).values()))))
    return 1 if args.check and remove else 0


if __name__ == '__main__':
    sys.exit(main())
