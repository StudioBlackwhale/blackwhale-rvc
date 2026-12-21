r"""Remove two pinned optional NVIDIA components from a private, idle runtime stage.

Use a separate Python 3.11+ executable. No imports from the stage are performed.
Example: python -I -B trim_cuda_runtime.py C:\stage --apply --backup D:\records\cuda
         python -I -B trim_cuda_runtime.py C:\stage --check
         python -I -B trim_cuda_runtime.py C:\stage --restore --backup D:\records\cuda
The backup is private, NOT part of the payload. No input wheel is modified.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile

REMOVED = {
    'cusolverMg64_12.dll': (111848560, '57d0771468a7e93524872d83d4748464b16361e618b9cf36f798d09aa1c2a17b'),
    'nvperf_host.dll': (28580976, 'd83b5df183c6ac0fefb59991247365b590a7ebe4a7f8c2b8a915b338cd1564e6'),
}
DIST = 'torch-2.15.0+cu132.dist-info'


def checked(p: Path, directory=False):
    """Refuse links, path aliases, special files and unexpected directory layouts."""
    if not p.is_absolute() or '..' in p.parts or p.drive.startswith('\\\\'):
        raise ValueError(f'Expected a local, absolute path: {p}')
    for part in (*reversed(p.parents), p):
        st = part.lstat()
        if stat.S_ISLNK(st.st_mode) or getattr(st, 'st_file_attributes', 0) & 0x400:
            raise ValueError(f'Redirected path: {part}')
    if not (stat.S_ISDIR if directory else stat.S_ISREG)(st.st_mode) or p.resolve() != p:
        raise ValueError(f'Unexpected file type or alias: {p}')
    return st


def sha(p: Path):
    with p.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def check_dll(p: Path):
    size, expected = REMOVED[p.name]
    if checked(p).st_size != size or sha(p) != expected:
        raise ValueError(f'NVIDIA component changed; review before excluding: {p}')


def strip_rows(raw: bytes, require: bool):
    """Allow wheel installers to update unrelated rows, retaining their exact bytes."""
    prefix = b'torch/lib/'
    found = set()
    kept = []
    for row in raw.splitlines(keepends=True):
        clean = row.rstrip(b'\r\n')
        path = clean.split(b',', 1)[0].replace(b'\\', b'/').strip(b'"')
        name = path.split(b'/')[-1].decode('utf-8')
        if name.casefold() not in {n.casefold() for n in REMOVED}:
            kept.append(row)
            continue
        if name not in REMOVED or not require or name in found:
            raise ValueError(f'Unexpected NVIDIA RECORD entry: {name}')
        size, h = REMOVED[name]
        encoded = base64.urlsafe_b64encode(bytes.fromhex(h)).rstrip(b'=')
        if clean != prefix + name.encode() + b',sha256=' + encoded + b',' + str(size).encode():
            raise ValueError(f'Invalid NVIDIA RECORD entry: {name}')
        found.add(name)
    if require and found != set(REMOVED):
        raise ValueError('Incomplete NVIDIA RECORD entries')
    if not any(row.rstrip(b'\r\n') == (DIST + '/RECORD,,').encode() for row in kept):
        raise ValueError('Unexpected torch installation manifest')
    return b''.join(kept)


def atomic_record(path: Path, contents: bytes):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='RECORD-', delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(contents)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def copy_new(src: Path, dest: Path):
    with src.open('rb') as r:
        w = dest.open('xb')
        try:
            with w:
                shutil.copyfileobj(r, w, 2**20)
        except BaseException:
            dest.unlink(missing_ok=True)
            raise


def verify_notices(root: Path, *, cpu=False):
    """Pin the component manifest and enforce the remaining NVIDIA DLL inventory."""
    folder = root / 'licenses' / 'nvidia'
    notice = folder / 'NOTICE.txt'
    manifest = folder / 'components.json'
    for path, digest in (
        (notice, '4c5ac870976e5d45e7f6a87d8bfb089d5f85b26dd16c48de177686bb6f1e1cf4'),
        (manifest, 'ea8967d656cc18e25fdacb98b739f4075d8933cc426417af9e2093bbcae0082d'),
    ):
        checked(path)
        # Ignore CRLF conversion from checkout, retaining exact source data.
        if sha(path) != digest and hashlib.sha256(path.read_bytes().replace(b'\r\n', b'\n')).hexdigest() != digest:
            raise ValueError(f'NVIDIA license document changed; review required: {path}')
    listing = json.loads(manifest.read_text(encoding='utf-8'))
    if cpu:
        return listing
    lib = root / 'runtime' / 'Lib' / 'site-packages' / 'torch' / 'lib'
    payload = {p.name for p in lib.iterdir() if p.name.lower().startswith(('cu', 'nv'))
               and p.suffix.lower() == '.dll'}
    if payload != {r['name'] for r in listing['files']}:
        raise ValueError('Unreviewed or missing NVIDIA DLL')
    for row in listing['files']:
        p = lib / row['name']
        if checked(p).st_size != row['size'] or sha(p) != row['sha256']:
            raise ValueError(f'NVIDIA dependency differs from the reviewed binary: {p}')


def run(root: Path, mode: str, backup: Path | None = None):
    checked(root, directory=True)
    if mode != 'check' and Path(sys.executable).resolve().is_relative_to(root):
        raise ValueError('Use a separate Python executable with the target idle')
    site = root / 'runtime' / 'Lib' / 'site-packages'
    lib = site / 'torch' / 'lib'
    record = site / DIST / 'RECORD'
    checked(lib, directory=True)
    checked(record)
    if sorted(site.glob('torch-*.dist-info')) != [record.parent]:
        raise ValueError('Unexpected torch installation')
    raw = record.read_bytes()
    targets = [lib / name for name in REMOVED]
    present = [os.path.lexists(p) for p in targets]
    if mode == 'check' or (mode == 'apply' and not any(present)):
        if any(present):
            raise ValueError('Unexpected optional NVIDIA components in staged runtime')
        strip_rows(raw, False)
        return 'trimmed'
    if (backup is None or backup.is_relative_to(root)
            or root.is_relative_to(backup) or not backup.is_absolute()):
        raise ValueError('Use a dedicated external backup directory')
    if mode == 'apply':
        if not all(present):
            raise ValueError('Incomplete installation; verify the original files')
        for p in targets:
            check_dll(p)
        trimmed = strip_rows(raw, True)
        checked(backup.parent, directory=True)
        backup.mkdir()
        checked(backup, directory=True)
        for p in [record, *targets]:
            copy_new(p, backup / p.name)
        if (backup / 'RECORD').read_bytes() != raw:
            raise IOError('Incomplete manifest backup')
        for p in targets:
            check_dll(backup / p.name)
        if record.read_bytes() != raw:
            raise ValueError('The staged manifest changed during backup')
        moved = []
        try:
            for p in targets:
                check_dll(p)
                p.unlink()
                moved.append(p)
            atomic_record(record, trimmed)
        except BaseException:
            for p in moved:
                copy_new(backup / p.name, p)
            raise
        return 'applied'
    if mode != 'restore' or any(present):
        raise ValueError('Restore requires a fully trimmed runtime')
    checked(backup / 'RECORD')
    original = (backup / 'RECORD').read_bytes()
    if strip_rows(original, True) != raw:
        raise ValueError('Backup does not match this runtime')
    for p in targets:
        check_dll(backup / p.name)
    restored = []
    try:
        for p in targets:
            copy_new(backup / p.name, p)
            restored.append(p)
            check_dll(p)
        atomic_record(record, original)
    except BaseException:
        for p in restored:
            p.unlink()
        raise
    return 'restored'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    for op in ('check', 'apply', 'restore'):
        action.add_argument('--' + op, dest='mode', action='store_const', const=op)
    parser.add_argument('--backup', type=Path)
    parser.add_argument('--notices', action='store_true',
                        help='When checking, also verify the notices and all retained NVIDIA DLLs')
    parser.add_argument('--torch-variant', choices=('cuda', 'cpu'), default='cuda')
    args = parser.parse_args()
    if args.notices and args.mode != 'check':
        parser.error('--notices requires --check')
    if args.torch_variant == 'cpu':
        if args.mode != 'check' or args.backup or not args.notices:
            parser.error('Use --check --notices for the CPU torch stage')
        # The component inventory stays in both builds as an explicit
        # exclusion list for CPU. Import only the adjacent build tool.
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from prepare_cpu_torch import check_for_cuda, verify_cpu_runtime
        sys.path.pop(0)
        listing = verify_notices(args.root, cpu=True)
        listing['files'].extend({'size': size, 'sha256': sha256}
                                for size, sha256 in REMOVED.values())
        check_for_cuda(args.root, listing)
        verify_cpu_runtime(args.root / 'runtime')
        print('CPU torch verified, no CUDA runtime distributed.')
    else:
        result = run(args.root, args.mode, args.backup)
        if args.notices:
            verify_notices(args.root)
        print(result)
