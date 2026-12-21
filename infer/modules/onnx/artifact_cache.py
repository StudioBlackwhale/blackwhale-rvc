"""Transactional preparation for offline graphs, never for an audio callback.

Only use a private, local cache. Hashes detect damage, not malicious replacement.
Readers keep immutable paths for the lifetime of a session.
"""
import errno
import hashlib
import json
import os
import re
import tempfile
import time
import uuid
from concurrent.futures import CancelledError
from contextlib import contextmanager
from pathlib import Path


from infer.modules.onnx.graph_cache_guard import access

FILES = ("synth.onnx", "synth.onnx.data")


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _check(cancel):
    if cancel():
        raise CancelledError("Model preparation cancelled")


@contextmanager
def _exclusive(path, cancel):
    # No stale lock after a worker dies. Never unlink/replace the lock file.
    with path.open("a+b") as lock:
        lock.seek(0)
        while True:
            _check(cancel)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                time.sleep(0.1)
        yield  # Closing this descriptor releases the lock even on cancellation.


def _plain(path):
    return not path.is_symlink() and not getattr(path, "is_junction", lambda: False)()


def _inventory(folder, files=FILES):
    if not _plain(folder) or {p.name for p in folder.iterdir()} != set(files):
        raise ValueError("Unexpected graph file set")
    result = {}
    for name in files:
        path = folder / name
        if not _plain(path) or not path.is_file() or not path.stat().st_size:
            raise ValueError("Invalid graph file")
        result[name] = digest(path)
    return result


def _key(identity):
    return hashlib.sha256(json.dumps(identity, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _current(bucket):
    pointer = bucket / "current.json"
    if not _plain(pointer) or not pointer.is_file() or pointer.stat().st_size > 65536:
        return None
    record = json.loads(pointer.read_text(encoding="utf-8"))
    if not isinstance(record, dict) or not isinstance(record.get("sha256"), dict):
        return None
    name = record.get("generation")
    if not isinstance(name, str) or not re.fullmatch(r"[0-9a-f]{32}", name):
        return None
    return record


def _read(bucket, identity, files=FILES):
    try:
        record = _current(bucket)
        if record and record.get("identity") == identity:
            folder = bucket / record["generation"]
            if _inventory(folder, files) == record["sha256"]:
                return folder
    except (OSError, ValueError, KeyError, RecursionError):
        pass
    return None


def _share_weights(work, payload, files, hashes, cancel):
    """Replace only a *new*, verified external data file with identical bytes.

    Never rewrite a published graph, its pointer, or an older cache layout.
    Other sessions may still hold those paths. Sharing is opportunistic: a
    concurrent export, incompatible volume or unavailable donor is harmless.
    """
    data = files[1]
    destination = payload / data
    donors = None
    candidate = work / (".weights-" + uuid.uuid4().hex)
    try:
        for bucket in work.parent.parent.iterdir():
            _check(cancel)
            if not re.fullmatch(r"[0-9a-f]{64}", bucket.name):
                continue
            try:
                if not _plain(bucket) or not bucket.is_dir():
                    continue
                record = _current(bucket)
                if (not record or record.get("weight_layout") != 1
                        or record["sha256"].get(data) != hashes[data]
                        or set(record["sha256"]) != set(files)
                        or _key(record["identity"]) != bucket.name):
                    continue
                folder = bucket / record["generation"]
                if not _plain(folder) or {p.name for p in folder.iterdir()} != set(files):
                    continue
                source = folder / data
                # A damaged co-owner would make the new graph ineligible for
                # eviction. Only join a fully accounted-for, intact group.
                if isinstance(record["identity"], dict) and record["identity"].get("schema") == 2:
                    from .graph_cache_policy import shareable_weights

                    if donors is None:
                        donors = shareable_weights(work.parent.parent, hashes[data], cancel=cancel)
                    if source not in donors:
                        continue
                # Windows temp cleanup may clear a read-only flag. Never give
                # it a link to a donor whose attributes it would need to change.
                if (not _plain(source) or not source.is_file() or not os.access(source, os.W_OK)
                        or source.stat().st_size != destination.stat().st_size):
                    continue
            except (OSError, ValueError, KeyError, RecursionError):
                continue
            # Hash the actual staged link, not a path read from the marker.
            # If any step fails, scratch owns the link and the export is intact.
            os.link(source, candidate)
            _check(cancel)
            if _plain(candidate) and digest(candidate) == hashes[data]:
                os.replace(candidate, destination)
            return
    except (OSError, NotImplementedError):
        pass


def _remember_previous(bucket, record):
    """Retain provenance so a retired generation can be safely identified later."""
    if not record:
        return
    try:
        name = record["generation"]
        # Exclusive creation. Never overwrite unknown files or follow a link.
        with (bucket / (name + ".json")).open("x", encoding="utf-8") as stream:
            json.dump(record, stream, allow_nan=False)
    except (OSError, ValueError, RecursionError):
        pass  # Missing provenance leaves a generation protected.


def prepare(root, identity, build, verify, *, cancel=lambda: False, refresh=False, files=FILES):
    """Return (folder, reused). Build and verify receive separate scratch and payload paths.

    A verifier must raise on failure. It must reload the files in a fresh process.
    An interrupted worker can leave unreachable scratch, never an active partial set.
    """
    _check(cancel)
    files = tuple(files)
    if (not files or len(files) != len(set(files))
            or any(not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name)
                   for name in files)):
        raise ValueError("Invalid graph file names")
    with access(root, cancel=cancel):
        return _prepare(root, identity, build, verify, cancel, refresh, files)


def _prepare(root, identity, build, verify, cancel, refresh, files):
    key = _key(identity)
    bucket = Path(root) / key
    bucket.mkdir(parents=True, exist_ok=True)
    if not _plain(bucket) or not _plain(bucket / "prepare.lock"):
        raise ValueError("Invalid cache destination")
    with _exclusive(bucket / "prepare.lock", cancel):
        if not refresh:
            folder = _read(bucket, identity, files)
            _check(cancel)
            if folder:
                pointer = bucket / "current.json"
                try:
                    if _plain(pointer) and pointer.lstat().st_nlink == 1:
                        # Windows Python has no follow_symlinks=False for utime.
                        if os.utime in os.supports_follow_symlinks:
                            os.utime(pointer, follow_symlinks=False)
                        else:
                            os.utime(pointer)
                except (OSError, NotImplementedError):
                    pass  # Recency metadata must never prevent reuse.
                return folder, True
        with tempfile.TemporaryDirectory(dir=bucket, prefix=".pending-") as scratch:
            work = Path(scratch)
            payload = work / "graph"
            payload.mkdir()
            build(work, payload)
            _check(cancel)
            hashes = _inventory(payload, files)
            verify(work, payload)
            _check(cancel)
            if _inventory(payload, files) != hashes:
                raise ValueError("Graph changed during verification")
            generation = uuid.uuid4().hex
            record = {"identity": identity, "generation": generation, "sha256": hashes}
            if files in (FILES, ("encoder.onnx", "encoder.onnx.data")):
                _share_weights(work, payload, files, hashes, cancel)
                record["weight_layout"] = 1
            marker = work / "new.json"
            with marker.open("x", encoding="utf-8") as f:
                json.dump(record, f, allow_nan=False)
                f.flush()
                os.fsync(f.fileno())
            _check(cancel)
            folder = bucket / generation
            try:
                previous = _current(bucket)
            except (OSError, ValueError, KeyError, RecursionError):
                previous = None
            payload.rename(folder)
            try:
                os.replace(marker, bucket / "current.json")
            except OSError:
                # Publication failed. Return this transaction's unpublished
                # generation to scratch before releasing the bucket lock.
                if marker.is_file():
                    folder.rename(payload)
                raise
            _remember_previous(bucket, previous)
            return folder, False
