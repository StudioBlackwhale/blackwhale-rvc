"""Keep the graph store shared for readers and exclusive for maintenance.

The byte lock covers the gap between selecting a generation and opening ORT.
The existing per-key prepare.lock still serializes exports of the same model.
"""
from concurrent.futures import CancelledError
from contextlib import contextmanager, ExitStack
import logging
import os
from pathlib import Path
import stat
import threading
import time


class CacheBusy(RuntimeError):
    """Another reader or cleaner is using this cache."""


def _lock(stream, exclusive):
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        import msvcrt
        # msvcrt's read locks are exclusive on Windows. LockFileEx supports
        # overlapping shared locks on independent handles, even in one process.
        lock = ctypes.WinDLL("kernel32", use_last_error=True).LockFileEx
        lock.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                         wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        lock.restype = wintypes.BOOL
        flags = 1 | (2 if exclusive else 0)  # FAIL_IMMEDIATELY | EXCLUSIVE_LOCK
        overlapped = ctypes.create_string_buffer(32)  # zero offset, synchronous file
        if not lock(msvcrt.get_osfhandle(stream.fileno()), flags, 0, 1, 0, ctypes.byref(overlapped)):
            code = ctypes.get_last_error()
            if code == 33:  # ERROR_LOCK_VIOLATION
                raise CacheBusy("Graph cache in use")
            raise ctypes.WinError(code)
    else:
        import fcntl
        flags = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        try:
            fcntl.flock(stream.fileno(), flags | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise CacheBusy("Graph cache in use") from exc


def _plain(path):
    return not path.is_symlink() and not getattr(path, "is_junction", lambda: False)()


@contextmanager
def access(root, *, exclusive=False, cancel=None):
    root = Path(root)
    if not _plain(root):
        raise OSError("Unexpected graph cache link")
    root.mkdir(parents=True, exist_ok=True)
    path = root / ".cache-use.lock"
    if not _plain(path):
        raise OSError("Unexpected graph lock link")
    # Non-inheritable descriptor. Closing it also releases the OS lock after
    # cancellation, an exception or process termination.
    with path.open("a+b", buffering=0) as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_size or info.st_nlink != 1
                or not os.path.samestat(info, path.lstat())):
            raise OSError("Invalid graph cache lock")
        while True:
            if cancel is not None and cancel():
                raise CancelledError()
            try:
                _lock(stream, exclusive)
                break
            except CacheBusy:
                if exclusive:
                    raise
                time.sleep(0.05)
        yield


@contextmanager
def session_access(root, cancel=None):
    """Pass the shared lock to a fully initialized voice or encoder on success."""
    with ExitStack() as resources:
        resources.enter_context(access(root, cancel=cancel))

        def retain(owner):
            owner._graph_access = (Path(root), resources.pop_all())
            return owner

        yield retain


def release(owner):
    held, owner._graph_access = getattr(owner, "_graph_access", None), None
    if held is not None:
        root, resources = held
        resources.close()
        request_cleanup(root)


def cleanup(root, *, manual, cancel=None):
    """Never wait for a converter, even when cleanup was explicitly requested."""
    from .graph_cache_policy import prune

    root = Path(root)
    if not root.exists():
        return 0
    with access(root, exclusive=True, cancel=cancel):
        return prune(root, manual=manual, cancel=cancel)


# Only the app profile opts in. CLI export directories may be caller-owned.
_managed = set()
_pending = {}
_mutex = threading.Lock()


def manage(root):
    with _mutex:
        _managed.add(Path(root))


def request_cleanup(root):
    """Coalesce close events without doing any graph IO on the calling thread."""
    with _mutex:
        if root not in _managed:
            return
        if root in _pending:
            _pending[root] = True
            return
        _pending[root] = False

    def worker():
        while True:
            try:
                cleanup(root, manual=False)
            except CacheBusy:
                pass
            except Exception:
                logging.getLogger(__name__).warning("Graph cache cleanup deferred", exc_info=True)
            with _mutex:
                # The last voice can close while the encoder's attempt was
                # still blocked. Do not lose that final cleanup request.
                if not _pending.pop(root):
                    return
                _pending[root] = False

    try:
        threading.Thread(target=worker, name="ONNX cache cleanup", daemon=True).start()
    except RuntimeError:
        with _mutex:
            _pending.pop(root, None)
