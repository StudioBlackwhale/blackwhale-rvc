"""Strict release-sample checks, independent of Qt and model inference."""
import hashlib
import json
from pathlib import Path


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def _child(base, name):
    if (not isinstance(name, str) or not name or name in ('.', '..')
            or '/' in name or '\\' in name or ':' in name):
        raise ValueError('Invalid bundled sample path: %r' % name)
    path = (base / name).resolve()
    if path.parent != base.resolve():
        raise ValueError('Bundled sample escapes its directory: %s' % path)
    return path


def verify_bundled_presets(root, presets):
    """Require every declared sample, its exact bytes, and no personal presets.

    Do not derive expectations from load_samples(): it silently skips missing
    files, which could let an incomplete release pass with an empty list.
    """
    root = Path(root).resolve()
    directory = root / 'rvc_ui_layout_prototype' / 'samples'
    manifest = directory / 'samples.json'
    document = json.loads(manifest.read_text(encoding='utf-8-sig'))
    if (not isinstance(document, dict) or document.get('version') != 1
            or not isinstance(document.get('samples'), list) or not document['samples']):
        raise ValueError('Release sample manifest is missing or empty')
    expected, hashes = {}, {manifest.relative_to(root).as_posix(): sha256(manifest)}
    for item in document['samples']:
        if not isinstance(item, dict):
            raise ValueError('Invalid sample entry')
        identifier = item.get('id')
        _child(directory, identifier)
        if identifier in expected:
            raise ValueError('Duplicate sample ID: %s' % identifier)
        folder = _child(directory, item.get('folder'))
        model = _child(folder, item.get('model'))
        digest = sha256(model)
        if digest != str(item.get('sha256', '')).lower():
            raise ValueError('Sample model checksum mismatch: %s' % identifier)
        hashes[model.relative_to(root).as_posix()] = digest
        icon = _child(folder, item['icon']) if item.get('icon') else None
        if icon is not None:
            hashes[icon.relative_to(root).as_posix()] = sha256(icon)
        expected[identifier] = (model, icon)
    if not isinstance(presets, list) or len(presets) != len(expected):
        raise ValueError('Expected only bundled sample presets, once each')
    seen, preset_ids = set(), set()
    for preset in presets:
        if not isinstance(preset, dict):
            raise ValueError('Invalid preset')
        identifier, preset_id = preset.get('bundled'), preset.get('id')
        if identifier not in expected or identifier in seen:
            raise ValueError('Personal, duplicate or unexpected sample preset')
        if not isinstance(preset_id, str) or not preset_id or preset_id in preset_ids:
            raise ValueError('Missing or duplicate preset ID')
        seen.add(identifier)
        preset_ids.add(preset_id)
        model, icon = expected[identifier]
        if Path(preset.get('model_path', '')).resolve() != model:
            raise ValueError('Sample preset points to a different model')
        if icon is not None and Path(preset.get('icon_path', '')).resolve() != icon:
            raise ValueError('Sample preset points to a different icon')
        if preset.get('index_path') or preset.get('hotkey'):
            raise ValueError('Fresh sample unexpectedly has a personal index/hotkey')
    return dict(sample_models_verified=True, sample_ids=sorted(seen), checked_files=hashes)
