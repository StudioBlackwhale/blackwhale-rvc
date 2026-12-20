import os


def torch_load(path, *args, **kwargs):
    import torch

    if isinstance(path, (str, bytes, os.PathLike)):
        with open(path, "rb") as f:
            return torch.load(f, *args, **kwargs)
    return torch.load(path, *args, **kwargs)


def read_faiss_index(path):
    import faiss

    path = os.fspath(path)
    if isinstance(path, str) and path.isascii():
        return faiss.read_index(path)

    # Python opens Unicode paths natively. Stream the original index so a
    # replacement with the same size and mtime cannot reuse an old copy.
    with open(path, "rb") as source:
        return faiss.read_index(faiss.PyCallbackIOReader(source.read))
