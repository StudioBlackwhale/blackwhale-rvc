"""Check the reviewed Windows binary set and the notices shipped alongside it.

This verifies file identities and package preparation, not distribution rights.
The manifest is kept with the build tools, outside the installed payload.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys


HERE = Path(__file__).resolve().parent
AV_VERSION = '17.0.1+blackwhale.lgpl1'
SITE = 'runtime/Lib/site-packages/'
FORBIDDEN = ('libx264', 'libx265', 'libopenh264')


def fingerprint(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verify(root, *, notices_only=False, torch_variant='cuda'):
    root = Path(root).resolve(strict=True)
    spec = json.loads((HERE / 'reviewed-runtime.json').read_bytes())
    for rel, expected in spec['files'].items():
        if notices_only and rel.startswith(('runtime/', 'assets/')):
            continue
        path = root / PurePosixPath(rel)
        if not path.resolve().is_relative_to(root) or not path.is_file() or fingerprint(path) != expected:
            raise ValueError(f'Expected reviewed file is missing or changed: {rel}')
    if notices_only:
        return
    site = root / SITE
    names = {f.name.casefold() for f in (site / 'av.libs').iterdir() if f.is_file()}
    expected = {PurePosixPath(k).name.casefold() for k in spec['files'] if k.startswith(SITE + 'av.libs/')}
    if names != expected or any(n.startswith(FORBIDDEN) for n in names):
        raise ValueError(f'Unexpected FFmpeg library set: {sorted(names ^ expected)}')
    av_dirs = [p.name.casefold() for p in site.glob('av-*.dist-info')]
    if av_dirs != [f'av-{AV_VERSION}.dist-info']:
        raise ValueError(f'Expected a single approved PyAV distribution, found {av_dirs}')
    audio = site / '_soundfile_data'
    if {p.name for p in audio.glob('*.dll')} != {'libsndfile_x64.dll'}:
        raise ValueError('Unexpected libsndfile runtime')
    if {p.name for p in site.glob('soundfile-*.dist-info')} != {'soundfile-0.14.0+blackwhale.lgpl1.dist-info'}:
        raise ValueError('Unexpected SoundFile package')
    for command in (
        ['prepare_qt_runtime.py', '--runtime', str(root / 'runtime'), '--check'],
        ['prepare_faiss_runtime.py', '--runtime', str(root / 'runtime'), '--check'],
        ['prepare_numba.py', '--runtime', str(root / 'runtime'), '--check'],
        ['prepare_msvc_runtime.py', '--runtime', str(root / 'runtime'), '--check'],
        ['trim_cuda_runtime.py', str(root), '--check', '--notices', '--torch-variant', torch_variant],
    ):
        subprocess.run([sys.executable, '-I', '-B', str(HERE / command[0]), *command[1:]], check=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('--notices-only', action='store_true')
    parser.add_argument('--torch-variant', choices=('cuda', 'cpu'), default='cuda')
    args = parser.parse_args()
    verify(args.root, notices_only=args.notices_only, torch_variant=args.torch_variant)
    print('Reviewed component checks passed.')
