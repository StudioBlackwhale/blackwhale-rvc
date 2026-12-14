"""Remove app-owned state on explicit clean uninstall; preserve models/media/links."""
import argparse
import os
from pathlib import Path
import re

STATE_SUFFIXES = {'.json', '.log', '.txt', '.tmp', '.lock', '.pyc'}
ROTATED_LOG_NAMES = {
    'realtime_backend.log.1', 'realtime_backend.log.2', 'realtime_backend.log.3',
    'startup_diagnostics.log.1', 'startup_diagnostics.log.2',
}


def linked(path):
    info = path.lstat()
    return path.is_symlink() or bool(getattr(info, 'st_file_attributes', 0) & 0x400)


def remove_owned_tree(path, owns_file, owns_directory=None):
    if not path.is_dir() or linked(path):
        return
    for child in path.iterdir():
        if linked(child):
            continue
        if child.is_dir():
            if owns_directory is not None and owns_directory(child):
                remove_owned_tree(child, owns_file, owns_directory)
        elif owns_file(child):
            child.unlink()
    if not any(path.iterdir()):
        path.rmdir()


def remove_user_state(data):
    cache = data / 'cache'
    numba = cache / 'numba'
    logs = data / 'logs'
    backups = data / 'backups'

    def owns_directory(path):
        if path.parent == data:
            return (path in (cache, logs, backups)
                    or re.fullmatch(r'recovery-\d{8}-\d{6}-[0-9a-f]{8}', path.name) is not None)
        return path in (numba, backups / 'deleted') or numba in path.parents

    def owns_file(path):
        if cache in path.parents:
            return numba in path.parents and path.suffix.lower() in {'.nbi', '.nbc'}
        if path.parent == logs and path.name.lower() in ROTATED_LOG_NAMES:
            return True
        if path == data / 'audio-setup-pending':
            return True
        return path.suffix.lower() in STATE_SUFFIXES

    remove_owned_tree(data, owns_file, owns_directory)


def clean(root, data):
    root, data = Path(root).absolute(), Path(data).absolute()
    if not (root/'tools/clean_uninstall.py').is_file():
        raise ValueError('Not an RVC installation')
    if data.name != 'NewRVCv2 Realtime Client':
        raise ValueError('Unexpected user-data folder')
    # Refuse junctions/symlinks in paths before walking or deleting anything.
    for folder in (root, data):
        for item in (folder, *folder.parents):
            if item.exists() and linked(item):
                raise ValueError('Refusing linked cleanup path: '+str(item))
    if data.exists():
        from PySide6.QtCore import QLockFile
        locks=[]
        try:
            for path in data.glob('NewRVCv2-*.lock'):
                if linked(path):
                    continue
                lock=QLockFile(str(path)); lock.setStaleLockTime(0)
                if not lock.tryLock(0): raise RuntimeError('Close all RVC clients before clean uninstall')
                locks.append(lock)
        finally:
            for lock in locks: lock.unlock()
        remove_user_state(data)
    for relative in ('.env','audio-setup-pending','audio-defaults-before-install.json'):
        p=root/relative
        if p.exists() and not linked(p): p.unlink()
    configs=root/'configs'
    if configs.exists() and not linked(configs):
        for base, dirs, files in os.walk(configs, followlinks=False):
            dirs[:]=[d for d in dirs if not linked(Path(base)/d)]
            for name in files:
                p=Path(base)/name
                if p.suffix=='.json' and not linked(p): p.unlink()
    for base, dirs, files in os.walk(root, followlinks=False):
        dirs[:]=[d for d in dirs if not linked(Path(base)/d)]
        for name in list(dirs):
            if name=='__pycache__':
                remove_owned_tree(Path(base)/name, lambda p: p.suffix.lower() == '.pyc')
                dirs.remove(name)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--root',required=True)
    p.add_argument('--data',required=True)
    a=p.parse_args()
    clean(a.root,a.data)
