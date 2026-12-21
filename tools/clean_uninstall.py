"""Remove app-owned state on explicit clean uninstall; preserve models/media/links."""
import argparse
from collections import Counter
from contextlib import ExitStack
import hashlib
import json
import importlib.util
import os
from pathlib import Path
import re
import sys

DATA_NAME = 'NewRVCv2 Realtime Client'
PROFILE_FILES = {
    'ui_state.json', 'presets.json', 'settings-restore-journal.json',
    'compute.json', 'compute.json.tmp', 'compute-start.json', 'chatterbox_options.json',
    'audio-defaults-before-install.json', 'audio-setup-pending',
}
PROFILE_TEMP = re.compile(r'\.(?:ui_state|presets|settings-restore-journal)\.json\.[a-f0-9]{32}\.tmp')
PROFILE_LOCK = re.compile(r'(?:NewRVCv2-[0-9a-f]{24}|Blackwhale-audio-setup)\.lock')
LOG_FILES = {
    'realtime_backend.log', 'startup_diagnostics.log', 'audio-setup.json',
    'installer-preferences.json', 'installer-audio-errors.log', 'installer-helper-errors.log',
    'realtime_backend.log.1', 'realtime_backend.log.2', 'realtime_backend.log.3',
    'startup_diagnostics.log.1', 'startup_diagnostics.log.2',
}
LOG_NAME = re.compile(r'installer-[0-9]{8}-[0-9]{6}\.log|audio-(?:admin|failure)-[0-9a-f]{32}(?:\.result)?\.json')
HISTORY = r'[0-9]{8}T[0-9]{12}Z-[0-9a-f]{8}'
BACKUP = re.compile(r'(?:' + HISTORY + r'|cable-names-[0-9]{8}-[0-9]{6}-[0-9a-f]{8}|before-install-language-[0-9a-f]{32})\.json')
DELETED_BACKUP = re.compile(HISTORY + r'-[0-9a-f]{8}\.json')
RECOVERY_DIR = re.compile(r'recovery-[0-9]{8}-[0-9]{6}-[0-9a-f]{8}')
RECOVERY_FILE = re.compile(r'(?:manifest|previous-journal|[0-9]+-(?:presets|ui_state|settings-restore-journal))\.json')
CONFIG_FILES = ('config.json', 'v1/32k.json', 'v1/40k.json', 'v1/48k.json', 'v2/32k.json', 'v2/48k.json')


def linked(path):
    info = path.lstat()
    return path.is_symlink() or bool(getattr(info, 'st_file_attributes', 0) & 0x400)


def current_user_matches(root, data):
    """Require the per-user install pointer and the calling user's profile to agree."""
    marker = root / 'user-data-location.txt'
    local = os.environ.get('LOCALAPPDATA')
    if not local or not Path(local).is_absolute() or data != Path(local) / DATA_NAME:
        return False
    if not marker.is_file() or linked(marker) or marker.stat().st_size > 32768:
        return False
    return Path(marker.read_text(encoding='utf-8-sig').strip()) == data


def remove_owned_tree(path, owns_file, owns_directory=None):
    if not path.is_dir() or linked(path):
        return
    for child in path.iterdir():
        if linked(child):
            continue
        if child.is_dir():
            if owns_directory is not None and owns_directory(child):
                remove_owned_tree(child, owns_file, owns_directory)
        elif child.is_file() and owns_file(child):
            child.unlink()
    if not any(path.iterdir()):
        path.rmdir()


def _unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('Duplicate graph metadata')
    return result


def verified_graph(bucket, marker, digests):
    """Return files only for a published generation with an intact inventory."""
    if (linked(marker) or not marker.is_file() or marker.stat().st_size > 65536
            or marker.stat().st_nlink != 1):
        return None
    metadata = [(marker, marker.stat())]
    record = json.loads(marker.read_text(encoding='utf-8'), object_pairs_hook=_unique_keys)
    if (not isinstance(record, dict) or set(record) - {'generation', 'sha256', 'identity', 'weight_layout'}
            or type(record.get('weight_layout', 1)) is not int or record.get('weight_layout', 1) != 1):
        return None
    generation, identity = record.get('generation'), record.get('identity')
    if (not isinstance(generation, str) or not re.fullmatch(r'[0-9a-f]{32}', generation)
            or marker.name not in ('current.json', generation + '.json')
            or not isinstance(identity, dict) or identity.get('schema') != 2):
        return None
    # Keep this script standalone: the uninstaller may not have an importable app.
    # The key and two file layouts match infer.modules.onnx.artifact_cache.prepare.
    key = hashlib.sha256(json.dumps(identity, sort_keys=True, allow_nan=False).encode()).hexdigest()
    if key != bucket.name:
        return None
    graph = identity.get('graph')
    if graph == 'hubert-v1-v2':
        files = ('encoder.onnx', 'encoder.onnx.data')
    elif graph in ('synth-v2-f0-file', 'synth-v2-f0-realtime'):
        files = ('synth.onnx', 'synth.onnx.data')
    else:
        return None
    folder = bucket / generation
    hashes = record.get('sha256')
    if (not isinstance(hashes, dict) or set(hashes) != set(files)
            or linked(folder) or not folder.is_dir()):
        return None
    graphs = []
    for name in files:
        path = folder / name
        if linked(path) or not path.is_file() or not path.stat().st_size:
            return None
        info = path.lstat()
        if not info.st_ino or (name == files[0] and info.st_nlink != 1):
            return None
        graphs.append((path, info))
        fingerprint = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
        if fingerprint not in digests:
            with path.open('rb') as stream:
                if not os.path.samestat(info, os.fstat(stream.fileno())):
                    return None
                digests[fingerprint] = hashlib.file_digest(stream, 'sha256').hexdigest()
        if digests[fingerprint] != hashes[name]:
            return None
    return graphs + metadata


def unchanged(path, before, links=1):
    current = path.lstat()
    return (not linked(path) and os.path.samestat(before, current) and current.st_nlink == links
            and before.st_size == current.st_size and before.st_mtime_ns == current.st_mtime_ns)


def remove_verified_graphs(root):
    # One folder may have both markers after publication was interrupted.
    # Count the physical links once per path, including across cache buckets.
    groups = {}
    locks = {}
    digests = {}
    for bucket in root.iterdir():
        if not re.fullmatch(r'[0-9a-f]{64}', bucket.name) or linked(bucket) or not bucket.is_dir():
            continue
        lock = bucket / 'prepare.lock'
        if (not lock.is_file() or linked(lock) or lock.stat().st_size
                or lock.stat().st_nlink != 1):
            continue
        lock_stat = lock.stat()
        for marker in bucket.iterdir():
            if marker.name != 'current.json' and not re.fullmatch(r'[0-9a-f]{32}\.json', marker.name):
                continue
            try:
                group = verified_graph(bucket, marker, digests)
            except (OSError, ValueError, RecursionError):
                continue  # A missing or unreadable record never establishes ownership.
            if group:
                generation = group[0][0].parent
                groups.setdefault(generation, {}).update(group)
                locks[lock] = lock_stat
    counts = Counter((st.st_dev, st.st_ino) for group in groups.values() for st in group.values())
    remaining = counts.copy()
    for generation, group in groups.items():
        if any(st.st_nlink != counts[st.st_dev, st.st_ino] for st in group.values()):
            continue
        if any(linked(folder) for folder in (root, generation.parent, generation)):
            continue
        lock = generation.parent / 'prepare.lock'
        if not unchanged(lock, locks[lock]) or not all(
                unchanged(p, st, remaining[st.st_dev, st.st_ino]) for p, st in group.items()):
            continue
        for path, st in group.items():
            path.unlink()
            remaining[st.st_dev, st.st_ino] -= 1
        if not linked(generation) and not any(generation.iterdir()):
            generation.rmdir()
    for lock, before in locks.items():
        bucket = lock.parent
        if (not linked(bucket) and unchanged(lock, before)
                and all(p == lock for p in bucket.iterdir())):
            lock.unlink()
            bucket.rmdir()


def remove_graph_cache(root):
    """Skip a busy cache. The lock covers verification and retirement together."""
    if not root.is_dir() or linked(root):
        return
    path = root / '.cache-use.lock'
    with ExitStack() as stack:
        try:
            # Create the lock for older caches too. Never follow an existing link.
            try:
                stream = stack.enter_context(path.open('x+b'))
            except FileExistsError:
                if linked(path) or not path.is_file():
                    return
                stream = stack.enter_context(path.open('r+b'))
            before = os.fstat(stream.fileno())
            if before.st_size or before.st_nlink != 1 or not unchanged(path, before):
                return
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return
        remove_verified_graphs(root)
    # Windows allows deleting the lock only after closing the handle. Leave
    # it in place if any data remains or a concurrent user has reopened it.
    try:
        if not linked(root) and unchanged(path, before) and all(p == path for p in root.iterdir()):
            path.unlink()
            root.rmdir()
    except (FileNotFoundError, PermissionError):
        pass


def remove_user_state(data):
    cache = data / 'cache'
    tts = cache / 'tts' / 'cache'
    numba, tts_numba = cache / 'numba', tts / 'numba'
    # Other TTS libraries can keep models or dictionaries here. Only prune
    # their named empty roots, never guess ownership from file extensions.
    tts_dirs = {tts.parent, tts, tts / 'huggingface', tts / 'huggingface' / 'hub',
                tts / 'torch', tts / 'nltk_data', tts / 'pkuseg'}
    graphs = cache / 'winml'
    logs = data / 'logs'
    backups = data / 'backups'

    def owns_directory(path):
        if path.parent == data:
            return path in (cache, logs, backups) or RECOVERY_DIR.fullmatch(path.name)
        return (path in tts_dirs or path == backups / 'deleted'
                or path.is_relative_to(numba) or path.is_relative_to(tts_numba))

    def owns_file(path):
        parent, name = path.parent, path.name
        if parent == data:
            return name in PROFILE_FILES or PROFILE_TEMP.fullmatch(name)
        if parent == logs:
            return name in LOG_FILES or LOG_NAME.fullmatch(name)
        if parent == backups:
            return BACKUP.fullmatch(name)
        if parent == backups / 'deleted':
            return DELETED_BACKUP.fullmatch(name)
        if parent.parent == data and RECOVERY_DIR.fullmatch(parent.name):
            return RECOVERY_FILE.fullmatch(name)
        if tts_numba in path.parents:
            # Numba's module.function-<line>.py<abi>.{nbi,N.nbc} cache files.
            return (re.fullmatch(r'.+\..+-[0-9]+\.py3[0-9]+[a-z]*\.(?:nbi|[0-9]+\.nbc)', name)
                    and path.stat().st_nlink == 1)
        return numba in path.parents and path.suffix.lower() in {'.nbi', '.nbc'}

    if all(folder.is_dir() and not linked(folder) for folder in (data, cache, graphs)):
        remove_graph_cache(graphs)
    remove_owned_tree(data, owns_file, owns_directory)


def owned_bytecode(path):
    tag = re.escape(sys.implementation.cache_tag)
    match = re.fullmatch(r'(.+)\.' + tag + r'(?:\.opt-[12])?\.pyc', path.name)
    if not match:
        return False
    source = path.parent.parent / (match[1] + '.py')
    if not source.is_file() or linked(source) or path.stat().st_size < 16:
        return False
    with path.open('rb') as stream:
        return stream.read(4) == importlib.util.MAGIC_NUMBER


def clean(root, data):
    root, data = Path(root).absolute(), Path(data).absolute()
    if not (root/'tools/clean_uninstall.py').is_file() or (root/'rvc-build.json').exists():
        raise ValueError('Not an RVC installation')
    if data.name != DATA_NAME:
        raise ValueError('Unexpected user-data folder')
    for folder in (root, data):
        for item in (folder, *folder.parents):
            if item.exists() and linked(item):
                raise ValueError('Refusing linked cleanup path: '+str(item))
    if data.exists():
        from PySide6.QtCore import QLockFile
        locks = []
        try:
            for path in data.glob('*.lock'):
                if not PROFILE_LOCK.fullmatch(path.name) or linked(path):
                    continue
                lock = QLockFile(str(path))
                lock.setStaleLockTime(0)
                if not lock.tryLock(0):
                    raise RuntimeError('Close all RVC clients before clean uninstall')
                locks.append(lock)
            remove_user_state(data)
        finally:
            for lock in locks:
                lock.unlock()
        if data.is_dir() and not any(data.iterdir()):
            data.rmdir()
    for relative in ('.env','audio-setup-pending','audio-defaults-before-install.json'):
        p = root / relative
        if p.is_file() and not linked(p):
            p.unlink()
    configs = root / 'configs'
    if configs.is_dir() and not linked(configs):
        for base in (configs, configs / 'inuse'):
            if not base.is_dir() or linked(base):
                continue
            for name in CONFIG_FILES:
                path = base / name
                if (path.parent.is_dir() and not linked(path.parent)
                        and path.is_file() and not linked(path)):
                    path.unlink()
    # Existing caches from older launchers only. Do not descend into user folders.
    for section in ('configs', 'infer', 'tools', 'rvc_ui_layout_prototype', 'i18n', 'runtime'):
        base = root / section
        if not base.is_dir() or linked(base):
            continue
        for directory, dirs, _ in os.walk(base, followlinks=False):
            dirs[:] = [d for d in dirs if not linked(Path(directory) / d)]
            if '__pycache__' in dirs:
                remove_owned_tree(Path(directory) / '__pycache__', owned_bytecode)
                dirs.remove('__pycache__')


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--root', required=True, type=Path)
    p.add_argument('--data', required=True, type=Path)
    a = p.parse_args()
    if (a.root != Path(__file__).absolute().parent.parent
            or not current_user_matches(a.root, a.data)):
        p.error('Cannot verify the invoking user and the per-user installation')
    clean(a.root, a.data)
