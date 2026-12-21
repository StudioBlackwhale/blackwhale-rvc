"""Normalize VC14 runtime binaries on an idle, private Windows x64 build stage.

Python 3.11+ standard library. Build step only. Retrieve an authorized copy
of the listed Visual Studio Redist files to reproduce this layout. All
locations in the file map are relative to runtime, never taken from RECORD.
"""
import argparse
import base64
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys

HERE = Path(__file__).resolve().parent
EXPECTED = HERE / 'msvc-runtime.json'
SP = 'Lib/site-packages/'
VC_FILE = re.compile(r'(?i)^(?:msvcp\d|vcruntime\d|concrt\d|vcomp\d|vcamp\d|vccorlib\d|mfc14|msvcr14|ucrtbase|api-ms-win-crt-).*\.dll$')


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def checked(path, directory=False):
    if not path.is_absolute() or path.drive.startswith('\\\\') or '..' in path.parts:
        raise ValueError(f'Local absolute path required: {path}')
    for item in (*reversed(path.parents), path):
        info = item.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 1024:
            raise ValueError(f'Link or reparse point: {item}')
    if path.resolve(strict=True) != path or not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode):
        raise ValueError(f'Unexpected path type: {path}')
    return path


def join(root, key):
    if '\\' in key or ':' in key or set(key.split('/')) & {'', '.', '..'}:
        raise ValueError(f'Invalid map key {key}')
    p = root / key
    if not p.is_relative_to(root):
        raise ValueError(key)
    return p


def fingerprint(hexhash):
    return 'sha256=' + base64.urlsafe_b64encode(bytes.fromhex(hexhash)).decode().rstrip('=')


def fail(error):
    raise error


def plan(runtime, redist, spec):
    checked(runtime, True)
    checked(runtime / 'python314.dll')
    originals = spec['redist']
    wanted = spec['paths']
    actual = set()
    for root, dirs, files in os.walk(runtime, onerror=fail):
        for d in dirs:
            item = Path(root) / d
            if getattr(item.lstat(), 'st_file_attributes', 0) & 1024 or item.is_symlink():
                raise ValueError(f'Redirected directory: {item}')
        for name in files:
            if VC_FILE.fullmatch(name):
                actual.add((Path(root) / name).relative_to(runtime).as_posix())
    extra = actual - set(wanted)
    if extra:
        raise ValueError(f'Unexpected VC components: {sorted(extra)}')
    sources = {}
    if redist is not None:
        checked(redist, True)
        if redist.is_relative_to(runtime) or runtime.is_relative_to(redist):
            raise ValueError('Use a separate Redist input directory')
        for name, info in originals.items():
            src = checked(join(redist, info['source']))
            if src.name.lower() != name or digest(src) != info['sha256']:
                raise ValueError(f'Wrong Redist source: {src}')
            sources[name] = src
    changes = {}
    records = {}
    for key, row in wanted.items():
        if not VC_FILE.fullmatch(Path(key).name):
            raise ValueError(f'Unexpected map entry {key}')
        path = join(runtime, key)
        target = originals[row['name']]
        if key in actual:
            old = digest(checked(path))
            if old != target['sha256'] and old != row['before']:
                raise ValueError(f'Unrecognized runtime input: {key}')
        else:
            if row['before'] is not None:
                raise ValueError(f'Incomplete runtime: {key}')
            old = None
        if old != target['sha256']:
            changes[key] = (old, sources.get(row['name']), target['sha256'])
        if row['dist']:
            if not key.startswith(SP) or not row['dist'].endswith('.dist-info'):
                raise ValueError(key)
            rec = SP + row['dist'] + '/RECORD'
            records.setdefault(rec, {})[key[len(SP):]] = (old, path.stat().st_size, target)
    for rec, mapped in records.items():
        record = checked(join(runtime, rec))
        with record.open(encoding='utf-8', newline='') as stream:
            rows = list(csv.reader(stream))
        remaining = set(mapped)
        update = False
        for entry in rows:
            if len(entry) != 3:
                raise ValueError(f'Invalid RECORD entry in {rec}')
            name = entry[0]
            if name not in mapped:
                continue
            old, n, target = mapped[name]
            if name not in remaining or entry[1:] != [fingerprint(old), str(n)]:
                raise ValueError(f'RECORD does not match runtime: {name}')
            remaining.remove(name)
            if target['sha256'] != old:
                entry[1:] = [fingerprint(target['sha256']), str(target['size'])]
                update = True
        if remaining:
            raise ValueError(f'Missing RECORD rows: {sorted(remaining)}')
        if update:
            dst = io.StringIO(newline='')
            csv.writer(dst, lineterminator='\n').writerows(rows)
            b = dst.getvalue().encode('utf-8')
            changes[rec] = (digest(record), b, hashlib.sha256(b).hexdigest())
    return changes


def install(runtime, redist, backup, changes, spec):
    if sys.executable and Path(sys.executable).resolve().is_relative_to(runtime):
        raise ValueError('Use an independent interpreter')
    if (backup.drive != runtime.drive or backup.resolve().is_relative_to(runtime.parent)
            or backup.resolve().is_relative_to(redist) or os.path.lexists(backup)):
        raise ValueError('New, same-volume backup outside the stage and Redist is required')
    checked(backup.parent, True)
    backup.mkdir()
    pending, original = backup / 'incoming', backup / 'original'
    previous_links = {}
    for key, (old, source, target) in changes.items():
        ready = join(pending, key)
        ready.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(source, bytes):
            with ready.open('xb') as f:
                f.write(source)
        else:
            original_file = join(runtime, key)
            inode = original_file.stat().st_ino if old else None
            if inode and (inode, target) in previous_links:
                os.link(previous_links[inode, target], ready)
            else:
                shutil.copyfile(source, ready)
                if inode:
                    previous_links[inode, target] = ready
        if digest(ready) != target:
            raise ValueError(f'Input changed while staging: {key}')
    details = {k: {'before': v[0], 'after': v[2]} for k, v in changes.items()}
    (backup / 'receipt.json').write_text(json.dumps(details, indent=2) + '\n', encoding='utf-8')
    moved = []

    def move(src, dst):
        checked(src)
        dst.parent.mkdir(parents=True, exist_ok=True)
        checked(dst.parent, True)
        if os.path.lexists(dst):
            raise FileExistsError(dst)
        src.rename(dst)
        moved.append((src, dst))

    try:
        for key, (old, source, target) in changes.items():
            path = join(runtime, key)
            if old is not None:
                if digest(checked(path)) != old:
                    raise ValueError(f'Concurrent change at {key}')
                move(path, join(original, key))
            move(join(pending, key), path)
        if plan(runtime, None, spec):
            raise ValueError('VC conversion incomplete')
    except BaseException:
        for src, dst in reversed(moved):
            if os.path.lexists(src):
                raise FileExistsError(src)
            dst.rename(src)
        raise


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runtime', required=True, type=Path)
    p.add_argument('--redist', type=Path, help='Absolute path to VC/Redist/MSVC/14.52.37025/x64')
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true')
    mode.add_argument('--check', action='store_true')
    p.add_argument('--backup', type=Path)
    args = p.parse_args()
    if args.apply != bool(args.backup) or args.apply and args.redist is None:
        p.error('--apply requires both --redist and --backup')
    spec = json.loads(EXPECTED.read_bytes())
    changes = plan(args.runtime, args.redist, spec)
    status = 'ready'
    if changes:
        status = 'requires preparation'
        if args.apply:
            install(args.runtime, args.redist, args.backup, changes, spec)
            status = 'prepared'
    print(json.dumps(dict(status=status, version=spec['version'], locations=len(spec['paths']),
                          inputs=len(spec['redist']), changed=list(changes))))
    return int(args.check and bool(changes))


if __name__ == '__main__':
    sys.exit(main())
