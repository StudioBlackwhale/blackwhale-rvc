import hashlib
import importlib.metadata
import json
from pathlib import Path
import sys

def runtime_packages(root):
    """Inventory both staged runtimes, not the interpreter running this script."""
    packages = []
    for runtime in ('runtime', 'runtime-dml'):
        site = Path(root) / runtime / 'Lib' / 'site-packages'
        if not site.is_dir():
            raise RuntimeError('Required payload runtime is missing: ' + str(site))
        for distribution in importlib.metadata.distributions(path=[str(site)]):
            packages.append(dict(runtime=runtime, name=distribution.metadata.get('Name'),
                                 version=distribution.version, license=distribution.metadata.get('License'),
                                 home_page=distribution.metadata.get('Home-page')))
    return sorted(packages, key=lambda item: (item['runtime'], (item['name'] or '').lower()))


def main(root, output):
    root, output = Path(root).resolve(), Path(output).resolve()
    packages = runtime_packages(root)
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
    output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print('Payload files:', len(manifest), 'bytes:', sum(item['size'] for item in manifest))


if __name__ == '__main__':
    main(*sys.argv[1:])
