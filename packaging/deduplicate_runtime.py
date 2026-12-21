"""Offline, reversible hard links for two pinned groups in the 4.0 embedded runtime.

Run with a separate interpreter and the application closed. Keep the journal outside
the installation. Restore independent copies before any in-place package updates.
No paths in an existing journal are ever used to select a file to write.
"""
import argparse
import base64
from collections import Counter
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import uuid


# The import names are fixed by the original wheel, independent of the actual Redist hash.
_VC = "a4c2229bdc2a2a630acdc095b4d86008e5c3e3bc7773174354f3da4f5beb9cde"
_PATHS = (
    ("59d325227321d52b9a523ea401ce6787a5d59f78229a0ff3a6f124e5d3445685", 652136, ("faiss_cpu.libs/msvcp140.dll",) + tuple(
        f"{p}.libs/msvcp140-{_VC[:32]}.dll" for p in ("ml_dtypes", "numpy", "onnx", "soxr"))),
    ("22cc81486ba1c97a21051c73da123ed5d7f0fb607359bd0115b30cd313231239", 1138653,
     ("torch/_VF.pyi", "torch/_C/_VariableFunctions.pyi")),
)
GROUPS = tuple((digest, size, tuple("Lib/site-packages/" + p for p in paths))
               for digest, size, paths in _PATHS)


def _plain(path, directory=False):
    if not path.is_absolute() or ".." in path.parts or path.drive.startswith("\\\\"):
        raise ValueError(f"Absolute local path required: {path}")
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"Redirected path: {part}")
    if not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode) or path.resolve() != path:
        raise ValueError(f"Unexpected file type or alias: {path}")
    return info


def _idle(runtime):
    if os.name != "nt":
        return
    # Avoid starting anything from the target Python installation. Check for mapped
    # hosts and Python scripts, alternate streams, or different permissions.
    script = r"""
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
$base=$env:BW_LINK_APP + '\'
foreach ($p in Get-CimInstance Win32_Process) {
    if ($p.ProcessId -eq [int]$env:BW_LINK_PID) {continue}
    if (($p.ExecutablePath -and $p.ExecutablePath.StartsWith($base,[StringComparison]::OrdinalIgnoreCase)) -or
        ($p.Name -like 'python*' -and $p.CommandLine -and
         $p.CommandLine.Replace('/','\').IndexOf($base,[StringComparison]::OrdinalIgnoreCase) -ge 0)) {
        throw "Application is running ($($p.ProcessId))"
    }
}
foreach ($group in (ConvertFrom-Json $env:BW_LINK_GROUPS)) {
    $acl=$null
    foreach ($path in $group.files) {
        if (@(Get-Item -LiteralPath $path -Stream '*').Count -ne 1) {throw "Extra data stream at $path"}
        $sddl=(Get-Acl -LiteralPath $path).Sddl
        if (!$sddl -or ($acl -and $acl -ne $sddl)) {throw "Different access control at $path"}
        $acl=$sddl
    }
}
"""
    groups = [{"files": [str(runtime / name) for name in paths]} for _, _, paths in GROUPS]
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    env = dict(os.environ, PSModulePath=str(shell.parent / "Modules"),
               BW_LINK_APP=str(runtime.parent), BW_LINK_PID=str(os.getpid()),
               BW_LINK_GROUPS=json.dumps(groups, ensure_ascii=False))
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    result = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                            env=env, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=35)
    if result.returncode:
        raise RuntimeError(f"Application or file metadata check failed ({result.returncode}) "
                           + result.stderr.decode("utf8", "replace")[:900])


@contextmanager
def _lock(runtime):
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateMutexW
        create.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        create.restype = wintypes.HANDLE
        key = hashlib.sha256(str(runtime).casefold().encode()).hexdigest()
        h = create(None, False, "Local\\BlackwhaleRuntimeLink-" + key)
        if not h:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if ctypes.get_last_error() == 183:
                raise RuntimeError("Another transaction exists")
            yield
        finally:
            kernel.CloseHandle(wintypes.HANDLE(h))
    else:
        import fcntl
        fd = os.open(runtime, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)


def _save(path, state, phase):
    state["phase"] = phase
    tmp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
    with tmp.open("x", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _read(path, digest, size, reference):
    info = _plain(path)
    if info.st_size != size or getattr(info, "st_file_attributes", 0) & 1:
        raise ValueError(f"Unexpected size or read-only file: {path}")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest or (reference is not None and data != reference):
        raise ValueError(f"Content changed: {path}")
    return info, data


def _staging(path, token):
    return path.with_name(f".bw-link-{token}-{path.name}.tmp")


def _inspect(runtime, state=None):
    """Accept either atomic outcome during recovery, but no third file identity."""
    seen, counts, snapshot = Counter(), {}, {}
    saved = state["files"] if state else {}
    pending = []
    links = savings = 0
    for digest, size, names in GROUPS:
        master = reference = None
        for name in names:
            path = runtime / name
            info, data = _read(path, digest, size, reference)
            uid = (info.st_dev, info.st_ino)
            if not info.st_ino:
                raise ValueError("File identity unavailable")
            if reference is None:
                master, reference = uid, data
            linked = name != names[0] and uid == master
            if linked:
                links += 1
                savings += size
            if state:
                item = saved[names[0] if linked else name]
                if (item["mtime"] != info.st_mtime_ns or
                        (name == names[0] or state["phase"] in ("applying", "linked"))
                        and item["id"] != list(uid)):
                    raise ValueError(f"File changed outside transaction: {path}")
                temp = _staging(path, state["token"])
                if os.path.lexists(temp):
                    temp_info = _plain(temp)
                    temp_id = (temp_info.st_dev, temp_info.st_ino)
                    if name == names[0] or state["phase"] not in ("applying", "restoring"):
                        raise ValueError(f"Unexpected pending file: {temp}")
                    if temp_id == master:
                        seen[master] += 1
                    elif (state["phase"] != "restoring" or temp_info.st_nlink != 1
                          or temp_info.st_size > size or not data.startswith(temp.read_bytes())):
                        raise ValueError(f"Unknown pending file: {temp}")
                    pending.append(temp)
            snapshot[name] = {"id": list(uid), "mtime": info.st_mtime_ns}
            seen[uid] += 1
            counts[uid] = info.st_nlink
            if seen[uid] != 1 and uid != master:
                raise ValueError("Untracked hard link")
    if counts != dict(seen) or (not state and links):
        raise ValueError("Unexpected pre-existing or external hard links")
    return snapshot, links, savings, pending


def _replace(runtime, name, source, state, linking):
    path = runtime / name
    temp = _staging(path, state["token"])
    if linking:
        os.link(source, temp)
    else:
        with temp.open("xb") as f:
            f.write(source.read_bytes())
            f.flush()
            os.fsync(f.fileno())
        stamp = state["files"][name]["mtime"]
        os.utime(temp, ns=(stamp, stamp))
    _plain(temp)
    if temp.read_bytes() != source.read_bytes():
        raise ValueError(f"Temporary file mismatch: {temp}")
    # Re-read every target before committing this single atomic replacement.
    _inspect(runtime, state)
    os.replace(temp, path)


def run(action, runtime, journal):
    runtime, journal = Path(runtime), Path(journal)
    _plain(runtime, directory=True)
    _plain(journal.parent, directory=True)
    if (runtime.name.casefold() != "runtime" or journal.suffix.casefold() != ".json"
            or journal.is_relative_to(runtime.parent) or ":" in journal.name):
        raise ValueError("Use a runtime directory and a separate external JSON journal")
    if any(Path(p).resolve().is_relative_to(runtime) for p in (sys.executable, sys.base_prefix)):
        raise ValueError("Run from another Python installation")
    with _lock(runtime):
        state = None
        if os.path.lexists(journal):
            if _plain(journal).st_nlink != 1:
                raise ValueError("Journal must be independent")
            state = json.loads(journal.read_text("utf-8"))
            if (state["runtime"] != str(runtime) or state["version"] != 1
                    or not re.fullmatch("[0-9a-f]{32}", state["token"])
                    or state["phase"] not in ("applying", "linked", "restoring", "restored")):
                raise ValueError("Unexpected journal")
        elif action not in ("plan", "apply"):
            raise ValueError("No recoverable transaction")
        files, links, savings, pending = _inspect(runtime, state)
        expected = sum(len(names) - 1 for _, _, names in GROUPS)
        maximum = sum(size * (len(names) - 1) for _, size, names in GROUPS)
        phase = state["phase"] if state else "independent"
        if phase in ("linked", "restored") and links != (expected if phase == "linked" else 0):
            raise ValueError("Journal and file identities disagree")
        if action == "verify" and phase not in ("linked", "restored"):
            raise ValueError(f"Incomplete {phase} transaction")
        if action in ("apply", "restore"):
            linking = action == "apply"
            if phase == "restoring" and linking:
                raise ValueError("Finish restoration first")
            _idle(runtime)
            if not state or phase == "restored":
                state = dict(version=1, runtime=str(runtime), token=uuid.uuid4().hex, files=files)
            for temp in pending:
                _plain(temp)
                temp.unlink()
            _save(journal, state, "applying" if linking else "restoring")
            for _, _, names in GROUPS:
                source = runtime / names[0]
                for name in names[1:]:
                    if source.samefile(runtime / name) != linking:
                        _replace(runtime, name, source, state, linking)
            _, links, savings, pending = _inspect(runtime, state)
            if links != (expected if linking else 0) or pending:
                raise ValueError("Final verification failed")
            phase = "linked" if linking else "restored"
            _save(journal, state, phase)
        return dict(phase=phase, linked_files=links, distinct_files=len(files) - links,
                    shared_bytes=savings, eligible_bytes=maximum, pending=len(pending))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "apply", "verify", "restore"))
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--journal", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.action, args.runtime, args.journal)))


if __name__ == "__main__":
    main()
