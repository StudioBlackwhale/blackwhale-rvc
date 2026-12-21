"""Size and eviction of published ONNX graphs. The caller holds the cache-wide lock.

Account for the two graph files only, counting a hard-linked payload once. No
model files, loose exports or unmarked generations belong to this inventory.
"""
from collections import Counter, defaultdict
from concurrent.futures import CancelledError
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat


DEFAULT_LIMIT = 5 * 1024 ** 3
_ENCODER = ("encoder.onnx", "encoder.onnx.data")
_SYNTH = ("synth.onnx", "synth.onnx.data")
_LAYOUTS = {"hubert-v1-v2": _ENCODER, "synth-v2-f0-file": _SYNTH, "synth-v2-f0-realtime": _SYNTH}
_INVALID = (OSError, ValueError, RecursionError)


def _plain(path, *, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if (not kind(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
            or not info.st_ino):
        raise ValueError("Unexpected file type or reparse point")
    return info


def _check_tree(folder):
    for parent in reversed(folder.parents):
        _plain(parent, directory=True)
    return _plain(folder, directory=True)


def _id(info):
    return info.st_dev, info.st_ino


def _unchanged(path, before, links=1):
    now = _plain(path)
    if (not os.path.samestat(before, now) or now.st_size != before.st_size
            or now.st_mtime_ns != before.st_mtime_ns or now.st_nlink != links):
        raise ValueError("Graph cache changed during inspection")


def _unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate cache metadata")
    return result


@dataclass(frozen=True)
class _Graph:
    folder: Path
    directory: os.stat_result
    marker: Path
    metadata: os.stat_result
    lock: os.stat_result
    payload: tuple
    encoder: bool

    @property
    def current(self):
        return self.marker.name == "current.json"

    @property
    def weights(self):
        return _id(self.payload[1][1])


def _read_graph(marker, lock):
    # Same schema and key as artifact_cache.prepare and tools.clean_uninstall.
    metadata = _plain(marker)
    if metadata.st_nlink != 1 or not 0 < metadata.st_size <= 65536:
        raise ValueError("Invalid graph marker")
    record = json.loads(marker.read_text(encoding="utf-8"), object_pairs_hook=_unique_keys)
    if (not isinstance(record, dict) or set(record) - {"identity", "generation", "sha256", "weight_layout"}
            or type(record.get("weight_layout", 1)) is not int or record.get("weight_layout", 1) != 1):
        raise ValueError("Unexpected graph marker schema")
    generation, identity = record.get("generation"), record.get("identity")
    if (not isinstance(generation, str) or not re.fullmatch("[0-9a-f]{32}", generation)
            or marker.name not in ("current.json", generation + ".json")
            or not isinstance(identity, dict) or identity.get("schema") != 2):
        raise ValueError("Invalid graph generation")
    key = hashlib.sha256(json.dumps(identity, sort_keys=True, allow_nan=False).encode()).hexdigest()
    graph = identity.get("graph")
    if key != marker.parent.name or not isinstance(graph, str) or graph not in _LAYOUTS:
        raise ValueError("Unrecognized graph identity")
    names = _LAYOUTS[graph]
    folder = marker.parent / generation
    directory = _plain(folder, directory=True)
    hashes = record.get("sha256")
    if (not isinstance(hashes, dict) or set(hashes) != set(names)
            or {p.name for p in folder.iterdir()} != set(names)):
        raise ValueError("Unexpected graph inventory")
    payload = []
    for name in names:
        path = folder / name
        info = _plain(path)
        if (not info.st_size or (name == names[0] and info.st_nlink != 1)
                or not isinstance(hashes[name], str)
                or not re.fullmatch("[0-9a-f]{64}", hashes[name])):
            raise ValueError("Invalid graph file")
        payload.append((path, info, hashes[name]))
    return _Graph(folder, directory, marker, metadata, lock, tuple(payload), names == _ENCODER)


def _check_cancel(cancel):
    if cancel is not None and cancel():
        raise CancelledError()


def _inventory(root, cancel=None):
    _check_cancel(cancel)
    try:
        root = Path(root).absolute()
        if ".." in root.parts:
            return
        _check_tree(root)
        buckets = list(root.iterdir())
    except _INVALID:
        return
    for bucket in buckets:
        _check_cancel(cancel)
        if not re.fullmatch("[0-9a-f]{64}", bucket.name):
            continue
        try:
            _plain(bucket, directory=True)
            lock = _plain(bucket / "prepare.lock")
            if lock.st_size or lock.st_nlink != 1:
                continue
            names = {p.name for p in bucket.iterdir()}
            active = None
            if "current.json" in names:
                current = _read_graph(bucket / "current.json", lock)
                active = current.folder.name
                yield current
        except _INVALID:
            continue
        # A failed publication may have left a duplicate retirement record
        # for a still-current generation. Never let it count as an older graph.
        for name in names:
            _check_cancel(cancel)
            if re.fullmatch(r"[0-9a-f]{32}\.json", name) and name[:-5] != active:
                try:
                    yield _read_graph(bucket / name, lock)
                except _INVALID:
                    continue


def _groups(root, cancel=None):
    """Group by the only shareable file. Require every link to be in the inventory."""
    groups = defaultdict(list)
    for graph in _inventory(root, cancel):
        groups[graph.weights].append(graph)
    return {key: group for key, group in groups.items()
            if all(g.payload[1][1].st_nlink == len(group) for g in group)}


def _size(graphs):
    return sum({_id(info): info.st_size for graph in graphs for _, info, _ in graph.payload}.values())


def cache_size(root: Path, *, cancel=None) -> int:
    """Metadata-only size in bytes. Hash verification is reserved for eviction."""
    return sum(_size(group) for group in _groups(root, cancel).values())


def _digest(stream, cancel):
    if cancel is None:
        return hashlib.file_digest(stream, "sha256").hexdigest()
    checksum = hashlib.sha256()
    while True:
        _check_cancel(cancel)
        block = stream.read(1024 * 1024)
        if not block:
            return checksum.hexdigest()
        checksum.update(block)


def _verified(group, cancel=None):
    """A bad marker or damaged payload disqualifies every link to those weights."""
    digests = {}
    try:
        for graph in group:
            if not os.path.samestat(graph.directory, _check_tree(graph.folder)):
                return False
            _unchanged(graph.marker, graph.metadata)
            for path, info, expected in graph.payload:
                _unchanged(path, info, info.st_nlink)
                key = _id(info)
                if key not in digests:
                    with path.open("rb") as stream:
                        if not os.path.samestat(info, os.fstat(stream.fileno())):
                            return False
                        digests[key] = _digest(stream, cancel)
                if digests[key] != expected:
                    return False
    except _INVALID:
        return False
    return True


def shareable_weights(root, expected, *, cancel=None):
    """Check every graph sharing matching weights. The staged link is hashed separately."""
    paths = set()
    for group in _groups(root, cancel).values():
        if not all(g.payload[1][2] == expected for g in group):
            continue
        try:
            for graph in group:
                path, info, checksum = graph.payload[0]
                _unchanged(path, info)
                with path.open("rb") as stream:
                    if not os.path.samestat(info, os.fstat(stream.fileno())) or _digest(stream, cancel) != checksum:
                        break
            else:
                paths.update(g.payload[1][0] for g in group)
        except _INVALID:
            continue
    return paths


def _reserve_delete(stack, paths):
    """Reserve Windows delete access before removing any part of a generation."""
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_file = kernel.CreateFileW
    open_file.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                          wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    open_file.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    for path in paths:
        # DELETE, FILE_SHARE_READ | WRITE | DELETE, OPEN_EXISTING, OPEN_REPARSE_POINT.
        handle = open_file(str(path), 0x10000, 7, None, 3, 0x00200000, None)
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        stack.callback(close, handle)


def _remove(graph, links):
    from contextlib import ExitStack
    try:
        with ExitStack() as handles:
            # The sidecar goes first. A scanner holding only the graph or marker
            # must not leave a partially removed, unaccounted-for generation.
            _reserve_delete(handles, (graph.marker, graph.payload[0][0]))
            return _remove_ready(graph, links)
    except _INVALID:
        return 0


def _remove_ready(graph, links):
    freed = 0
    folder = graph.folder
    bucket = folder.parent
    lock = bucket / "prepare.lock"
    try:
        if (not os.path.samestat(graph.directory, _check_tree(folder))
                or set(folder.iterdir()) != {p for p, _, _ in graph.payload}):
            return 0
        if (not graph.metadata.st_mode & stat.S_IWRITE
                or any(not info.st_mode & stat.S_IWRITE for _, info, _ in graph.payload)):
            return 0
        _unchanged(lock, graph.lock)
        _unchanged(graph.marker, graph.metadata)
        for path, info, _ in graph.payload:
            _unchanged(path, info, links[_id(info)])
        # Remove the large sidecar first. A busy file is skipped, never forced.
        for path, info, _ in reversed(graph.payload):
            key = _id(info)
            if not os.path.samestat(graph.directory, _check_tree(folder)):
                return freed
            _unchanged(path, info, links[key])
            path.unlink()
            links[key] -= 1
            if not links[key]:
                freed += info.st_size
        folder.rmdir()
        _check_tree(bucket)
        _unchanged(graph.marker, graph.metadata)
        graph.marker.unlink()
        if set(bucket.iterdir()) == {lock}:
            _check_tree(bucket)
            _unchanged(lock, graph.lock)
            lock.unlink()
            bucket.rmdir()
    except _INVALID:
        pass  # Best effort. Never recursively delete or change file attributes.
    return freed


def prune(root: Path, *, limit: int = DEFAULT_LIMIT, manual: bool = False, protect=(), cancel=None) -> int:
    """Retire old generations first, then least recently used graphs.

    A manual cleanup ignores the byte limit. Both modes keep protected sessions
    and the most recently used, intact published HuBERT encoder.
    """
    if type(limit) is not int or limit < 0:
        raise ValueError("Expected a nonnegative graph cache budget")
    target = 0 if manual else limit
    groups = _groups(root, cancel)
    total = sum(_size(group) for group in groups.values())
    if total <= target:
        return 0

    # Only hash an eviction candidate and its co-owners, never the whole cache.
    checked = {}

    def valid(graph):
        key = graph.weights
        if key not in checked:
            checked[key] = _verified(groups[key], cancel)
        return checked[key]

    graphs = [g for group in groups.values() for g in group]
    graphs.sort(key=lambda g: (g.current, g.metadata.st_mtime_ns, g.marker))
    encoders = [g for g in reversed(graphs) if g.encoder and g.current]
    latest = encoders[0] if len(encoders) == 1 else None
    keep = {Path(os.path.abspath(path)) for path in protect}
    links = Counter(_id(info) for g in graphs for _, info, _ in g.payload)
    freed = 0
    for graph in graphs:
        _check_cancel(cancel)
        if total - freed <= target:
            break
        if graph.folder in keep:
            continue
        if graph.encoder and graph.current:
            if latest is None:
                latest = next((g for g in encoders if valid(g)), None)
            if graph is latest:
                continue
        if valid(graph):
            # Once removal begins, finish the generation before honoring a stop.
            _check_cancel(cancel)
            freed += _remove(graph, links)
    return freed
