"""Read-only check of an installed payload, optionally against its previous manifest."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat


FORBIDDEN = ('rvc_ui_layout_prototype/presets.json', 'rvc_ui_layout_prototype/ui_state.json',
             'rvc_ui_layout_prototype/chatterbox_options.json',
             'rvc_ui_layout_prototype/compute.json',
             'rvc_ui_layout_prototype/brand/whale-curve-source.txt',
             'tests', 'docs/measurements', '.git', 'audio-setup-pending',
             'rvc-build.json', 'blackwhalervc-dev.exe')
# Retired 3.1.3 inference inputs. These are program resources only when
# attested by the previous payload manifest. Never apply this to voice folders.
LEGACY_INPUTS = {'assets/hubert/hubert_base.pt', 'assets/hubert/hubert_inputs.pth',
                 'assets/synthesizer_inputs.pth'}
LAYOUTS = {'unified': {'runtime': 'python314.dll'}}


def _key(name):
    """Manifest paths are relative to the payload, with Windows identity rules."""
    value = name.replace('\\', '/')
    if (PureWindowsPath(value).anchor or ':' in value or '\x00' in value or
            any(part in ('', '.', '..') or part.endswith((' ', '.')) for part in value.split('/'))):
        raise ValueError(f'Invalid payload path: {name!r}')
    return value.lower()


def _index(rows):
    items = {}
    for row in rows:
        key = _key(row['path'])
        if key in items:
            raise ValueError(f'Duplicate payload path: {key}')
        if not re.fullmatch('[0-9a-fA-F]{64}', row['sha256']) or row.get('size', 0) < 0:
            raise ValueError(f'Invalid payload hash or size: {key}')
        items[key] = row
    return items


def _digest(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def _user_data(key):
    # Inno preserves .env and config JSON. Never classify personal voices as
    # disposable package files. A .pth inside Python can contain import code.
    if key.split('/')[0].startswith('runtime') or key in LEGACY_INPUTS:
        return False
    return (key == '.env' or key.startswith('configs/') and key.endswith('.json')
            or key.rsplit('/', 1)[-1] in ('presets.json', 'ui_state.json', 'compute.json', 'chatterbox_options.json')
            or key.endswith(('.pth', '.index', '.safetensors', '.pt', '.onnx')))


def _linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0)
                                              & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def verify(root, manifest, preserved, *, previous=None, layout=None):
    """Return a report only. A changed or unowned executable always needs review."""
    root = Path(root)
    if _linked(root.lstat()) or not root.is_dir():
        raise ValueError(f'Invalid install root: {root}')
    current = _index(manifest)
    old = _index(previous or [])
    fixtures = _index({'path': path, 'sha256': sha} for path, sha in preserved.items())
    if not current:
        raise ValueError('Empty payload manifest')
    if layout is None:
        layout = 'unified'
    if layout not in LAYOUTS:
        raise ValueError(f'Unknown payload layout: {layout}')
    runtimes = LAYOUTS[layout]
    expected = dict(current)
    for key, row in fixtures.items():
        if not _user_data(key) or (key in current and key.startswith('assets/')):
            raise ValueError(f'Invalid preservation fixture: {key}')
        expected[key] = row

    def parents(paths):
        for key in paths:
            while '/' in key:
                key = key.rpartition('/')[0]
                yield key

    folders_for_payload = set(parents(current))
    folders = folders_for_payload | set(parents(old.keys() | fixtures.keys() | set(FORBIDDEN)))
    required = {runtime + '/' + name for runtime, dll in runtimes.items()
                for name in ('python.exe', dll)}
    bad_layout = required - current.keys()
    # Reject stale runtimes even if accidentally included by the build.
    for key in current:
        top, _, rest = key.partition('/')
        if ((top == 'runtime' or top.startswith('runtime-')) and top not in runtimes
                and (rest or top == 'runtime-dml')):
            bad_layout.add(top)
        if key.rsplit('/', 1)[-1] == 'python39.dll':
            bad_layout.add(key)
        if (top in runtimes and re.fullmatch(r'python\d+\.dll', rest)
                and rest not in ('python3.dll', runtimes[top])):
            bad_layout.add(key)

    found = set()
    mismatched, retired, conflicts, extra, ignored = [], [], [], [], []
    forbidden = []
    cache_count = 0
    pending = [(root, '')]
    while pending:
        directory, prefix = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                path = Path(entry.path)
                rel = prefix + entry.name
                key = _key(rel)
                if key in FORBIDDEN:
                    forbidden.append(rel)
                    continue
                info = entry.stat(follow_symlinks=False)
                if _linked(info):
                    conflicts.append(rel)
                    continue
                top = key.split('/')[0]
                runtime = top == 'runtime' or top.startswith('runtime-')
                if stat.S_ISDIR(info.st_mode):
                    if runtime and top not in runtimes:
                        bad_layout.add(top)
                    if key.endswith(('.dist-info', '.egg-info')) and key not in folders_for_payload:
                        extra.append(rel)
                    if runtime or key in folders or top in ('tools', 'infer', 'rvc_ui_layout_prototype', 'configs'):
                        pending.append((path, rel + '/'))
                    continue
                if not stat.S_ISREG(info.st_mode) or key in found:
                    conflicts.append(rel)
                    continue
                found.add(key)
                if key in expected:
                    row = expected[key]
                    if (info.st_size != row.get('size', info.st_size) or
                            _digest(path) != row['sha256'].lower()):
                        mismatched.append(rel)
                elif '/__pycache__/' in key and key.endswith('.pyc'):
                    cache_count += 1
                elif _user_data(key):
                    ignored.append(rel)
                elif key in old:
                    row = old[key]
                    unchanged = info.st_size == row['size'] and _digest(path) == row['sha256'].lower()
                    (retired if unchanged else conflicts).append(rel)
                elif key == 'uninstall.exe' or re.fullmatch(r'unins[0-9]{3}\.exe', key):
                    # Generated next to the payload by Inno. Verify signatures separately.
                    continue
                elif runtime or key.endswith(('.dll', '.pyd', '.py', '.pyw', '.egg-info', '.pyc',
                                              '.exe', '.ps1', '.bat', '.cmd', '.com', '.vbs', '.msi')):
                    extra.append(rel)

    missing = [expected[key]['path'] for key in expected.keys() - found]
    failures = sorted(set(missing + mismatched + retired + conflicts + extra + forbidden) | bad_layout)
    return dict(files=len(manifest), bytes=sum(row['size'] for row in manifest),
                layout=layout, failures=failures, missing=sorted(missing), mismatched=sorted(mismatched),
                preserved_existing_files=[row['path'].replace('\\', '/') for row in fixtures.values()],
                unverified_user_data=sorted(ignored), generated_cache_files=cache_count,
                retired_matching_previous=sorted(retired), review_required=sorted(conflicts),
                unexpected_files=sorted(extra), invalid_layout=sorted(bad_layout), forbidden=sorted(forbidden))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('report', type=Path)
    parser.add_argument('fixture', type=Path)
    parser.add_argument('--previous-manifest', type=Path)
    parser.add_argument('--layout', choices=LAYOUTS, default='unified')
    args = parser.parse_args(argv)
    if (args.report.resolve().is_relative_to(args.root.resolve()) or
            args.report.resolve() in {p.resolve() for p in (args.manifest, args.fixture, args.previous_manifest) if p}
            or (args.report.exists() and (args.report.stat().st_nlink > 1 or _linked(args.report.lstat())))):
        parser.error('Use an independent report file outside the installation')

    def read(path):
        return json.loads(path.read_text(encoding='utf-8-sig'))

    report = verify(args.root, read(args.manifest), read(args.fixture), layout=args.layout,
                    previous=read(args.previous_manifest) if args.previous_manifest else None)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    if report['failures']:
        parser.exit(1, f"Installation check failed for {len(report['failures'])} paths. See {args.report}\n")
    print('Verified installed files:', report['files'])


if __name__ == '__main__':
    main()
