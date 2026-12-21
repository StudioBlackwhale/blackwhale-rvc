"""Prepare the two private intermediate wheels and repack only the reviewed inference sources.

Run from an extracted application source companion. Use a clean build account and
CPython 3.11 on Windows x64. No dependency or model downloads are performed here.
"""
import argparse
from pathlib import Path
import hashlib
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import shutil
import zipfile

HERE = Path(__file__).resolve().parent
SETUP = HERE.parent / 'chatterbox-offline'
INTERMEDIATE = 's3tokenizer-0.3.0+blackwhale.inference-py3-none-any.whl'


def check(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f'Unexpected build input or result {path.name}')


def change(path, pairs):
    text = path.read_text('utf-8')
    for old, new in pairs:
        if text.count(old) != 1:
            raise ValueError(f'Unexpected source {path.name}')
        text = text.replace(old, new)
    path.write_text(text, encoding='utf-8', newline='\n')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('checkout', type=Path, help='Pinned Chatterbox source checkout')
    p.add_argument('tools', type=Path, help='Directory containing the three files named in build-inputs.json')
    p.add_argument('uv', type=Path, help='uv 0.13.12')
    p.add_argument('output', type=Path, help='A new output directory')
    args = p.parse_args()
    if not __debug__ or sys.version_info[:2] != (3, 11) or sys.platform != 'win32':
        p.error('Use Windows Python 3.11 without -O.')
    tools = args.tools.resolve(strict=True)
    uv = args.uv.resolve(strict=True)
    if not subprocess.check_output([str(uv), '--version']).startswith(b'uv 0.13.12 '):
        p.error('Unexpected uv version.')
    output = args.output.resolve()
    if output.exists():
        p.error('Choose a new output directory.')
    inputs = json.loads((HERE / 'build-inputs.json').read_bytes())
    env = dict(os.environ, UV_PYTHON_DOWNLOADS='never', UV_OFFLINE='1',
               SOURCE_DATE_EPOCH='1782864000', PYTHONHASHSEED='0')
    run = lambda *cmd: subprocess.run([str(k) for k in cmd], check=True, env=env)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp).resolve()
        env['UV_CACHE_DIR'] = str(tmp / 'uv-cache')
        only = tmp / 'tools'
        only.mkdir()
        for row in inputs.values():
            name = row['filename']
            if Path(name).name != name or ':' in name:
                raise ValueError('Unexpected dependency filename')
            shutil.copyfile(tools / name, only / name)
            check(only / name, row['sha256'])
        builddir = tmp / 'speech-refresh'
        builddir.mkdir()
        private = builddir / 'inputs'
        run(sys.executable, '-I', '-B', SETUP / 'build.py', args.checkout.resolve(strict=True), only, uv, private)
        src = tmp / 'source'
        with tarfile.open(only / inputs['s3tokenizer']['filename']) as tar:
            for entry in tar:
                if entry.isdir():
                    continue
                folder, name = entry.name.split('/', 1)
                where = (src / name).resolve()
                if not entry.isfile() or folder != 's3tokenizer-0.3.0' or ':' in name or not where.is_relative_to(src):
                    raise ValueError(entry.name)
                where.parent.mkdir(parents=True, exist_ok=True)
                with where.open('xb') as dest:
                    dest.write(tar.extractfile(entry).read())
        change(src / 'setup.py', [('version="0.3.0"', 'version="0.3.0+blackwhale.inference"'),
                                 ('"dev": ["pytest"', '"dev": ["pre-commit", "pytest"')])
        change(src / 'requirements.txt', [('pre-commit\n', '')])
        run(uv, 'build', '--no-config', '--offline', '--no-index', '--find-links', only,
            '--wheel', '--python', sys.executable, '--out-dir', private, src)
        check(private / INTERMEDIATE, '18c0a671e438398365e8d33de41898fe96e4cfedf3dd76d82614395da4c2cb0c')
        for k in ('build.py', 'merge.py'):
            shutil.copyfile(HERE / k, builddir / k)
        shutil.copyfile(HERE / 'base-sources.json', private / 'sources.json')
        final = tmp / 'final'
        run(sys.executable, '-I', '-B', builddir / 'build.py', final)
        lock = (HERE.parent / 'runtime-314-chatterbox.lock').read_text('utf-8')
        rows = json.loads((final / 'manifest.json').read_bytes())
        if len(rows) != 2:
            raise ValueError('Incorrect number of wheel records.')
        for row in rows:
            check(final / row['new_file'], row['new_sha256'])
            if '--hash=sha256:' + row['new_sha256'] not in lock:
                raise ValueError('Result does not match the integrated lock.')
        shutil.copytree(final, output)


if __name__ == '__main__':
    main()
