"""Remove pinned setuptools fallbacks from an offline 4.0 staging copy.

Run with an external Python. Each pinned RECORD authenticates the list of files
this tool may change. Changing a wheel requires reviewing its new RECORD and
rechecking setuptools imports. Never install over a running application.
"""
import argparse
import base64
import csv
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import NamedTuple

INFO = 'setuptools-80.10.2.dist-info'
RECORD = INFO + '/RECORD'
VENDOR = 'setuptools/_vendor/'
FOLDERS = ('packaging', 'packaging-26.0.dist-info', 'platformdirs', 'platformdirs-4.4.0.dist-info')
LICENSES = INFO + '/licenses/_vendor/'
ORIGINAL = 'd984a1b86350cdd490649392a383082371f551378ef8e40949deef54342d2b3e'
UNIFIED = '90ce5c267dd9befa0011fb06572a2cf58be2b1d74529a908b0b06bd0e1aafd3d'
COMMON = {
    'packaging-26.4.dist-info/RECORD': 'f126cfa5a988ba4ff9640e4bf3fd39c0f42fc05a83924b1cbd8e0e81fc2b0a55',
    'platformdirs-4.15.1.dist-info/RECORD': 'afcb1769926a4ed2fe5ae47613fb23491947bbbbf50533c55ab0395bdacba860',
}


class Group(NamedTuple):
    original: str
    unified: str
    common: dict[str, str]
    folders: tuple[str, ...]
    licenses: str


def group_for(speech):
    if not speech:
        return Group(ORIGINAL, UNIFIED, COMMON, FOLDERS, LICENSES)
    # The optional step starts after the common packaging/platformdirs step.
    # A core-only runtime may need setuptools' built-in copies.
    return Group(
        UNIFIED, 'fbff3ffa3209559d4529363e6c825da30cdbae426cc26df9a79ec3f1e5426393',
        {**COMMON,
         'importlib_metadata-10.2.0.dist-info/RECORD': '466b7c8b9bed1210dd8dcd03267c8470fbd3061fbb07f165db5fd10a6103521f',
         'zipp-4.1.2.dist-info/RECORD': '28dfd909b4c2387a1c78b1de1dff6d1342ab38d51d34e8e388e19c75601d161c',
         'lazy_importer-0.1.0.dist-info/RECORD': 'e9581176b732218ee6528c31bf8bd0fe21632ae81c6d337861616fbbca9583fd'},
        ('importlib_metadata', 'importlib_metadata-8.7.1.dist-info', 'zipp', 'zipp-3.23.0.dist-info'),
        INFO + '/licenses/_speech_vendor/',
    )


def plain(path):
    if path.resolve() != path or path.is_symlink() or (path.exists() and getattr(path.lstat(), 'st_file_attributes', 0) & 0x400):
        raise ValueError(f'Redirected path: {path}')
    return path


def rows(record, pin):
    # Validate the entire list before following any file name in it.
    if hashlib.sha256(record).hexdigest() != pin:
        raise ValueError('Unrecognized RECORD. Review the wheel versions before rebuilding.')
    for line in record.splitlines(keepends=True):
        name, digest, size = next(csv.reader([line.decode('utf-8')]))
        yield name, digest, size, line


def verify_file(path, digest, size):
    data = plain(path).read_bytes()
    value = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip('=')
    if digest != 'sha256=' + value or int(size) != len(data):
        raise ValueError(f'Changed file: {path}')
    return data


def check(site, unified, group):
    for filename, pin in {**group.common, RECORD: group.unified if unified else group.original}.items():
        for name, digest, size, _ in rows(plain(site / filename).read_bytes(), pin):
            if name != filename:
                verify_file(site / name, digest, size)
    if group.original == UNIFIED and any(os.path.lexists(site / VENDOR / key) for key in FOLDERS):
        raise ValueError('The common vendoring step is incomplete')
    if unified and any(os.path.lexists(site / VENDOR / key) for key in group.folders):
        raise ValueError('A vendored package or metadata is still present')
    if not unified and os.path.lexists(site / group.licenses):
        raise ValueError('License destination already exists')


def plan(source, group):
    original = plain(source / RECORD).read_bytes()
    keep, notices, old, new = [], [], {}, {}
    for name, digest, size, line in rows(original, group.original):
        if not name.startswith(tuple(VENDOR + key + '/' for key in group.folders)):
            keep.append(line)
            continue
        old[name] = verify_file(source / name, digest, size)
        if '.dist-info/licenses/' in name:
            package = name.split('/')[2].split('-')[0]
            dest = group.licenses + package + '/' + Path(name).name
            new[dest] = old[name]
            notices.append(line.replace(name.encode(), dest.encode(), 1))
    updated = b''.join(keep + notices)
    if hashlib.sha256(updated).hexdigest() != group.unified:
        raise ValueError('Unexpected license or RECORD layout')
    return {**old, RECORD: original}, {**new, RECORD: updated}


def inventory(site, expected, group):
    # A stale or foreign file in one of these trees must never be deleted.
    roots = [site / VENDOR / key for key in group.folders] + [site / group.licenses]
    for folder in roots:
        if os.path.lexists(folder):
            if not plain(folder).is_dir():
                raise ValueError(f'Unexpected file: {folder}')
            for path in folder.rglob('*'):
                if not plain(path).is_dir() and path.relative_to(site).as_posix() not in expected:
                    raise ValueError(f'Unknown file: {path}')
    for name, data in expected.items():
        path = plain(site / name)
        if path.exists() and path.read_bytes() != data:
            raise ValueError(f'Conflict: {path}')


def publish(path, data, *, replace=False):
    plain(path).parent.mkdir(parents=True, exist_ok=True)
    if not replace and path.exists():
        if path.read_bytes() != data:
            raise ValueError(f'Conflict: {path}')
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        part = Path(temp.name)
        temp.write(data)
        temp.flush()
        os.fsync(temp.fileno())
    try:
        if replace:
            os.replace(part, path)
        else:
            os.link(part, path)
    finally:
        part.unlink(missing_ok=True)


def switch(site, remove, install, group):
    current = plain(site / RECORD).read_bytes()
    if current not in (remove[RECORD], install[RECORD]):
        raise ValueError('Conflicting RECORD')
    inventory(site, {**remove, **install, RECORD: current}, group)
    for name, data in install.items():
        if name != RECORD:
            publish(site / name, data)
    folders = set()
    for name, data in remove.items():
        if name == RECORD:
            continue
        path = plain(site / name)
        if path.exists():
            if path.read_bytes() != data:
                raise ValueError(f'Conflict: {path}')
            path.unlink()
        for parent in path.parents:
            if parent in (site / VENDOR, site / INFO / 'licenses'):
                break
            folders.add(parent)
    for folder in sorted(folders, key=lambda f: len(f.parts), reverse=True):
        if plain(folder).exists():
            folder.rmdir()
    if (site / RECORD).read_bytes() != current:
        raise ValueError('Concurrent RECORD change')
    publish(site / RECORD, install[RECORD], replace=True)


def run(action, stage, backup=None, *, speech=False):
    group = group_for(speech)
    stage = plain(Path(stage).absolute())
    site = plain(stage / 'runtime/Lib/site-packages')
    if (not site.is_dir() or Path(sys.executable).resolve().is_relative_to(stage / 'runtime')
            or any(os.path.lexists(stage / marker) for marker in
                   ('rvc-build.json', 'Uninstall.exe', 'unins000.exe'))):
        raise ValueError('Use an offline staging copy and an external interpreter')
    if action == 'verify':
        check(site, True, group)
        return {'verified': True}
    if action not in ('plan', 'apply', 'restore'):
        raise ValueError('Unknown action')
    if action != 'plan':
        if not backup:
            raise ValueError('An external backup directory is required')
        backup = plain(Path(backup).absolute())
        if backup.is_relative_to(stage) or stage.is_relative_to(backup):
            raise ValueError('Keep backup and stage separate')
    if action == 'restore':
        if plain(backup / 'stage.txt').read_text(encoding='utf-8') != str(stage):
            raise ValueError('Backup belongs to another stage')
        old, new = plan(backup, group)
        switch(site, new, old, group)
        check(site, False, group)
        return {'restored': True}
    check(site, False, group)
    old, new = plan(site, group)
    inventory(site, old, group)
    if action == 'apply':
        backup.mkdir(parents=True, exist_ok=False)
        for name, data in old.items():
            publish(backup / name, data)
        if plan(backup, group) != (old, new):
            raise ValueError('Incomplete backup')
        publish(backup / 'stage.txt', str(stage).encode('utf-8'))
        try:
            switch(site, old, new, group)
            check(site, True, group)
        except BaseException:
            switch(site, new, old, group)
            raise
    return {'action': action, 'removed': len(old) - 1, 'preserved_licenses': len(new) - 1,
            'bytes_saved': sum(map(len, old.values())) - sum(map(len, new.values()))}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['plan', 'apply', 'verify', 'restore'])
    parser.add_argument('stage', type=Path)
    parser.add_argument('--backup', type=Path)
    parser.add_argument('--speech', action='store_true',
                        help='Second step for the pinned Chatterbox runtime. Use a separate backup.')
    args = parser.parse_args()
    print(json.dumps(run(args.action, args.stage, args.backup, speech=args.speech)))
