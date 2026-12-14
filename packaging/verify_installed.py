"""Verify every installed file against the build manifest and no private defaults."""
import hashlib
import json
from pathlib import Path
import sys

root, manifest_path, report_path, fixture_path = map(Path, sys.argv[1:])
manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
preserved = {key.replace('\\', '/'): value for key, value in json.loads(fixture_path.read_text(encoding='utf-8-sig')).items()}
failures = []
for entry in manifest:
    path = root / entry['path']
    if not path.is_file() or (entry['path'] not in preserved and path.stat().st_size != entry['size']):
        failures.append(entry['path'])
        continue
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    if digest.hexdigest() != preserved.get(entry['path'], entry['sha256']):
        failures.append(entry['path'])
for forbidden in ('rvc_ui_layout_prototype/presets.json', 'rvc_ui_layout_prototype/ui_state.json',
                  'tests', 'docs/measurements', '.git', 'audio-setup-pending'):
    if (root / forbidden).exists():
        failures.append(forbidden)
report_path.write_text(json.dumps(dict(files=len(manifest), failures=failures,
                      preserved_existing_files=list(preserved),
                      bytes=sum(item['size'] for item in manifest)), indent=2), encoding='utf-8')
assert not failures, failures
print('Verified installed files:', len(manifest))
