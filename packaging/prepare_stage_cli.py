"""Drop build-host command wrappers from a private, disposable installer stage only.

Run with isolated Python on an idle, fully prepared 'stage' directory.
No SDKs or imports from the stage are needed. A failed stage can be regenerated
from the unchanged source runtime. Run --check before creating the payload manifest.
"""
import argparse
import base64
import csv
import hashlib
import os
from pathlib import Path
import re
import stat
import tempfile


# Application entry points are independent of these pip/uv console scripts.
# Keys and filenames are fixed here; wheel metadata never selects a path to edit.
TOOLS = {
    'cffi': 'cffi-gen-src',
    'charset_normalizer': 'normalizer',
    'future': 'futurize pasteurize',
    'httpx': 'httpx',
    'huggingface_hub': 'hf huggingface-cli tiny-agents',
    'idna': 'idna',
    'markdown_it_py': 'markdown-it',
    'numba': 'numba',
    'numpy': 'f2py numpy-config',
    'onnx': 'backend-test-tools check-model check-node',
    'pygments': 'pygmentize',
    'python_dotenv': 'dotenv',
    'pywin32': 'pywin32_postinstall pywin32_testall',
    'sympy': 'isympy',
    'torch': 'torchfrtrace torchrun',
    'tqdm': 'tqdm',
    'transformers': 'transformers',
    'typer': 'typer',
}
# Plain source files installed by pywin32 do not encode a build interpreter.
KEEP = {'pywin32_postinstall.py', 'pywin32_testall.py'}


def regular(path, directory=False):
    st = path.lstat()
    if (getattr(st, 'st_file_attributes', 0) & 0x400 or path.is_symlink()
            or not (stat.S_ISDIR if directory else stat.S_ISREG)(st.st_mode)):
        raise ValueError(f'Not a plain stage path: {path}')
    return path


def check_stage(stage):
    if (not stage.is_absolute() or stage.name.casefold() != 'stage' or '..' in stage.parts
            or str(stage).startswith('\\\\') or stage.resolve(strict=True) != stage):
        raise ValueError('An absolute local installer stage ending in stage is required')
    interpreter = Path(os.sys.executable).resolve()
    if interpreter.is_relative_to(stage) and (
            interpreter != stage / 'runtime' / 'python.exe'
            or not os.sys.flags.isolated or not os.sys.flags.dont_write_bytecode):
        raise ValueError('Run the staging interpreter with -I -B')
    site = stage / 'runtime' / 'Lib' / 'site-packages'
    for part in (*reversed(site.parents), site, site / 'bin'):
        regular(part, True)
    if any(os.path.lexists(stage / name) for name in ('.git', 'rvc-build.json', 'BlackwhaleRVC-Dev.exe')):
        raise ValueError('Refusing a development checkout')
    regular(stage / 'runtime' / 'python.exe')
    return site


def prepare(stage, variant):
    site = check_stage(stage)
    expected = {'bin/' + cmd + ('' if cmd == 'numba' else '.exe'): owner
                for owner, labels in TOOLS.items()
                for cmd in labels.split() if variant == 'cuda' or owner != 'torch'}
    actual = set()
    for item in (site / 'bin').iterdir():
        regular(item)
        if item.name not in KEEP:
            actual.add('bin/' + item.name)
    unexpected = actual - expected.keys()
    if unexpected:
        raise ValueError(f'Unreviewed command wrappers: {sorted(unexpected)}')
    torch = {'cpu': 'torch-2.15.0+cpu.dist-info', 'cuda': 'torch-2.15.0+cu132.dist-info'}[variant]
    if [d.name for d in site.glob('torch-*.dist-info')] != [torch]:
        raise ValueError('Staged torch variant does not match')
    records = {}
    seen = set()
    targets = {}
    for info in sorted(site.glob('*.dist-info')):
        regular(info, True)
        owner = info.name.partition('-')[0]
        record = regular(info / 'RECORD')
        raw = record.read_bytes()
        keep = []
        for line in raw.splitlines(keepends=True):
            name, signature, length = next(csv.reader([line.decode('utf8')]))
            key = os.path.normpath(name).replace('\\', '/').casefold()
            if not key.startswith('bin/') or key[4:] in KEEP:
                keep.append(line)
                continue
            if name not in expected or owner != expected[name] or name in seen:
                raise ValueError(f'Unexpected wrapper RECORD entry in {info.name}: {name}')
            seen.add(name)
            if name not in actual:
                raise ValueError(f'Missing wrapper listed in RECORD: {name}')
            # Derive the target from the fixed whitelist, independently of RECORD.
            canonical = name
            path = regular(site / canonical)
            data = path.read_bytes()
            sig = 'sha256=' + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip('=')
            if sig != signature or str(len(data)) != length:
                raise ValueError(f'Changed console script: {name}')
            if not re.search(rb'#![^\r\n]{0,1024}python(?:w)?\.exe"?\r?\n', data, flags=re.I):
                raise ValueError(f'Unrecognized Python entry point: {name}')
            targets[path] = data
        new = b''.join(keep)
        if raw != new:
            records[record] = (raw, new)
    if seen != actual:
        raise ValueError('Unowned console script in bin')
    return records, targets


def replace_file(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        stream.write(data)
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def run(stage, variant, apply):
    records, targets = prepare(stage, variant)
    if not apply and targets:
        raise ValueError('Build-host command wrappers remain in stage')
    # Replace directory entries, never write through a hard link to a source runtime.
    if targets:
        removed, updated = [], []
        try:
            for path, (raw, new) in records.items():
                if regular(path).read_bytes() != raw:
                    raise ValueError(f'RECORD changed: {path}')
                replace_file(path, new)
                updated.append(path)
            for path, data in targets.items():
                if regular(path).read_bytes() != data:
                    raise ValueError(f'Wrapper changed: {path}')
                path.unlink()
                removed.append(path)
            if prepare(stage, variant) != ({}, {}):
                raise ValueError('Wrapper cleanup verification failed')
        except BaseException:
            for path in removed:
                replace_file(path, targets[path])
            for path in updated:
                replace_file(path, records[path][0])
            raise
    return len(targets), len(records), sum(map(len, targets.values()))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', type=Path)
    parser.add_argument('--torch-variant', choices=['cpu', 'cuda'], required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--apply', action='store_true')
    mode.add_argument('--check', action='store_true')
    args = parser.parse_args()
    count, total, size = run(args.stage, args.torch_variant, args.apply)
    print(f'Console wrappers removed {count}, RECORD files updated {total}, bytes removed {size}')
