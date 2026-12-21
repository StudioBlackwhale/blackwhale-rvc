"""Validate an explicit staged runtime layout before inventorying release files."""
import argparse
import csv
import hashlib
import importlib.metadata
import io
import json
import ntpath
from pathlib import Path
import re


LAYOUTS = {'unified': {'runtime': 'python314.dll'}}
PINS = json.loads(Path(__file__).with_name('runtime-pins.json').read_text(encoding='utf-8'))
TORCH_VARIANTS = {'cuda': PINS['runtime']['torch'], 'cpu': '2.15.0+cpu'}
MODULE_PROVIDERS = {
    'onnxruntime': {'onnxruntime-windowsml', 'onnxruntime-directml', 'onnxruntime',
                    'onnxruntime-gpu', 'onnxruntime-openvino', 'onnxruntime-qnn', 'onnxruntime-cuda',
                    'onnxruntime-training', 'ort-nightly', 'ort-nightly-directml', 'ort-nightly-gpu'},
    'pyworld': {'pyworld', 'pyworld-prebuilt'},
}


def canonical(name):
    return re.sub(r'[-_.]+', '-', name).lower()


def _check_record_owners(folder, site, distributions):
    """Compare Windows file claims within one runtime, even on non-Windows builders."""
    owners = {}
    for name, distribution in distributions.items():
        # RECORD paths may contain commas or be absolute. Normalize lexically
        # without opening files named by metadata or importing the packages.
        record = distribution.read_text('RECORD')
        if not record:
            continue
        for row in csv.reader(io.StringIO(record)):
            if not row:
                continue
            path = ntpath.normcase(ntpath.normpath(ntpath.join(site, row[0])))
            if not path.endswith(('.py', '.pyd', '.dll')):
                continue
            previous = owners.setdefault(path, name)
            if previous != name:
                raise RuntimeError(f'Conflicting file owners in {folder.name}: '
                                   f'{previous} and {name} both claim {path}')


def _inventory(folder):
    site = folder / 'Lib' / 'site-packages'
    if not site.is_dir():
        raise RuntimeError(f'Required payload runtime is missing: {site}')
    if not site.resolve().is_relative_to(folder.resolve()):
        raise RuntimeError(f'External site-packages in {folder}')
    if (site / 'onnxruntime-cuda').exists():
        raise RuntimeError(f'Unexpected onnxruntime-cuda directory in {folder}')
    packages = {}
    distributions = {}
    for distribution in importlib.metadata.distributions(path=[str(site)]):
        metadata = distribution.metadata or {}
        name, version = metadata.get('Name'), metadata.get('Version')
        if not name or not version:
            raise RuntimeError(f'Incomplete package metadata in {folder}')
        key = canonical(name)
        if key in packages:
            raise RuntimeError(f'Duplicate package in {folder.name}: {name} '
                               f'{packages[key]["version"]} and {version}')
        distributions[name] = distribution
        packages[key] = dict(runtime=folder.name, name=name, version=version,
                             license=metadata.get('License'), home_page=metadata.get('Home-page'))
    for module, variants in MODULE_PROVIDERS.items():
        found = variants.intersection(packages)
        if len(found) > 1:
            raise RuntimeError(f'Conflicting providers for {module} in {folder.name}: {sorted(found)}')
    _check_record_owners(folder, site, distributions)
    return packages


def _require_versions(packages, runtime, pins):
    for name, version in pins.items():
        actual = packages.get(name, {}).get('version')
        if actual != version:
            raise RuntimeError(f'{runtime} requires {name} {version}, found {actual}')


def check_locked_packages(packages, lock_path):
    """Check installed names and versions. Wheel bytes are checked at install time."""
    from packaging.requirements import Requirement
    from packaging.utils import parse_wheel_filename
    from urllib.parse import unquote, urlsplit

    expected = {}
    text = Path(lock_path).read_text(encoding='utf-8-sig').replace('\\\n', ' ')
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        parts = re.split(r'\s+--hash=', line.strip())
        if len(parts) < 2 or any(not re.fullmatch(r'sha256:[a-fA-F0-9]{64}', h.strip()) for h in parts[1:]):
            raise ValueError(f'Missing or invalid SHA256 lock for {parts[0]}')
        req = Requirement(parts[0].strip())
        name = canonical(req.name)
        if name in expected or req.marker or req.extras:
            raise ValueError(f'Expected one unconditional lock entry for {name}')
        if req.url:
            filename = unquote(urlsplit(req.url).path.rsplit('/', 1)[-1])
            project, version, _, _ = parse_wheel_filename(filename)
            if canonical(project) != name:
                raise ValueError(f'Wrong wheel for {name}: {filename}')
            expected[name] = str(version)
        else:
            pins = list(req.specifier)
            if len(pins) != 1 or pins[0].operator != '==' or '*' in pins[0].version:
                raise ValueError(f'Expected exact version for {name}')
            expected[name] = pins[0].version

    installed = {canonical(item['name']): item for item in packages}
    if not expected or len(packages) != len(installed):
        raise ValueError('Empty lock or repeated package')
    _require_versions(installed, 'locked runtime', expected)
    extra = sorted(installed.keys() - expected.keys())
    if extra:
        raise RuntimeError(f'Unlisted packages in locked runtime: {extra}')


def runtime_packages(root, layout, *, torch_variant='cuda'):
    """Read staged metadata without importing torch, Qt or any provider on the build host."""
    root = Path(root).resolve()
    if layout not in LAYOUTS:
        raise ValueError(f'Unknown payload layout: {layout}')
    for path in root.glob('runtime-*'):
        if path.is_dir() or path.name.casefold() == 'runtime-dml':
            raise RuntimeError(f'Unexpected {path.name} in {layout} payload')
    folder = root / 'runtime'
    dll = LAYOUTS[layout]['runtime']
    if folder.resolve() != folder:
        raise RuntimeError(f'External runtime: {folder}')
    for required in ('python.exe', dll):
        if not (folder / required).is_file():
            raise RuntimeError(f'Required runtime file missing: {required}')
    for path in folder.glob('python*.dll'):
        if path.name.lower() not in {'python3.dll', dll}:
            raise RuntimeError(f'Unexpected Python DLL in runtime: {path.name}')
    packages = _inventory(folder)
    if torch_variant not in TORCH_VARIANTS:
        raise ValueError(f'Unknown torch variant: {torch_variant}')
    pins = dict(PINS['runtime'], torch=TORCH_VARIANTS[torch_variant])
    _require_versions(packages, 'runtime', pins)
    if 'torch-directml' in packages or (folder / 'Lib/site-packages/torch_directml').exists():
        raise RuntimeError('torch-directml must not be in the unified runtime')
    return [packages[key] for key in sorted(packages)]


def check_chatterbox_models(rows, packages):
    """Verify the bundled speech models and both offline language dictionaries."""
    present = any(canonical(p['name']) == 'chatterbox-tts' for p in packages)
    prefix = 'assets/chatterbox/'
    actual = {row['path'][len(prefix):]: (row['size'], row['sha256']) for row in rows
              if row['path'].casefold().startswith(prefix)}
    if not present and not actual:
        return
    if not present:
        raise RuntimeError('Chatterbox model found without its runtime package')
    fixed = json.loads(Path(__file__).with_name('chatterbox-weights.json').read_text('utf-8'))
    expected = {row['name']: (row['size'], row['sha256']) for row in fixed['files']}
    if actual != expected:
        changed = sorted(p for p in set(expected) | set(actual) if expected.get(p) != actual.get(p))
        raise RuntimeError(f'Chatterbox offline model inventory differs: {changed}')
    japanese = json.loads(Path(__file__).with_name('chatterbox-japanese.json').read_text('utf-8'))
    files = {row['path']: (row['size'], row['sha256']) for row in rows}
    for name, info in japanese.items():
        if files.get('runtime/Lib/site-packages/' + name) != (info['size'], info['sha256']):
            raise RuntimeError(f'Chatterbox Japanese dependency missing or changed: {name}')


def main(root, output, layout, *, lock=None, torch_variant='cuda'):
    root = Path(root).resolve()
    packages = runtime_packages(root, layout, torch_variant=torch_variant)
    if lock is not None:
        check_locked_packages(packages, lock)
    print(f'Validated {layout} runtime layout: {len(packages)} packages')
    if output is None:
        return
    output = Path(output).resolve()
    if output.is_relative_to(root):
        raise RuntimeError('Manifest output must be outside the staged payload')

    output.with_name('runtime-packages.json').write_text(json.dumps(packages, ensure_ascii=False, indent=2), encoding='utf-8')
    manifest = []
    for path in sorted(root.rglob('*')):
        if not path.is_file():
            continue
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(block)
        manifest.append(dict(path=path.relative_to(root).as_posix(), size=path.stat().st_size, sha256=digest.hexdigest()))
    check_chatterbox_models(manifest, packages)
    output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print('Payload files:', len(manifest), 'bytes:', sum(item['size'] for item in manifest))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('output', nargs='?', type=Path)
    parser.add_argument('--layout', required=True, choices=LAYOUTS)
    parser.add_argument('--check-only', action='store_true', help='Validate only, without writing files')
    parser.add_argument('--lock', type=Path, help='Compare all package names and versions with this hash-pinned lock')
    parser.add_argument('--torch-variant', choices=TORCH_VARIANTS, default='cuda')
    args = parser.parse_args()
    if args.check_only == (args.output is not None):
        parser.error('Supply either an output path or --check-only')
    main(args.root, args.output, args.layout, lock=args.lock, torch_variant=args.torch_variant)
