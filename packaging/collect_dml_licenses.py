"""Copy the exact notices shipped in the installed wheels; never substitute guessed licenses."""
import hashlib
import importlib.metadata
import json
from pathlib import Path
import shutil
import sys


def collect(root):
    root = Path(root).resolve()
    site = root / 'runtime-dml/Lib/site-packages'
    destination = root / 'licenses/directml-runtime'
    records = []
    packages = ('torch', 'torchaudio', 'torchvision', 'torch-directml', 'onnxruntime-directml')
    distributions = {d.metadata.get('Name', '').lower().replace('_', '-'): d
                     for d in importlib.metadata.distributions(path=[str(site)])}
    for name in packages:
        distribution = distributions.get(name)
        if distribution is None:
            raise RuntimeError('Required package is missing: ' + name)
        notices = [p for p in distribution.files or []
                   if any(word in p.name.lower() for word in ('license', 'notice', 'copying'))]
        if not notices:
            raise RuntimeError('Missing wheel license/notice files: ' + name)
        for item in notices:
            source = Path(distribution.locate_file(item)).resolve()
            relative = source.relative_to(site.resolve())
            target = destination / name / relative
            if not source.is_file():
                raise RuntimeError('Missing notice: ' + str(source))
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(str(source), str(target))
            records.append(dict(package=name, version=distribution.version,
                                path=target.relative_to(root).as_posix(),
                                sha256=hashlib.sha256(source.read_bytes()).hexdigest()))
    destination.mkdir(parents=True, exist_ok=True)
    (destination / 'index.json').write_text(json.dumps(records, indent=2), encoding='utf-8')
    print('DirectML wheel notices:', len(records))
    return records


if __name__ == '__main__':
    collect(sys.argv[1])
