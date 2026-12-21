"""Link OpenBLAS 0.3.30 x64 against MSYS2 GCC 16.2 runtime DLLs on Windows.

Python 3.11+, Windows tar (zstd), MSYS2 UCRT64 compiler and binutils.
Use a new output path outside the application. No network or installation.
"""
from pathlib import Path
import argparse
import hashlib
import json
import os
import shutil
import subprocess


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kit', type=Path, help='Relink kit root containing lib/ and sources/')
    parser.add_argument('packages', type=Path, help='Directory containing the pinned MSYS2 packages')
    parser.add_argument('compiler_bin', type=Path, help='MSYS2 ucrt64/bin directory')
    parser.add_argument('output', type=Path, help='New build directory')
    args = parser.parse_args()
    kit = args.kit.resolve(strict=True)
    packages = args.packages.resolve(strict=True)
    compiler = args.compiler_bin.resolve(strict=True)
    out = args.output.resolve()
    spec = json.loads((kit / 'inputs.json').read_bytes())
    for name, expected in spec['files'].items():
        source = kit / name
        if not source.resolve().is_relative_to(kit) or digest(source) != expected:
            raise ValueError(f'Check relink input {name} against inputs.json')
    out.mkdir(parents=True, exist_ok=False)
    env = dict(os.environ)
    env.update(PATH=str(compiler) + os.pathsep + env['PATH'], SOURCE_DATE_EPOCH='1763606371',
               TEMP=str(out), TMP=str(out), LC_ALL='C')

    def run(*argv):
        subprocess.run(argv, check=True, env=env, cwd=out)

    for name in spec['files']:
        target = out / name
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(kit / name, target)
    for name, item in spec['runtimes'].items():
        source = packages / name
        if digest(source) != item['sha256']:
            raise ValueError(f'MSYS2 package mismatch: {name}')
        dll = 'ucrt64/bin/' + item['dll']
        run('tar.exe', '-xf', str(source), dll)
        if digest(out / dll) != item['dll_sha256']:
            raise ValueError(f'MSYS2 library mismatch: {dll}')
    gcc = compiler / 'gcc.exe'
    run(gcc, '-O2', '-I.', '-c', 'OpenBLAS-0.3.30/exports/dllinit.c', '-o', 'dllinit.o')
    run(compiler / 'dlltool.exe', '--deterministic-libraries', '-d', 'cprintf.def', '-l', 'libcprintf.a')
    run(gcc, '-shared', '-s', '-o', 'libopenblas.dll', '-Wl,--no-insert-timestamp',
        'lib/libopenblas.def', 'dllinit.o', '-Wl,--whole-archive', 'lib/libopenblas.a',
        '-Wl,--no-whole-archive', 'ucrt64/bin/libgfortran-5.dll', 'ucrt64/bin/libquadmath-0.dll',
        'libcprintf.a', '-lpthread', '-ladvapi32')
    libs = out / 'faiss_cpu.libs'
    libs.mkdir()
    for dll in [out / 'libopenblas.dll', *(out / 'ucrt64/bin').glob('*.dll')]:
        shutil.copyfile(dll, libs / dll.name)
        print(digest(dll), dll.name)


if __name__ == '__main__':
    main()
