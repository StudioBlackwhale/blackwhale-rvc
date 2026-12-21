"""Omit Numba's two unused CUDA Toolkit 11.2.2 headers during packaging.

Use an idle staged runtime, never an installed application. Keep the original
Numba license notices. This application runs its Numba kernels on CPU. The
separate PyTorch CUDA implementation does not use Numba's CUDA FP16 compiler.
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import os
from pathlib import Path
import stat
import tempfile

DIST = 'numba-0.68.1.dist-info'
RECORD = DIST + '/RECORD'
HEADERS = {
    'numba/cuda/cuda_fp16.h': '98653de84c901e90b902af6625039e09469b59b2838a735a72a5398661091c63',
    'numba/cuda/cuda_fp16.hpp': '6dd839399ca1146dba5278cfae1c97c8bfe372f40d928277c4d8994b6091a741',
}
NOTICES = {
    DIST + '/licenses/LICENSE': '5f7ae5e48a0a107a9d86a9ef6c18dcce68e55959855d39380050deaea366631c',
    DIST + '/licenses/LICENSES.third-party': 'e5ea3f50f1c1aa518a86903b85dfd40c4765589998eb683b9382d111d91bb9ee',
}


def checked(p, *, directory=False):
    if not p.is_absolute() or '..' in p.parts or p.drive.startswith('\\\\') or p.resolve() != p:
        raise ValueError(f'Expected an absolute local path without aliases: {p}')
    for part in (*reversed(p.parents), p):
        info = part.lstat()
        expected = stat.S_ISREG if part == p and not directory else stat.S_ISDIR
        if not expected(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise ValueError(f'Unexpected or redirected path: {part}')
    return p


def original(root, entry, expected):
    data = checked(root / entry).read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f'Unreviewed Numba file: {entry}')
    return data


def cleaned_record(raw, originals):
    expected = {**NOTICES, **(HEADERS if originals else {})}
    seen = set()
    kept = []
    for line in raw.splitlines(keepends=True):
        row = next(csv.reader([line.decode('utf-8')]))
        if len(row) != 3:
            raise ValueError('Malformed Numba RECORD')
        path, sig, size = row
        path = path.replace('\\', '/')
        if path in seen:
            raise ValueError(f'Duplicate Numba RECORD entry: {path}')
        seen.add(path)
        if path == RECORD and (sig or size):
            raise ValueError('Unexpected Numba RECORD self-reference')
        if path.rsplit('/', 1)[-1].casefold() in ('cuda_fp16.h', 'cuda_fp16.hpp') and path not in expected:
            raise ValueError(f'Unexpected CUDA Toolkit header in RECORD: {path}')
        if path in expected:
            digest = base64.urlsafe_b64encode(bytes.fromhex(expected[path])).rstrip(b'=').decode()
            if sig != 'sha256=' + digest or not size.isdecimal():
                raise ValueError(f'Unreviewed Numba RECORD entry: {path}')
            if path in HEADERS:
                if int(size) != len(originals[path]):
                    raise ValueError('CUDA header length changed')
                continue
        kept.append(line)
    if not seen.issuperset({RECORD, *expected}):
        raise ValueError('Missing expected Numba RECORD entry')
    return b''.join(kept)


def replace_record(path, raw):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='RECORD-', delete=False) as tmp:
        name = Path(tmp.name)
        try:
            tmp.write(raw)
        except BaseException:
            tmp.close()
            name.unlink(missing_ok=True)
            raise
    try:
        os.replace(name, path)
    finally:
        name.unlink(missing_ok=True)


def prepare(runtime, action='check', backup=None):
    if action not in ('check', 'apply', 'restore'):
        raise ValueError(action)
    site = checked(runtime / 'Lib/site-packages', directory=True)
    checked(site / 'numba/cuda', directory=True)
    for entry, digest in NOTICES.items():
        original(site, entry, digest)
    path = checked(site / RECORD)
    raw = path.read_bytes()
    present = {k for k in HEADERS if os.path.lexists(site / k)}
    if not present and action != 'restore':
        cleaned_record(raw, {})
        return 'clean'
    if action == 'check':
        raise ValueError('CUDA Toolkit headers still present in Numba')
    if backup is None or not backup.name or backup.is_relative_to(runtime.parent) or backup.resolve() != backup:
        raise ValueError('Use a separate, absolute backup folder outside the payload')
    checked(backup.parent, directory=True)
    if action == 'apply':
        if present != set(HEADERS):
            raise ValueError('Incomplete Numba header inventory')
        inputs = {k: original(site, k, h) for k, h in HEADERS.items()}
        new = cleaned_record(raw, inputs)
        backup.mkdir()
        with (backup / 'RECORD').open('xb') as out:
            out.write(raw)
        for k, data in inputs.items():
            with (backup / Path(k).name).open('xb') as out:
                out.write(data)
        if checked(backup / 'RECORD').read_bytes() != raw:
            raise ValueError('Numba RECORD backup verification failed')
        for k, h in HEADERS.items():
            original(backup, Path(k).name, h)
    else:
        if present:
            raise ValueError('Restore will not overwrite existing headers')
        new = checked(backup / 'RECORD').read_bytes()
        inputs = {k: original(backup, Path(k).name, h) for k, h in HEADERS.items()}
        if cleaned_record(new, inputs) != raw:
            raise ValueError('Mismatched runtime and backup')
    changed = []
    try:
        for k, data in inputs.items():
            if action == 'apply':
                original(site, k, HEADERS[k])
                (site / k).unlink()
                changed.append(k)
            else:
                with (site / k).open('xb') as out:
                    changed.append(k)
                    out.write(data)
                original(site, k, HEADERS[k])
        if checked(path).read_bytes() != raw:
            raise ValueError('Numba RECORD changed during preparation')
        replace_record(path, new)
    except BaseException:
        for k in reversed(changed):
            if action == 'apply':
                with (site / k).open('xb') as out:
                    out.write(inputs[k])
            else:
                (site / k).unlink()
        raise
    return 'restored' if action == 'restore' else 'prepared'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', required=True, type=Path)
    parser.add_argument('--backup', type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    for operation in ('check', 'apply', 'restore'):
        mode.add_argument('--' + operation, dest='action', action='store_const', const=operation)
    args = parser.parse_args()
    print('Numba:', prepare(args.runtime, args.action, args.backup))
