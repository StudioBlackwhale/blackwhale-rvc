"""Explicit, one-time copy into an independent development data folder.

Never runs at application startup; never moves/deletes production data.
Existing destinations/markers are refused, not overwritten.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import uuid


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def initialize(root, source, destination, cache):
    root, source, destination, cache = map(lambda p: Path(p).resolve(), (root, source, destination, cache))
    from rvc_ui_layout_prototype.app_environment import profile_from_document, MARKER, _overlaps
    marker = root / MARKER
    if marker.exists() or destination.exists():
        raise FileExistsError("Development profile/data already exists; refusing to overwrite it.")
    if not source.is_dir() or not root.is_dir():
        raise FileNotFoundError("Program or original data directory is missing.")
    document = dict(version=1, channel='development', data_root=str(destination), cache_root=str(cache))
    profile = profile_from_document(root, document)
    for a, b in ((root, destination), (root, cache), (source, destination), (source, cache), (destination, cache)):
        if _overlaps(a, b):
            raise ValueError("Program, development, cache and original settings must be separate.")
    if (source / 'settings-restore-journal.json').exists():
        raise RuntimeError("Finish the pending settings restore before copying data.")
    files = [source / name for name in ('presets.json', 'ui_state.json')]
    if not all(p.is_file() for p in files):
        raise FileNotFoundError("Both presets.json and ui_state.json are required.")
    backups = source / 'backups'
    if backups.exists():
        if backups.is_symlink() or backups.resolve().parent != source:
            raise ValueError("Linked backup directory is not supported.")
        for path in backups.rglob('*'):
            if path.is_symlink() or source not in path.resolve().parents:
                raise ValueError("Linked/outside backup data is not supported.")
            if path.is_file():
                files.append(path)
    before = {str(p.relative_to(source)): _sha(p) for p in files}
    presets = json.loads(files[0].read_text(encoding='utf-8-sig'))
    state = json.loads(files[1].read_text(encoding='utf-8-sig'))
    if not isinstance(presets, list) or not all(isinstance(p, dict) for p in presets) or not isinstance(state, dict):
        raise ValueError("Invalid source settings; no defaults will replace them.")
    state = copy.deepcopy(state)
    prefs = state.setdefault('program', {})
    if not isinstance(prefs, dict):
        raise ValueError("Invalid source program preferences.")
    prefs.update(auto_start=False, preload=False, hotkeys_enabled=False)
    state['converting'] = False
    # Absolute external model references remain shared read-only, not duplicated.
    keys = {'model_path', 'index_path', 'icon_path', 'adaptive_f0_user_profile', 'adaptive_f0_target_profile'}
    def absolute_paths(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in keys and isinstance(item, str) and item and not Path(item).is_absolute():
                    value[key] = str((root / item).resolve())
                else:
                    absolute_paths(item)
        elif isinstance(value, list):
            for item in value:
                absolute_paths(item)
    absolute_paths(presets)
    absolute_paths(state)
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = destination.with_name(destination.name + '.initializing-' + uuid.uuid4().hex)
    staging.mkdir()
    for path in files:
        target = staging / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        if _sha(target) != before[str(path.relative_to(source))]:
            raise RuntimeError("Copy verification failed: " + str(path))
    for name, value in (('presets.json', presets), ('ui_state.json', state)):
        (staging / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    if any(_sha(path) != before[str(path.relative_to(source))] for path in files):
        raise RuntimeError("Source changed during migration; stop the running client first.")
    # Preflight caches before enabling the development installation.
    profile.configure_cache()
    staging.rename(destination)
    with marker.open('x', encoding='utf-8') as handle:
        json.dump(document, handle, indent=2, ensure_ascii=False)
        handle.write('\n')
    return dict(source=str(source), destination=str(destination), cache=str(cache),
                source_files=before, models=len(presets), copied_backup_files=max(0, len(files)-2),
                disabled_development_preferences=['auto_start', 'preload', 'hotkeys_enabled'])
