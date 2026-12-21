"""Offline legacy client to 4.0 payload migration for a stopped Windows client.

Use trusted manifests and a Python host from outside the installation. Run
prepare before Inno copies files and commit before starting the client. On
failure, wait for Inno's own rollback to finish before invoking rollback.
Only the installer may use --registered-source after confirming the old scope
and path. It can resume a suspended rollback and retry with the same inputs.
Use recover for explicit manual review of damaged copies. With a verified
4.0 registration, resume can finish a pending commit or cleanup.
Once registration and commit succeed, cleanup retires only authenticated
old files in previous/ and inventoried CPython 3.9 caches. It keeps settings and never
modifies uninstall registration, device state or profile contents.
"""
import argparse
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
import errno
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import sys

ACTIONS = ('plan', 'prepare', 'commit', 'cleanup', 'resume', 'verify-clean', 'rollback', 'recover')
# The optional custom uninstaller is a separate Inno source, outside the
# payload manifests. Only this release's genuine 3.1.3 binary may be moved.
UNINSTALLER = 'Uninstall.exe'
LEGACY_UI = (275888, 'c30b41b12e623d1cdb0b1d45933714d3a4e15277695b864ab9765cfb37477dbb')
# Official documents sometimes survived multiple in-place updates. A journal
# can refer only to these hashes. Never derive a cleanup path from journal text.
LEGACY_DOCS = {
    '8c346a993a0ea4b55edd42d97e4f90833447e9c2655660993d04199229ac53e3': ('docs/UPSTREAM-README.md', 8914),
    '647021c0d12792c480690beab012de4a8699ae304d90533a0611ea1be53de6cb': ('docs/UPDATE-1.1.1.txt', 2009),
    '80886dac0e7a7c755bc55305fc4c96f9549b06cfc8b1d3dec7a9e45b5c32f72a': ('docs/UPDATE-1.1.2.txt', 2161),
    'd76b8f61e36bcd640e0c5f59babd75a153a44f5c30a74602c99819e9d6173560': ('docs/UPDATE-2.0.0.txt', 4787),
    '27bf9e50797362489f1c29f04a58e900e08b314e902eb3af0fe183151d7abc84': ('docs/UPDATE-3.0.0.txt', 1017),
}
RUNTIMES = {'runtime', 'runtime-dml'}
REQUIRED = {'.env', 'blackwhalervc.exe', 'runtime/python.exe'}
OLD = REQUIRED | {'runtime/python39.dll', 'runtime-dml/python39.dll', 'runtime-dml/python.exe'}
NEW = REQUIRED | {'runtime/python314.dll'}
CACHE = re.compile(r'(.+?)/__pycache__/([^/]+)\.cpython-(?:39|314)(?:\.opt-[12])?\.pyc')


def _key(name):
    rel = name.replace('\\', '/')
    if (PureWindowsPath(rel).anchor or re.search(r'[<>:"|?*\x00-\x1f]', rel)
            or any(part in ('', '.', '..') or part.endswith((' ', '.'))
                   or re.fullmatch(r'(?i:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', part)
                   for part in rel.split('/'))):
        raise ValueError(f'Unsafe relative path: {name!r}')
    return rel.lower()


def _info(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (stat.S_ISLNK(info.st_mode)
            or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode) and info.st_nlink == 1)):
        raise ValueError(f'Link or unsupported file: {path}')
    return info


def _guard(path, base):
    """Check the entire existing chain, including any junctions inside the app."""
    if not path.is_absolute() or not path.is_relative_to(base) or '..' in path.parts:
        raise ValueError(f'Outside target: {path}')
    for ancestor in reversed(path.parents):
        if ancestor.is_relative_to(base):
            info = _info(ancestor)
            if info and not stat.S_ISDIR(info.st_mode):
                raise ValueError(f'Expected directory: {ancestor}')
    return _info(path)


def _hash(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _cache_digest(path, info):
    """Only disposable bytecode produced by the 3.9 client can be retired."""
    with path.open('rb') as stream:
        header = stream.read(16)
        if (len(header) != 16 or header[:4] != b'a\r\r\n' or
                int.from_bytes(header[4:8], 'little') not in (0, 1, 3)):
            return None
        stream.seek(0)
        return info.st_size, hashlib.file_digest(stream, 'sha256').hexdigest()


def _matches(stream, expected, before):
    info = os.fstat(stream.fileno())
    size, digest = expected
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size == size
            and os.path.samestat(info, before) and
            hashlib.file_digest(stream, 'sha256').hexdigest() == digest)


if os.name == 'nt':
    import ctypes
    import msvcrt

    _kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    _kernel.CreateFileW.restype = ctypes.c_void_p

    def _delete_bound(path, expected, before):
        """Check the resolved handle, then delete that object without reopening its path."""
        name = str(path)
        extended = ('\\\\?\\UNC\\' + name[2:] if name.startswith('\\\\')
                    else '\\\\?\\' + name)
        # DELETE, GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING.
        # Do not follow a swap of the final file for a reparse point.
        raw = _kernel.CreateFileW(extended, 0x80010000, 1, None, 3, 0x00200000, None)
        if raw == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        handle = ctypes.c_void_p(raw)
        try:
            fd = msvcrt.open_osfhandle(raw, os.O_RDONLY | os.O_BINARY)
        except BaseException:
            _kernel.CloseHandle(handle)
            raise
        try:
            buffer = ctypes.create_unicode_buffer(32768)
            length = _kernel.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 0)
            if not 0 < length < len(buffer) or PureWindowsPath(buffer.value) != PureWindowsPath(extended):
                raise ValueError(f'Backup path redirected: {path}')
            # FileStreamInfo. A SHA-256 of the default stream does not cover
            # user data kept in an alternate NTFS stream. Leave either intact
            # when the filesystem cannot establish that only ::$DATA exists.
            streams = ctypes.create_string_buffer(64)
            if (not _kernel.GetFileInformationByHandleEx(handle, 7, streams, len(streams))
                    or streams.raw[:8] != b'\0\0\0\0\x0e\0\0\0'
                    or streams.raw[24:38] != '::$DATA'.encode('utf-16-le')):
                return False
            with open(fd, 'rb', closefd=False) as stream:
                if not _matches(stream, expected, before):
                    return False
                delete = ctypes.c_int(1)
                # FileDispositionInfo applies to the same locked, verified handle.
                if not _kernel.SetFileInformationByHandle(handle, 4, ctypes.byref(delete),
                                                          ctypes.sizeof(delete)):
                    raise ctypes.WinError(ctypes.get_last_error())
            return True
        finally:
            os.close(fd)
else:
    def _delete_bound(path, expected, before):
        with path.open('rb') as stream:
            if not _matches(stream, expected, before):
                return False
        if not os.path.samestat(_info(path), before):
            raise ValueError(f'Backup file changed: {path}')
        path.unlink()
        return True


def _config(key):
    return key == '.env' or key.startswith('configs/') and key.endswith('.json')


class _Manifest:
    def __init__(self, source, old, *, dual=True):
        raw = source.read_bytes()
        self.hash = hashlib.sha256(raw).hexdigest()
        self.files = {}
        self.units = {}
        self.settings = {}
        self.sizes = {}
        for row in json.loads(raw):
            key = _key(row['path'])
            if (key in self.files or type(row['size']) is not int or row['size'] < 0
                    or not re.fullmatch('[0-9a-fA-F]{64}', row['sha256'])):
                raise ValueError(f'Invalid or duplicate manifest entry: {key}')
            rel = row['path'].replace('\\', '/')
            top = key.partition('/')[0]
            if (key in RUNTIMES or top.startswith('runtime-') and top not in RUNTIMES
                    or key.split('/')[-1] in ('ui_state.json', 'compute.json', 'presets.json',
                                              'rvc-build.json', 'blackwhalervc-dev.exe')
                    or top == '.git' or key.endswith('.index')
                    or not old and (top == 'runtime-dml' or key.endswith('/python39.dll'))
                    or old and key.endswith('/python314.dll')):
                raise ValueError(f'Unexpected payload path: {key}')
            self.files[key] = (row['size'], row['sha256'].lower())
            if _config(key):
                self.settings[key] = rel
                continue
            # Python environments are indivisible. Only authenticated app files
            # move individually, never whole models, assets or configs folders.
            unit = top if top in RUNTIMES else key
            self.units[unit] = top if top in RUNTIMES else rel
            self.sizes[unit] = self.sizes.get(unit, 0) + 1
        required = (OLD if dual else REQUIRED | {'runtime/python39.dll'}) if old else NEW
        if not required.issubset(self.files) or (old and not dual and 'runtime-dml' in self.units):
            raise ValueError('Manifest does not match the required runtime layout')
        self.directory_count = 0
        folders = {key.rpartition('/')[0] for key in self.files}
        while folders:
            if folders & self.files.keys():
                raise ValueError('Manifest file is used as a directory')
            parents = {key.rpartition('/')[0] for key in folders if '/' in key}
            self.directory_count += len(folders - parents - {''})
            folders = parents

    def include_uninstaller(self, known):
        key = UNINSTALLER.lower()
        if key in self.files and self.files[key] != known:
            raise ValueError('Conflicting uninstaller manifest entry')
        self.files[key] = known
        self.units[key] = UNINSTALLER

    def check(self, unit, path, partial=False, caches=None, *, recovering_copy=False):
        if unit not in RUNTIMES:
            self.match(unit, path, _info(path))
            return
        if not path.is_dir():
            raise ValueError(f'Expected runtime directory: {path}')
        # Overlap high-latency Windows file opens while capping outstanding work.
        with ThreadPoolExecutor(max_workers=6) as pool:
            count = 0
            leaves = self._leaves(unit, path, recovering_copy and partial)
            for result in pool.map(self._runtime_file, leaves, buffersize=256):
                if isinstance(result, tuple):
                    key, digest = result
                    if caches is not None and digest:
                        caches[key] = digest
                else:
                    count += result
        if not partial and count != self.sizes[unit]:
            raise ValueError(f'Incomplete runtime: {path}')

    def _leaves(self, unit, path, recovering_copy=False):
        pending = [(unit, path)]
        while pending:
            prefix, folder = pending.pop()
            with os.scandir(folder) as entries:
                for entry in entries:
                    rel = prefix + '/' + _key(entry.name)
                    child = Path(entry.path)
                    if entry.is_dir(follow_symlinks=False):
                        if not _info(child):
                            raise ValueError(f'Runtime changed: {child}')
                        pending.append((rel, child))
                    elif (recovering_copy and re.fullmatch(r'is-[a-z0-9]{10}\.tmp', child.name.lower())
                          and any(key.rpartition('/')[0] == prefix for key in self.files)):
                        # Inno writes a temporary file next to a payload file
                        # before the final rename. A power cut can leave it
                        # behind. Keep it inside the quarantined runtime, never
                        # in the restored or installed tree. Never follow links.
                        info = _info(child)
                        if not info or not stat.S_ISREG(info.st_mode):
                            raise ValueError(f'Unexpected temporary entry: {child}')
                    else:
                        yield rel, child

    def _runtime_file(self, item):
        rel, child = item
        info = _info(child)
        if rel not in self.files:
            cache = CACHE.fullmatch(rel)
            if not info or not cache or '/'.join(cache.groups()) + '.py' not in self.files:
                raise ValueError(f'Unexpected runtime file: {child}')
            return rel, _cache_digest(child, info) if '.cpython-39.' in rel else None
        self.match(rel, child, info)
        return 1

    def match(self, key, path, info):
        size, expected = self.files[key]
        if (not info or not stat.S_ISREG(info.st_mode)
                or (size is not None and info.st_size != size) or _hash(path) != expected):
            raise ValueError(f'Missing or changed file: {path}')


def _allocation_unit(root):
    """Use the destination volume granularity, even for a minimal offline host."""
    if os.name != 'nt':
        return os.statvfs(root).f_frsize or 4096
    try:
        import ctypes
        values = [ctypes.c_uint32() for _ in range(4)]
        get_space = ctypes.windll.kernel32.GetDiskFreeSpaceW
        if get_space(ctypes.c_wchar_p(root.anchor), *(ctypes.byref(n) for n in values)):
            unit = values[0].value * values[1].value
            if unit > 0:
                return unit
    except (ImportError, OSError):
        pass
    # Conservative estimate for common NTFS volumes with no working Win32 bridge.
    return 65536


def _space(root, old, new, preserved):
    unit = _allocation_unit(root)
    saved = {_key(k) for k in preserved}
    # A custom 4.0 setup wrapper has a separately authenticated digest and
    # is outside the manifest. Allow space for it even without a size field.
    sizes = [size if size is not None else 1024 * 1024
             for k, (size, _) in new.files.items() if k not in saved]
    allocated = sum(max(1, (n + unit - 1) // unit) * unit for n in sizes)
    # Directory entries, space for a rollback tree and the snapshots/journal
    # are estimates. The installer reserves scratch/extraction space separately.
    directories = (2 * new.directory_count + old.directory_count + 8) * unit
    journal = max(1024 * 1024, 8 * unit, 4 * len(json.dumps(preserved)))
    settings = 2 * sum(max(1, ((root / name).stat().st_size + unit - 1) // unit) * unit
                       for name in preserved)
    return dict(logical_bytes=sum(sizes), allocation_unit=unit, allocated_bytes=allocated,
                directory_reserve_bytes=directories, journal_reserve_bytes=journal,
                settings_reserve_bytes=settings,
                required_bytes=allocated + directories + journal + settings,
                available_bytes=shutil.disk_usage(root).free)


def _reviewable(path, runtime):
    """Review mode may retain changed bytes, never untrusted links or junctions."""
    info = _info(path)
    if not info:
        raise ValueError(f'Path vanished during manual recovery: {path}')
    if stat.S_ISREG(info.st_mode):
        return
    if not runtime:
        raise ValueError(f'Unexpected directory in place of a program file: {path}')
    pending = [path]
    while pending:
        folder = pending.pop()
        with os.scandir(folder) as entries:
            for entry in entries:
                child = Path(entry.path)
                info = _info(child)
                if not info:
                    raise ValueError(f'Path vanished during manual recovery: {child}')
                if stat.S_ISDIR(info.st_mode):
                    pending.append(child)


def _move(src, dst, base):
    """On Windows rename is atomic within the volume and refuses replacement."""
    if not _guard(src, base) or _guard(dst, base):
        raise FileExistsError(f'Unsafe move: {src} -> {dst}')
    dst.parent.mkdir(parents=True, exist_ok=True)
    _guard(dst, base)
    os.rename(src, dst)


def _write(path, data):
    _info(path)
    tmp = path.with_suffix('.' + os.urandom(12).hex() + '.tmp')
    with tmp.open('x', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


@contextmanager
def _lock(folder):
    # The OS releases this byte lock even if the helper is terminated.
    lock = folder / 'transaction.lock'
    if not _guard(lock, folder):
        raise ValueError(f'Unknown transaction folder: {folder}')
    with lock.open('rb+') as f:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _require_empty_tree(folder):
    pending = [folder]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                path = Path(entry.path)
                info = _info(path)
                if not info or not stat.S_ISDIR(info.st_mode):
                    raise ValueError(f'Unresolved recovery data: {path}')
                pending.append(path)


class Migration:
    """The payload is the only authority for names. No paths come from the journal."""

    def __init__(self, root, previous_manifest, manifest, *, allow_removed=False,
                 uninstall_sha256=None, registered_source=False, legacy=None):
        root = Path(root)
        if (not root.is_absolute() or root.parent == root or root.resolve(strict=not allow_removed) != root
                or not _guard(root.parent, Path(root.anchor)) or not root.parent.is_dir()
                or (not _guard(root, Path(root.anchor)) and not allow_removed)
                or (root.exists() and not root.is_dir())):
            raise ValueError('Expected an absolute, non-linked installation directory')
        self.root = root
        self.allow_removed = allow_removed
        self.base = root.parent
        self.folder = root.with_name(root.name + '.upgrade-4.0')
        self.previous = self.folder / 'previous'
        self.state = self.folder / 'state.json'
        self.fixture = self.folder / 'preserved.json'
        self.cache_record = self.folder / 'bytecode.json'
        self.cache_hash = None
        self.caches = {}
        for path in (sys.executable, __file__, previous_manifest, manifest):
            real = Path(path).resolve()
            if real.is_relative_to(root) or real.is_relative_to(self.folder):
                raise ValueError('Use an independent Python, helper and trusted manifests')
        for name in ('rvc-build.json', 'BlackwhaleRVC-Dev.exe', '.git'):
            if _info(root / name):
                raise ValueError('A development checkout is not an upgrade target')
        self.dual = legacy is None or legacy['dual']
        self.legacy_ui = LEGACY_UI if legacy is None else legacy['uninstaller']
        self.old = _Manifest(Path(previous_manifest), True, dual=self.dual)
        self.new = _Manifest(Path(manifest), False)
        self.identity = {'root': str(root), 'old': self.old.hash, 'new': self.new.hash}
        self.settings = self.old.settings | self.new.settings
        self.registered_source = registered_source
        self.uninstall_sha256 = uninstall_sha256
        if uninstall_sha256 is not None:
            if not re.fullmatch('[0-9a-fA-F]{64}', uninstall_sha256):
                raise ValueError('Invalid 4.0 uninstaller digest')
            self.uninstall_sha256 = uninstall_sha256.lower()
            self.new.include_uninstaller((None, self.uninstall_sha256))
        self.legacy_uninstall = False
        self.legacy_docs = set()

    def _include_doc(self, digest):
        if not isinstance(digest, str) or digest not in LEGACY_DOCS:
            raise ValueError('Unknown legacy document')
        path, size = LEGACY_DOCS[digest]
        key = _key(path)
        if key in self.old.files and self.old.files[key] != (size, digest):
            raise ValueError('Conflicting legacy document')
        self.old.files[key] = (size, digest)
        self.old.units[key] = path
        self.legacy_docs.add(digest)

    def _find_docs(self):
        for digest, (path, size) in LEGACY_DOCS.items():
            if _key(path) in self.old.files:
                continue
            candidate = self.root / path
            info = _guard(candidate, self.base)
            if (info and stat.S_ISREG(info.st_mode) and info.st_size == size
                    and _hash(candidate) == digest):
                self._include_doc(digest)

    def _include_legacy_ui(self):
        if self.legacy_ui is None:
            raise ValueError('Unexpected uninstaller in legacy installation')
        self.old.include_uninstaller(tuple(self.legacy_ui))
        self.legacy_uninstall = True

    def _snapshot(self):
        preserved = {}
        for rel in self.settings.values():
            p = self.root / rel
            if _guard(p, self.base):
                preserved[rel] = _hash(p)
        return preserved

    def _app_caches(self):
        """Exact old CPython bytecode names derived exclusively from old sources."""
        for key, rel in self.old.units.items():
            if key.endswith('.py'):
                source = self.root / rel
                for opt in ('', '.opt-1', '.opt-2'):
                    name = source.stem + '.cpython-39' + opt + '.pyc'
                    path = source.parent / '__pycache__' / name
                    yield _key(path.relative_to(self.root).as_posix()), path

    def _preflight(self):
        self.caches.clear()
        self._find_docs()
        if not self.dual and _guard(self.root / 'runtime-dml', self.base):
            raise ValueError('Unexpected DirectML runtime for this version')
        if self.uninstall_sha256 is not None:
            if _guard(self.root / UNINSTALLER, self.base):
                self._include_legacy_ui()
            elif _guard(self.root / 'uninstall-engine.txt', self.base):
                raise ValueError('Registered legacy uninstaller is missing')
        # Never overwrite leftovers from an incomplete recovery, including
        # paths not claimed by the two inventories.
        if _guard(self.previous, self.base):
            _require_empty_tree(self.previous)
        for key, path in self._app_caches():
            info = _guard(path, self.base)
            if info and stat.S_ISREG(info.st_mode):
                digest = _cache_digest(path, info)
                if digest:
                    self.caches[key] = digest
        for unit, rel in self.old.units.items():
            p = self.root / rel
            if not _guard(p, self.base):
                raise ValueError(f'Missing previous file: {p}')
            self.old.check(unit, p, caches=self.caches)
            if _guard(self.previous / rel, self.base):
                raise FileExistsError(f'Previous backup occupied: {rel}')
        for unit in self.new.units.keys() - self.old.units.keys():
            path = self.root / self.new.units[unit]
            if _guard(path, self.base):
                raise FileExistsError(f'New file conflicts with existing data: {path}')
        preserved = self._snapshot()
        space = _space(self.root, self.old, self.new, preserved)
        if space['available_bytes'] < space['required_bytes']:
            raise OSError(f"Insufficient free space for files and recovery ({space['required_bytes']} bytes)")
        return preserved, space

    def _read(self, *, settled=False, fresh=False):
        if not _guard(self.state, self.base):
            raise ValueError('Unknown or interrupted transaction setup. Inspect the directory.')
        state = json.loads(self.state.read_text(encoding='utf-8'))
        if (not isinstance(state, dict) or state.get('root') != self.identity['root']
                or state.get('old') != self.identity['old']
                or not re.fullmatch('[0-9a-f]{64}', state.get('new', ''))
                or type(state.get('legacy_uninstall', False)) is not bool
                or (state.get('uninstall_sha256') is not None
                    and not re.fullmatch('[0-9a-f]{64}', state['uninstall_sha256']))
                or not re.fullmatch('[0-9a-f]{24}', state.get('attempt', ''))
                or (state.get('bytecode_sha256') is not None
                    and not re.fullmatch('[0-9a-f]{64}', state['bytecode_sha256']))
                or not re.fullmatch('[0-9a-f]{64}', state.get('preserved_sha256', ''))):
            raise ValueError('Transaction belongs to different inputs')
        # Different packages may reuse an *idle* path, never one containing
        # an active transaction. The installer must independently check the
        # registration and either the old payload or the fresh target.
        retry = settled and state.get('phase') in ('rolled_back', 'initializing')
        removed = (fresh and state.get('phase') == 'committed'
                   and state.get('cleanup_complete') is True)
        if (not retry and not removed and
                (state['new'] != self.identity['new']
                 or state.get('uninstall_sha256') != self.uninstall_sha256)):
            raise ValueError('Transaction belongs to different inputs')
        return state

    def _load_attempt(self, state):
        self.attempt = state['attempt']
        self.fixture_hash = state['preserved_sha256']
        self.cache_hash = state.get('bytecode_sha256')
        docs = state.get('legacy_docs', [])
        if not isinstance(docs, list) or len(docs) > len(LEGACY_DOCS):
            raise ValueError('Invalid legacy document inventory')
        for digest in docs:
            self._include_doc(digest)
        if state.get('legacy_uninstall'):
            self._include_legacy_ui()

    def _record(self, phase):
        return dict(self.identity, phase=phase, attempt=self.attempt,
                    preserved_sha256=self.fixture_hash, bytecode_sha256=self.cache_hash,
                    legacy_docs=sorted(self.legacy_docs), uninstall_sha256=self.uninstall_sha256,
                    legacy_uninstall=self.legacy_uninstall)

    def _save(self, phase):
        _write(self.state, self._record(phase))

    def _initialize(self):
        # No old file is moved until "preparing" is durable. Publish the
        # lock and initial state together. A crash before rename can only
        # leave an inert temporary directory without any user data.
        self.attempt = os.urandom(12).hex()
        self.fixture_hash = '0' * 64
        staging = self.base / ('.bw-init-' + self.attempt)
        staging.mkdir()
        with (staging / 'transaction.lock').open('xb') as lock:
            lock.write(b'0')
            lock.flush()
            os.fsync(lock.fileno())
        _write(staging / 'state.json', self._record('initializing'))
        _move(staging, self.folder, self.base)

    def _archive_attempt(self):
        # Existing per-attempt settings, review and failed copies stay in
        # place. Save metadata before a subsequent attempt can replace it.
        history = self.folder / 'history' / os.urandom(12).hex()
        for record in (self.state, self.fixture, self.cache_record):
            if _guard(record, self.base):
                self._copy_setting(record, history / record.name, _hash(record))

    def _copy_setting(self, source, target, expected):
        if not _guard(source, self.base) or _guard(target, self.base):
            raise ValueError(f'Unsafe settings copy: {source} -> {target}')
        temp = self.folder / ('copy-' + os.urandom(12).hex() + '.tmp')
        with source.open('rb') as f, temp.open('xb') as staged:
            shutil.copyfileobj(f, staged)
            staged.flush()
            os.fsync(staged.fileno())
        if _hash(temp) != expected:
            raise ValueError(f'Settings changed during transfer: {source}')
        _move(temp, target, self.base)

    def _prune_legacy_licenses(self):
        # Pre-4.0 shipped license copies in dist-info folders outside Python.
        # Only try empty ancestors of the exact files moved by this transaction.
        # On rollback _move recreates parents before restoring those files.
        directories = set()
        for key, rel in self.old.units.items():
            if key.startswith('licenses/directml-runtime/'):
                for folder in Path(rel).parents:
                    if folder.as_posix().lower() == 'licenses':
                        break
                    directories.add(folder)
        for folder in sorted(directories, key=lambda p: len(p.parts), reverse=True):
            path = self.root / folder
            info = _guard(path, self.base)
            if not info or not stat.S_ISDIR(info.st_mode):
                continue
            try:
                path.rmdir()
            except OSError as error:
                if error.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                    raise

    def _prepare(self, preserved):
        self.attempt = os.urandom(12).hex()
        self.fixture_hash = '0' * 64
        self.cache_hash = None
        self._save('initializing')
        for rel, digest in preserved.items():
            self._copy_setting(self.root / rel, self.folder / 'settings' / self.attempt / rel, digest)
        _write(self.fixture, preserved)
        self.fixture_hash = _hash(self.fixture)
        self.cache_hash = None
        if self.caches:
            _write(self.cache_record, self.caches)
            self.cache_hash = _hash(self.cache_record)
        self._save('preparing')
        try:
            # The legacy host does not know about the transaction journal.
            order = {'blackwhalervc.exe': 0, 'start.exe': 1}
            for unit in sorted(self.old.units, key=lambda key: order.get(key, 2)):
                rel = self.old.units[unit]
                _move(self.root / rel, self.previous / rel, self.base)
            self._prune_legacy_licenses()
            self._save('prepared')
        except (Exception, KeyboardInterrupt):
            self._rollback()
            raise

    def _preserved(self):
        if not _guard(self.fixture, self.base) or _hash(self.fixture) != self.fixture_hash:
            raise ValueError('Preservation record changed')
        preserved = json.loads(self.fixture.read_text(encoding='utf-8'))
        if not isinstance(preserved, dict) or not set(preserved).issubset(self.settings.values()):
            raise ValueError('Invalid settings backup paths')
        return preserved

    def _verify(self, *, allow_setting_edits=False):
        preserved = self._preserved()
        current = self._snapshot()
        if not allow_setting_edits:
            if any(current.get(name) != sha for name, sha in preserved.items()):
                raise ValueError('Preserved configuration has changed')
            for key, rel in self.new.settings.items():
                if rel not in preserved:
                    self.new.match(key, self.root / rel, _guard(self.root / rel, self.base))
        for unit, rel in self.new.units.items():
            p = self.root / rel
            if not _guard(p, self.base):
                raise ValueError(f'Incomplete installation: {p}')
            self.new.check(unit, p)
        for unit in self.old.units.keys() - self.new.units.keys():
            if _guard(self.root / self.old.units[unit], self.base):
                raise ValueError(f'Retired payload still present: {unit}')

    def _cleanup(self, state, *, resumed=False):
        """Work solely on old files and generated 3.9 caches. Keep journal and settings."""
        if state['phase'] != 'committed':
            raise ValueError('Cleanup requires a verified and committed upgrade')
        if state.get('cleanup_complete') is True:
            return dict(removed_files=0, removed_bytes=0, already_clean=True)
        self._verify(allow_setting_edits=resumed)
        eligible = {k: v for k, v in self.old.files.items() if k not in self.old.settings}
        # Cache records provide digests only. They do not authorize new paths:
        # require a recognized 3.9 bytecode name for an authenticated old module.
        paths, directories, retained = [], [], 0
        app_cache_dirs = set()
        if self.cache_hash:
            if not _guard(self.cache_record, self.base) or _hash(self.cache_record) != self.cache_hash:
                raise ValueError('Old bytecode record changed')
            caches = json.loads(self.cache_record.read_bytes())
            app_caches = dict(self._app_caches())
            if not isinstance(caches, dict):
                raise ValueError('Invalid old bytecode inventory')
            for key, (size, sha) in caches.items():
                match = CACHE.fullmatch(key)
                if (not match or (key not in app_caches and key.partition('/')[0] not in RUNTIMES)
                        or '.cpython-39.' not in key or key in self.old.files
                        or '/'.join(match.groups()) + '.py' not in self.old.files
                        or type(size) is not int or size < 16 or not re.fullmatch('[0-9a-f]{64}', sha)):
                    raise ValueError('Invalid old bytecode record')
                if key in app_caches:
                    path = app_caches[key]
                    info = _guard(path, self.base)
                    # Include a retry interrupted after deleting the last bytecode file.
                    app_cache_dirs.add(path.parent)
                    if info and stat.S_ISREG(info.st_mode):
                        paths.append((path, (size, sha), info))
                else:
                    eligible[key] = (size, sha)
        folders = {''}
        for key in eligible:
            while '/' in key:
                key = key.rpartition('/')[0]
                if key in folders:
                    break
                folders.add(key)

        # Enumerate actual filenames. Never follow unowned directories or trust
        # a journal path. A second pass means detected links abort before deletion.
        pending = [('', self.previous)] if _guard(self.previous, self.base) else []
        while pending:
            prefix, folder = pending.pop()
            directories.append(folder)
            with os.scandir(folder) as entries:
                for entry in entries:
                    key = prefix + _key(entry.name)
                    child = Path(entry.path)
                    info = _info(child)
                    if info and stat.S_ISDIR(info.st_mode) and key in folders:
                        pending.append((key + '/', child))
                    elif info and stat.S_ISREG(info.st_mode) and key in eligible:
                        paths.append((child, eligible[key], info))
                    else:
                        retained += 1

        def retire(item):
            path, expected, before = item
            try:
                if not _delete_bound(path, expected, before):
                    return None
            except PermissionError as error:
                # Finish other files if antivirus or another process still
                # holds a lock. Leave the transaction retryable afterwards.
                return error
            return expected[0]

        removed = size = 0
        blocked = None
        with ThreadPoolExecutor(max_workers=6) as pool:
            for count in pool.map(retire, paths, buffersize=256):
                if isinstance(count, PermissionError):
                    blocked = count
                elif count is None:
                    retained += 1
                else:
                    removed += 1
                    size += count
        if blocked is not None:
            raise blocked
        # Never recursively remove a directory. Even an unlisted empty folder
        # belonging to someone else keeps its parent intact.
        # Inno never owned these app-side __pycache__ folders. A leftover
        # empty directory would block reinstall after keeping the user's settings.
        for directory in [*reversed(directories), *app_cache_dirs]:
            if _guard(directory, self.base):
                try:
                    directory.rmdir()
                except OSError as error:
                    if error.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                        raise
        _write(self.state, dict(state, cleanup_complete=True))
        return dict(removed_files=removed, removed_bytes=size, retained_entries=retained)

    def _rollback(self, manual=False):
        # An interruption can occur between any two renames. Each original
        # item must exist either in previous/ or already at its final path.
        failed = self.folder / ('review' if manual else 'failed') / self.attempt
        restore, quarantine, active_old = [], [], set()
        preserved = self._preserved()
        settings = self.folder / 'settings' / self.attempt
        missing, changed = [], []
        for rel, digest in preserved.items():
            active, backup = self.root / rel, settings / rel
            if not _guard(active, self.base):
                if not _guard(backup, self.base) or _hash(backup) != digest:
                    raise ValueError(f'Missing or changed settings backup: {backup}')
                missing.append(rel)
            elif _hash(active) != digest:
                changed.append(rel)
        candidates = dict(self.new.units)
        for unit, rel in self.old.units.items():
            source, active = self.previous / rel, self.root / rel
            if _guard(source, self.base):
                self.old.check(unit, source)
                restore.append((source, active))
                if unit not in self.new.units and _guard(active, self.base):
                    if not manual:
                        raise FileExistsError(f'Occupied previous path: {active}')
                    candidates[unit] = rel
            else:
                _guard(active, self.base)
                self.old.check(unit, active)
                active_old.add(unit)
        for unit, rel in candidates.items():
            candidate = self.root / rel
            if unit in active_old or not _guard(candidate, self.base):
                continue
            if manual:
                _reviewable(candidate, unit in RUNTIMES)
            else:
                self.new.check(unit, candidate, partial=True,
                               recovering_copy=self.registered_source)
            if _guard(failed / rel, self.base):
                raise FileExistsError(f'Cannot quarantine: {candidate}')
            quarantine.append((candidate, failed / rel))
        if manual:
            # Preserve each attempt's list. Retrying an interrupted recovery
            # must not overwrite earlier evidence or trust any recorded names.
            note = self.folder / ('review-' + self.attempt + '-' + os.urandom(6).hex() + '.json')
            _write(note, {'directory': str(failed), 'retained': [
                src.relative_to(self.root).as_posix() for src, _ in quarantine]})
        self._save('recovering' if manual else 'rolling_back')
        # Never replace a user's later edits. Recover only absent files.
        for rel in missing:
            self._copy_setting(settings / rel, self.root / rel, preserved[rel])
        if missing or changed:
            note = self.folder / ('settings-' + self.attempt + '-' + os.urandom(6).hex() + '.json')
            _write(note, {'restored_missing': missing, 'retained_user_changes': changed})
        # Expose either legacy entry point only after its dependencies return.
        order = {'blackwhalervc.exe': 2, 'start.exe': 1}
        restore.sort(key=lambda pair: order.get(pair[1].name.lower(), 0))
        for source, dest in quarantine + restore:
            _move(source, dest, self.base)
        self._save('rolled_back')

    def _check_fresh_target(self):
        # Inno has already required an unregistered target and IsFreshTarget.
        # Independently reject any surviving program or unrelated user file.
        if not self.allow_removed:
            raise ValueError('Fresh installation context required')
        pending = [self.root] if _guard(self.root, self.base) else []
        while pending:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    child = Path(entry.path)
                    key = _key(child.relative_to(self.root).as_posix())
                    info = _info(child)
                    if not info:
                        raise ValueError('Fresh installation target changed')
                    if stat.S_ISDIR(info.st_mode) and key.split('/')[0] == 'configs':
                        pending.append(child)
                    elif not stat.S_ISREG(info.st_mode) or not _config(key):
                        raise ValueError('Previous installation still present')

    def _verify_clean(self, report):
        # A completed 4.0 journal is already compatible with the launcher.
        # If the legacy app was removed after an abandoned update, retain the
        # entire former journal under a unique sibling name. Never declare
        # its transaction committed or remove any of its files.
        with _lock(self.folder):
            state = self._read(settled=True, fresh=True)
            phase = state['phase']
            if phase == 'committed' and state.get('cleanup_complete') is True:
                return dict(report, phase=phase, cleanup_complete=True)
            if phase not in ('rolled_back', 'initializing') or 'cleanup_complete' in state:
                raise ValueError('Upgrade cleanup is incomplete')
            self._check_fresh_target()
            if phase == 'rolled_back':
                self._load_attempt(state)
                self._preserved()
            elif state['preserved_sha256'] != '0' * 64:
                raise ValueError('Inconsistent initialization record')
            _reviewable(self.folder, True)
            if _guard(self.previous, self.base):
                _require_empty_tree(self.previous)
            marker = self.folder / 'transaction.lock'
            checked = [(path, _guard(path, self.base)) for path in (self.folder, self.state, marker)]
            archive = self.base / (self.folder.name + '.archive-' + os.urandom(12).hex())
        # Windows can refuse a parent-directory rename with open children.
        # SetupMutex spans the engine. Recheck the identities after unlocking.
        for path, before in checked:
            now = _guard(path, self.base)
            if not now or not os.path.samestat(before, now):
                raise ValueError('Transaction changed during archival')
        if self._read(settled=True) != state:
            raise ValueError('Transaction changed during archival')
        self._check_fresh_target()
        _move(self.folder, archive, self.base)
        return dict(report, phase=phase, archived=str(archive), cleanup_complete=True)

    def run(self, action, *, repair_removal=False):
        if repair_removal and (action != 'resume' or not self.uninstall_sha256):
            raise ValueError('Removal repair requires a registered resume and a pinned uninstaller')
        if action not in ACTIONS:
            raise ValueError('Unknown action')
        create = not _guard(self.folder, self.base)
        report = {'action': action, 'root': str(self.root), 'transaction': str(self.folder)}
        if action == 'verify-clean':
            return self._verify_clean(report)
        if not _guard(self.root, self.base) or not self.root.is_dir():
            raise ValueError('The installation directory does not exist')
        if action == 'plan':
            if not create:
                state = self._read(settled=True)
                if state['phase'] not in ('rolled_back', 'initializing'):
                    raise ValueError('Unresolved upgrade. Complete or roll it back first.')
                self._load_attempt(state)
            preserved, space = self._preflight()
            return dict(report, previous_files=len(self.old.files), new_files=len(self.new.files),
                        preserved_files=len(preserved), **space)
        if create:
            if action != 'prepare':
                raise ValueError('No transaction to recover')
            preserved, space = self._preflight()
            self._initialize()
        with _lock(self.folder):
            state = self._read(settled=action == 'prepare')
            if create and (state['attempt'] != self.attempt or state['phase'] != 'initializing'):
                raise ValueError('Another upgrade is active')
            self._load_attempt(state)
            if action == 'prepare':
                if state['phase'] not in ('rolled_back', 'initializing'):
                    # Invoked only after the single-instance Inno engine has
                    # confirmed the original legacy registration and scope.
                    if not self.registered_source or state['phase'] not in (
                            'preparing', 'prepared', 'rolling_back'):
                        raise ValueError('Unresolved upgrade. Complete or roll it back first.')
                    self._rollback()
                    report['restored_source'] = True
                if not create:
                    preserved, space = self._preflight()
                    self._archive_attempt()
                report.update(previous_files=len(self.old.files), new_files=len(self.new.files),
                              preserved_files=len(preserved), **space)
                self._prepare(preserved)
            elif action in ('commit', 'resume'):
                if state['phase'] not in ('prepared', 'committed'):
                    raise ValueError('No prepared upgrade')
                if action == 'resume' and state.get('cleanup_complete') is True:
                    if not repair_removal or state['phase'] != 'committed':
                        raise ValueError('Upgrade already complete')
                    # A power cut after cleanup and before ssDone can leave the
                    # native removal command in place. Re-authenticate this
                    # package, never repeat cleanup or overwrite user edits.
                    self._verify(allow_setting_edits=True)
                    return dict(report, phase='committed', already_clean=True)
                if state['phase'] != 'committed':
                    self._verify()
                    self._save('committed')
                    state = self._read()
                elif action == 'commit':
                    self._verify()
                if action == 'resume':
                    # Registered 4.0 users can edit their settings after
                    # commit. Only the program files must still be identical.
                    report.update(self._cleanup(state, resumed=True))
            elif action == 'cleanup':
                report.update(self._cleanup(state))
            elif state['phase'] != 'rolled_back':
                manual = action == 'recover'
                allowed = {'preparing', 'prepared', 'rolling_back'}
                if manual:
                    allowed.add('recovering')
                if state['phase'] not in allowed:
                    raise ValueError('Cannot roll back committed or unknown state')
                self._rollback(manual)
            if action == 'recover':
                report['review'] = str(self.folder / 'review' / self.attempt)
            report['phase'] = self._read()['phase']
        return report


def _legacy_rows(previous, entry):
    """Apply the release delta only to the authenticated full 3.1.3 inventory."""
    rows = {}
    for row in json.loads(previous):
        name = row['path'].replace('\\', '/')
        key = name.lower()
        if not entry['dual'] and key.startswith('runtime-dml/'):
            continue
        rows[key] = dict(path=name, size=row['size'], sha256=row['sha256'].lower())
    for key in entry['remove']:
        del rows[key]
    for row in entry['set']:
        rows[row['path'].lower()] = row
    payload = json.dumps([rows[key] for key in sorted(rows)], sort_keys=True,
                         ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    if hashlib.sha256(payload).hexdigest() != entry['digest']:
        raise ValueError('Legacy release inventory mismatch')
    return payload


def _select_legacy(args):
    """Resolve only embedded releases. A journal can select a known hash, never a path."""
    previous = args.previous_manifest
    catalog = json.loads(previous.with_name('legacy-releases.json').read_bytes())
    raw = previous.read_bytes()
    if hashlib.sha256(raw).hexdigest() != catalog['3.1.3']['original']:
        raise ValueError('Unrecognized baseline manifest')
    version = args.source_version
    if version == 'journal':
        if args.action not in ('resume', 'verify-clean'):
            raise ValueError('Expected a registered source version')
        state = args.root.with_name(args.root.name + '.upgrade-4.0') / 'state.json'
        info = _guard(state, Path(args.root.anchor))
        if not info or info.st_size > 16384 or not stat.S_ISREG(info.st_mode):
            raise ValueError('Invalid previous upgrade state')
        old = json.loads(state.read_bytes())['old']
        version, = [v for v, rec in catalog.items()
                    if old == rec['original' if v == '3.1.3' else 'digest']]
    entry = catalog[version]
    # Maintain journal compatibility with existing 3.1.3 upgrades.
    data = raw if version == '3.1.3' else _legacy_rows(raw, entry)
    selected = previous.with_name('selected.json')
    if _info(selected):
        if selected.read_bytes() != data:
            raise ValueError('Source inventory changed during upgrade')
    else:
        with selected.open('xb') as stream:
            stream.write(data)
    return selected, entry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=ACTIONS)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--previous-manifest', type=Path, required=True)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--uninstall-sha256', help='Pinned digest of the separately built 4.0 uninstaller')
    parser.add_argument('--repair-removal', action='store_true',
                        help='Verify an already cleaned installation before repairing removal metadata')
    parser.add_argument('--source-version', help='Registered legacy version, or journal for 4.0 recovery')
    parser.add_argument('--registered-source', action='store_true',
                        help='Installer confirmed the source folder and registration')
    args = parser.parse_args()
    if args.registered_source and args.action != 'prepare':
        parser.error('--registered-source is valid only for prepare')
    try:
        source, entry = (_select_legacy(args) if args.source_version else (args.previous_manifest, None))
        job = Migration(args.root, source, args.manifest, legacy=entry,
                        allow_removed=args.action == 'verify-clean',
                        uninstall_sha256=args.uninstall_sha256, registered_source=args.registered_source)
        result = job.run(args.action, repair_removal=args.repair_removal)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(json.dumps({'error': str(error)}), file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
