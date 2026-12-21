"""Prepare a pinned FAISS CPU 1.16.1 Windows runtime, outside the running app.

Use --check to validate the modified runtime before packaging, or --apply with
--inputs pointing at the built faiss_cpu.libs directory and --backup pointing
at a new sibling of the payload. No network access and no runtime enforcement.
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
from pathlib import Path
import stat


META = 'faiss_cpu-1.16.1.dist-info'
RECORD = META + '/RECORD'
INIT = 'faiss/__init__.py'
LIB = 'faiss_cpu.libs/'
BLAS = LIB + 'libopenblas.dll'
OLD = {
    INIT: '50335a65c34030ee10ca886e7e0c1e38e8228efb2753f95fbf15892a48202b4c',
    BLAS: 'e824cf9fc22e5949807ce995a32e413a345fb97e63e6d10cfbf41aa86382193c',
}
FIXED = {
    'faiss/faiss.dll': '8d336e1218fd03ce6ef2f1383531720a2d3eeef3cf02c43016d629f7e7196962',
    'faiss/_swigfaiss.pyd': '0e215e4819141e68945671c59f7302cbf0714697cec01ff07c19c847f470d57e',
    'av.libs/libgcc_s_seh-1.dll': '44f6318f96eb2aaf6e90400bb1178ab6d55b01ae2cf24846d6b30d96e87e89dd',
    'av.libs/libwinpthread-1.dll': '8aea76a1541fa76faf73b2c44eeb718dacd988d05c5c6970761a5c4ef94b776c',
}
NEW = {
    INIT: 'adb933f2640bf20b5648d5251dc023848881ccde1c88ea5dad108ef3c4122f7e',
    BLAS: '138e45ab8e3b92a845236fa68ef53dd2efb15c97a76804472b14fd79f90a130b',
    LIB + 'libgfortran-5.dll': '36083c92d429c4e1c0a71de5cf85ca0857100bda61b17071a80097986e8657b3',
    LIB + 'libquadmath-0.dll': 'a7acad982c59a2de887554190767e6a88a54cf8edb0dbcc2da77c7eb20fe52b5',
}
LOADER = """# Studio Blackwhale, 2026-12-22. Share the bundled GCC runtime with PyAV.
def _load_blackwhale_faiss():
    import ctypes
    import os

    directory = os.path.dirname(os.path.abspath(__file__))
    site = os.path.dirname(directory)
    # Resolve the private libraries now. Restore the search path even on error.
    with os.add_dll_directory(os.path.join(site, 'av.libs')), \\
            os.add_dll_directory(os.path.join(site, 'faiss_cpu.libs')):
        return ctypes.WinDLL(os.path.join(directory, 'faiss.dll'))


_blackwhale_faiss_dll = _load_blackwhale_faiss()
del _load_blackwhale_faiss"""


def modify_loader(data):
    start = data.index(b'# start delvewheel patch')
    end = data.index(b'# end delvewheel patch') + len(b'# end delvewheel patch')
    return data[:start] + LOADER.replace('\n', '\r\n').encode('ascii') + data[end:]


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def row(key, blob):
    digest = base64.urlsafe_b64encode(hashlib.sha256(blob).digest()).decode('ascii')
    return [key, 'sha256=' + digest.rstrip('='), str(len(blob))]


def checked_path(path):
    p = path.absolute()
    if p.resolve() != p or p.is_symlink() or (
        p.exists() and getattr(p.lstat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError(f'Unexpected link or path: {p}')
    return p


def verify(site, expected):
    metadata = list(site.glob('faiss_cpu-*.dist-info'))
    if metadata != [site / META]:
        raise ValueError(f'Unexpected FAISS distribution: {metadata}')
    allowed = {k for k in expected if k.startswith(LIB)} | {LIB + 'msvcp140.dll', LIB + 'vcomp140.dll'}
    present = {LIB + p.name for p in checked_path(site / LIB).iterdir() if p.is_file()}
    if present != allowed:
        raise ValueError(f'Unexpected FAISS libraries: {sorted(present ^ allowed)}')
    rows = list(csv.reader(checked_path(site / RECORD).read_text(encoding='utf-8').splitlines()))
    entries = {r[0]: r for r in rows}
    if len(entries) != len(rows) or entries.get(RECORD) != [RECORD, '', '']:
        raise ValueError('Invalid FAISS RECORD')
    for key, digest in {**FIXED, **expected}.items():
        value = checked_path(site / key).read_bytes()
        if sha(value) != digest:
            raise ValueError(f'Unexpected FAISS input: {key}')
        if not key.startswith('av.libs/') and entries.get(key) != row(key, value):
            raise ValueError(f'FAISS RECORD mismatch: {key}')
    if any(k in entries for k in NEW.keys() - expected.keys()):
        raise ValueError('Unexpected library reference in FAISS RECORD')
    return rows


def prepare(runtime, *, inputs=None, backup=None, apply=False):
    runtime = checked_path(runtime)
    site = checked_path(runtime / 'Lib/site-packages')
    if not apply or (site / LIB / 'libquadmath-0.dll').exists():
        verify(site, NEW)
        return 'verified'
    if inputs is None or backup is None:
        raise ValueError('Applying the FAISS change requires --inputs and --backup')
    inputs, backup = checked_path(inputs), checked_path(backup)
    if backup.exists() or backup.is_relative_to(runtime.parent) or backup.drive != runtime.drive:
        raise ValueError('Choose a new same-volume backup folder outside the payload')
    original = verify(site, OLD)
    new_files = {INIT: modify_loader((site / INIT).read_bytes())}
    for key in NEW:
        if key != INIT:
            new_files[key] = checked_path(inputs / Path(key).name).read_bytes()
        if sha(new_files[key]) != NEW[key]:
            raise ValueError(f'FAISS replacement mismatch: {key}')
    stream = io.StringIO(newline='')
    writer = csv.writer(stream, lineterminator='\n')
    for item in original:
        writer.writerow(row(item[0], new_files[item[0]]) if item[0] in OLD else item)
    for key in sorted(NEW.keys() - OLD.keys()):
        writer.writerow(row(key, new_files[key]))
    new_files[RECORD] = stream.getvalue().encode('utf-8')
    backup.mkdir(parents=True)
    backups, installed = [], []
    try:
        for key, value in new_files.items():
            staged = backup / 'incoming' / key
            staged.parent.mkdir(parents=True, exist_ok=True)
            with staged.open('xb') as f:
                f.write(value)
            if staged.read_bytes() != value:
                raise OSError(f'Failed staging FAISS file {key}')
        for key in new_files:
            target = checked_path(site / key)
            if key in OLD or key == RECORD:
                saved = backup / key
                saved.parent.mkdir(parents=True, exist_ok=True)
                target.rename(saved)
                backups.append((target, saved))
            elif target.exists():
                raise ValueError(f'Unexpected file: {target}')
            staged = backup / 'incoming' / key
            staged.rename(target)
            installed.append((target, staged))
        verify(site, NEW)
    except BaseException:
        for target, staged in reversed(installed):
            target.rename(staged)
        for target, saved in reversed(backups):
            saved.rename(target)
        raise
    return 'prepared'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--apply', action='store_true')
    parser.add_argument('--inputs', type=Path)
    parser.add_argument('--backup', type=Path)
    args = parser.parse_args()
    print(prepare(args.runtime, inputs=args.inputs, backup=args.backup, apply=args.apply))
