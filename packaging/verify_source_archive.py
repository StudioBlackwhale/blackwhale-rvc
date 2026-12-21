"""Verify the distributed program sources against a release stage without executing them."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import re
import stat
import zipfile

NAME = 'Blackwhale-RVC-4.0-App-sources.zip'
SOURCE = ('configs/', 'i18n/', 'infer/', 'rvc_ui_layout_prototype/', 'tools/', 'licenses/')
CODE = ('.py', '.pyw', '.ps1', '.cs', '.iss', '.pyi', '.sh', '.cmd', '.bat')


def digest(b):
    return hashlib.sha256(b).hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def safe(k):
    parts = k.split('/')
    require(not re.search(r'[:\\\x00-\x1f?"<>|*]', k) and
            all(part not in ('', '.', '..') and not part.endswith(('.', ' ')) and
                not re.fullmatch(r'(?i)(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?', part)
                for part in parts), f'Invalid relative name {k!r}')
    return k


def regular(root, k):
    path = root / safe(k)
    require(path.resolve(strict=True) == path and path.is_file(), f'Unsafe path {k}')
    for p in (path, *path.parents):
        if p == root:
            break
        require(not (getattr(p.lstat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT), f'Unexpected link {k}')
    return path


def staged_files(source):
    """List application code copied by the production scripts. Payload data are separate."""
    program = source['build_package.ps1'].decode('utf-8-sig')
    matched = re.findall(r'foreach\s*\(\$name\s+in\s+@\(([^)]+)\)\)\s*\{\s*Copy-Item[^\r\n]*\$source\\tools\\\$name', program)
    require(len(matched) == 1, 'Cannot identify the tool list in build_package.ps1')
    names = {'tools/' + safe(x) for x in re.findall(r"'([^']+)'", matched[0])}
    require(len(names) >= 15, 'Incomplete bundled tool list')
    names.add('COPYRIGHT-NOTICE.txt')
    for k in source:
        if k.startswith(('configs/', 'i18n/', 'infer/', 'rvc_ui_layout_prototype/', 'tools/torchgate/', 'licenses/')):
            if k.startswith(('infer/modules/train/', 'infer/lib/train/')) or k.endswith('.gitignore'):
                continue
            names.add(k)
    require(names <= source.keys(), f'Missing required source files {sorted(names - source.keys())}')
    return sorted(names)


def inspect(path, stage=None, *, source=None):
    with zipfile.ZipFile(path) as z:
        names = [safe(n) for n in z.namelist()]
        require(len(names) == len(set(n.casefold() for n in names)), 'Duplicate ZIP names')
        require(z.testzip() is None, 'Archive CRC failure')
        idx = json.loads(z.read('SOURCE-MANIFEST.json'))
        require(set(names) == set(idx['files']) | {'SOURCE-MANIFEST.json'}, 'Unexpected archive entries')
        for k, h in idx['files'].items():
            require(digest(z.read(k)) == h, f'Wrong archive entry {k}')
        require(staged_files(dict.fromkeys(idx['files'], b'') | {'build_package.ps1': z.read('build_package.ps1')}) == idx['stage'], 'Stage index mismatch')
    if stage is not None or source is not None:
        require(stage is None or source is None, "Use one source or stage root at a time")
        root = Path(stage or source).resolve(strict=True)
        expected = idx['files']
        for k in idx['stage']:
            path = regular(root, k)
            require(digest(path.read_bytes()) == expected[k], f'Modified source or notice {k}')
        if source is not None:
            print('Verified release files in the application checkout', len(idx['stage']))
            return idx
        for folder in SOURCE:
            for dirname, dirs, fnames in os.walk(root / folder):
                for name in dirs:
                    p = Path(dirname) / name
                    require(not getattr(p.lstat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT and not p.is_symlink(), 'Directory link in code tree')
                for name in fnames:
                    k = (Path(dirname) / name).relative_to(root).as_posix()
                    if k.lower().endswith(CODE):
                        require(k in expected and digest(regular(root, k).read_bytes()) == expected[k], f'Unmatched installed code {k}')
        print('Verified staged program files', len(idx['stage']))
    return idx


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--archive', type=Path, required=True)
    select = p.add_mutually_exclusive_group()
    select.add_argument('--stage', type=Path, help='Distribution stage, with extra program code rejected')
    select.add_argument('--source', type=Path, help='Development source root with non-payload utilities')
    p.add_argument('--sha256', help='Expected hash from the independent release manifest')
    a = p.parse_args()
    if a.sha256:
        require(digest(a.archive.read_bytes()) == a.sha256.lower(), 'Unexpected archive digest')
    idx = inspect(a.archive, a.stage, source=a.source)
    print('Verified source archive', len(idx['files']), 'files')


if __name__ == '__main__':
    main()
