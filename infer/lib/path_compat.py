import hashlib
import os
import shutil
import tempfile


def _has_non_ascii(path):
    try:
        os.fspath(path).encode("ascii")
        return False
    except UnicodeEncodeError:
        return True


def _ascii_cache_dir():
    candidates = [
        tempfile.gettempdir(),
        os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), "RVCIndexCache"),
        os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "RVCIndexCache"),
    ]
    for path in candidates:
        if _has_non_ascii(path):
            continue
        try:
            os.makedirs(path, exist_ok=True)
            return path
        except OSError:
            continue
    path = tempfile.gettempdir()
    os.makedirs(path, exist_ok=True)
    return path


def torch_load(path, *args, **kwargs):
    import torch

    if isinstance(path, (str, bytes, os.PathLike)):
        with open(path, "rb") as f:
            return torch.load(f, *args, **kwargs)
    return torch.load(path, *args, **kwargs)


def read_faiss_index(path):
    import faiss

    path = os.fspath(path)
    if not _has_non_ascii(path):
        return faiss.read_index(path)

    stat = os.stat(path)
    key = "%s|%s|%s" % (os.path.abspath(path), stat.st_mtime_ns, stat.st_size)
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()
    cache_path = os.path.join(_ascii_cache_dir(), "rvc_index_%s.index" % digest)
    if not os.path.exists(cache_path) or os.path.getsize(cache_path) != stat.st_size:
        shutil.copy2(path, cache_path)
    return faiss.read_index(cache_path)
