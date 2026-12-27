"""Offline readback of one automatic EXE, both bound manifests and all release parts.

No installer code is executed. This checks the actual bytes, not just pair.json.
Artifact checks alone do not establish that an installation or a release is safe.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
PACKAGE = HERE.parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


api = load('join_setup', HERE / 'join_setup.py')
safe = load('verify_source_archive', PACKAGE / 'verify_source_archive.py').safe
check = api.check
LANGUAGES = ('en_US', 'ko_KR', 'ja_JP', 'zh_CN', 'zh_TW', 'es_ES', 'pt_BR', 'ru_RU', 'fr_FR', 'de_DE')
PRIVATE = {'.env', 'rvc-build.json', 'blackwhalervc-dev.exe', 'presets.json', 'ui_state.json',
           'compute.json', 'chatterbox_options.json', 'settings-restore-journal.json',
           'whale-curve-source.txt'}
FORBIDDEN = ('tests/', '.git/', 'before/', 'profiles/', 'recordings/', 'docs/measurements/',
             'assets/weights/', 'assets/indices/', 'records/')


def unique(pairs):
    out = {}
    for k, v in pairs:
        check(k not in out, 'Duplicate JSON key: ' + k)
        out[k] = v
    return out


def read_json(path):
    return json.loads(api.local(path).read_bytes(), object_pairs_hook=unique)


def regular(path):
    path = path.absolute()
    check(path.resolve(strict=True) == path, f'Redirected file: {path}')
    return api.local(path)


def folder(path):
    path = path.absolute()
    check(path.is_dir() and path.resolve(strict=True) == path, f'Expected a local directory: {path}')
    return path


def check_paths(index):
    for path in index:
        name = safe(path).rsplit('/', 1)[-1]
        check(not path.startswith(FORBIDDEN) and (path == '.env' or name not in PRIVATE)
              and not name.endswith(('.pfx', '.key', '.dmp', '.log', '.bak')),
              'Private file in manifest: ' + path)
    for item in ('.env', 'blackwhalervc.exe', 'start.exe', 'runtime/python.exe', 'runtime/python314.dll',
                 'license', 'copyright-notice.txt', 'rvc_ui_layout_prototype/samples/samples.json',
                 *(f'i18n/locale/{key.lower()}.json' for key in LANGUAGES)):
        check(item in index and index[item][0] > 0, 'Missing payload file: ' + item)


def check_resources(work, variant, index):
    inner = work / variant
    for name in api.SHARED + api.SELECTED:
        outer = work / (name if name in api.SHARED else variant + '.' + name)
        check(api.digest(inner / name) == api.digest(outer), 'Different outer resource: ' + name)
    for name, destination in (
            ('character.png', 'rvc_ui_layout_prototype/app_icon.png'),
            ('app.ico', 'rvc_ui_layout_prototype/app_icon_outlined.ico'),
            ('audio_setup_messages.json', 'tools/audio_setup_messages.json')):
        check(index[destination][1] == api.digest(inner / name), 'Payload resource mismatch: ' + name)
    prefix = 'vendor/vb-cable/'
    expected = {k[len(prefix):]: h for k, (_, h) in index.items() if k.startswith(prefix)}
    drivers = read_json(inner / 'vendor-files.json')
    actual = {safe(k.replace('\\', '/')).casefold(): h.lower() for k, h in drivers.items()}
    check(len(drivers) == len(actual) and actual == expected, 'Different VB-CABLE inventory')
    check(api.digest(inner / 'license.txt') == api.digest(PACKAGE / 'COPYRIGHT-NOTICE.txt'),
          'Different installer notice')


def check_constants(work, variant, facts):
    for name, value in facts.items():
        text = (work / (variant + '.' + name)).read_text('ascii')
        check(text == str(value), f'Different outer constant: {variant}.{name}')


def check_pair(pair, records):
    check(pair == records, 'Pair record differs from installer metadata')
    check(records['cpu']['facts']['SliceHash'] != records['cuda']['facts']['SliceHash'],
          'Duplicate slices')


def check_assets(assets, names):
    parts = {p.name for p in assets.iterdir() if p.name.casefold().endswith('.part')}
    check(parts == names, 'Missing or unexpected .part files in release assets')


def verify_stage(stage, index):
    """Match every regular staged file, including extras, to the bound manifest."""
    pending = set(index)
    base = folder(stage)
    stack = [base]
    while stack:
        here = stack.pop()
        with os.scandir(here) as entries:
            for entry in entries:
                path = Path(entry.path)
                info = entry.stat(follow_symlinks=False)
                name = path.relative_to(base).as_posix().casefold()
                check(not entry.is_symlink() and not getattr(info, 'st_file_attributes', 0) & 0x400,
                      'Unexpected link in stage: ' + name)
                if entry.is_dir(follow_symlinks=False):
                    stack.append(path)
                    continue
                check(entry.is_file(follow_symlinks=False) and name in pending,
                      'Unexpected staged file: ' + name)
                size, expected = index[name]
                check(info.st_size == size and api.digest(path) == expected, 'Stale staged file: ' + name)
                pending.remove(name)
    check(not pending, 'Missing staged files: ' + repr(sorted(pending)[:3]))


def inspect(args, work):
    check(bool(args.cpu_stage) == bool(args.cuda_stage), 'Both stage paths are required')
    setup = regular(args.installer)
    check(re.fullmatch(r'[A-Za-z0-9-]+/[A-Za-z0-9_.-]+', args.repo) and '..' not in args.repo,
          'Invalid repository')
    check(api.SHA.fullmatch(args.sha256.lower()) and 0 < setup.stat().st_size <= 256 * 1024**2,
          'Invalid outer setup size or digest')
    approved = read_json(regular(args.pair))
    assets = folder(args.assets)
    outer = work / 'setup.bin'
    shutil.copyfile(setup, outer)
    check(api.digest(outer) == args.sha256.lower(), 'Outer setup checksum mismatch')
    source = PACKAGE.parent / 'source'
    if not source.is_dir():
        source = PACKAGE.parent
    sdk = read_json(source / 'licenses/nvidia/components.json')
    reader = work / 'ReadFacts.exe'
    env = dict(os.environ, TEMP=str(work), TMP=str(work))
    subprocess.run([api.compiler(), '/nologo', '/platform:x64', '/codepage:65001',
                    f'/out:{reader}', HERE / 'ReadFacts.cs'], env=env, check=True, timeout=90)
    subprocess.run([reader, outer, work, '--automatic'], env=env, check=True, timeout=90)
    check((work / 'version').read_text('ascii') == '4.0.0.0', 'Wrong automatic setup version')
    manifests, records, details, parts = {}, {}, {}, set()
    for variant in api.VARIANTS:
        inner = work / variant
        inner.mkdir()
        shutil.copyfile(work / (variant + '.image'), inner / 'image')
        subprocess.run([reader, inner / 'image', inner], env=env, check=True, timeout=90)
        check((inner / 'pair-mode.txt').read_bytes() == b'upgrade-4.0', 'Missing upgrade mode')
        data = regular(getattr(args, variant + '_manifest')).read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        check((inner / 'payload-manifest.sha256').read_text('ascii') == digest.upper(),
              'Manifest binding mismatch: ' + variant)
        index = api.inventory(json.loads(data, object_pairs_hook=unique), variant, sdk)
        check_paths(index)
        manifests[variant] = index
        check_resources(work, variant, index)
        catalog = read_json(inner / 'download.json')
        facts, tag = api.inspect_payload(inner, index, assets, args.repo)
        check_constants(work, variant, facts)
        records[variant] = dict(repo=args.repo, tag=tag, facts=facts, manifest_sha256=digest)
        rows = catalog['packages'][0]['files'][0]['parts']
        parts.update(item['url'].rsplit('/', 1)[-1] for item in rows)
        details[variant] = dict(records[variant], files=len(index), parts=len(rows),
                                engine_sha256=(inner / 'engine.sha256').read_text('ascii').lower())
    api.compare_pairs(manifests['cpu'], manifests['cuda'])
    check_pair(approved, records)
    check_assets(assets, parts)
    if args.cpu_stage:
        for key in api.VARIANTS:
            verify_stage(getattr(args, key + '_stage'), manifests[key])
    check(api.digest(setup) == args.sha256.lower(), 'Installer changed while reading')
    return dict(scope='automatic-artifacts', version='4.0', sha256=args.sha256.lower(),
                bytes=outer.stat().st_size, variants=details, unique_parts=len(parts),
                languages=LANGUAGES, signature_checked=False, installer_executed=False,
                staged_files_checked=bool(args.cpu_stage), release_verified=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ('installer', 'pair', 'cpu-manifest', 'cuda-manifest', 'assets', 'scratch'):
        parser.add_argument('--' + flag, required=True, type=Path)
    for key in api.VARIANTS:
        parser.add_argument('--' + key + '-stage', type=Path)
    parser.add_argument('--repo', required=True)
    parser.add_argument('--sha256', required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=folder(args.scratch), prefix='verify-auto-') as temp:
        report = inspect(args, Path(temp))
    print(json.dumps(report, sort_keys=True))


if __name__ == '__main__':
    main()
