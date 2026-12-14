"""Replace Windows launcher icon resources, preserving a backup and executable code."""

import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
import shutil
import struct
import sys
import tempfile


def executable_sections(data):
    pe = struct.unpack_from("<I", data, 60)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        raise ValueError("Not a PE executable")
    count = struct.unpack_from("<H", data, pe + 6)[0]
    optional = struct.unpack_from("<H", data, pe + 20)[0]
    sections = {}
    for i in range(count):
        offset = pe + 24 + optional + i * 40
        size, start = struct.unpack_from("<II", data, offset + 16)
        flags = struct.unpack_from("<I", data, offset + 36)[0]
        if flags & 0x20000000:
            sections[data[offset:offset + 8]] = data[start:start + size]
    if not sections:
        raise ValueError("Executable code sections missing")
    return sections


def replace_icon(exe, icon):
    exe, icon = Path(exe).resolve(), Path(icon).resolve()
    raw = icon.read_bytes()
    reserved, kind, count = struct.unpack_from("<HHH", raw)
    if reserved or kind != 1 or not count or len(raw) < 6 + count * 16:
        raise ValueError("Invalid ICO directory")
    entries = []
    for i in range(count):
        entry = raw[6 + i * 16:22 + i * 16]
        size, offset = struct.unpack_from("<II", entry, 8)
        if not size or offset < 6 + count * 16 or offset + size > len(raw):
            raise ValueError("Invalid ICO image")
        entries.append((entry[:12], raw[offset:offset + size]))
    kernel = c.WinDLL("kernel32", use_last_error=True)
    name_cb = c.WINFUNCTYPE(w.BOOL, w.HMODULE, c.c_void_p, c.c_void_p, c.c_ssize_t)
    lang_cb = c.WINFUNCTYPE(w.BOOL, w.HMODULE, c.c_void_p, c.c_void_p, w.WORD, c.c_ssize_t)
    for name, args, result in (
        ("LoadLibraryExW", [w.LPCWSTR, w.HANDLE, w.DWORD], w.HMODULE),
        ("FreeLibrary", [w.HMODULE], w.BOOL),
        ("EnumResourceNamesW", [w.HMODULE, c.c_void_p, name_cb, c.c_ssize_t], w.BOOL),
        ("EnumResourceLanguagesW", [w.HMODULE, c.c_void_p, c.c_void_p, lang_cb, c.c_ssize_t], w.BOOL),
        ("BeginUpdateResourceW", [w.LPCWSTR, w.BOOL], w.HANDLE),
        ("UpdateResourceW", [w.HANDLE, c.c_void_p, c.c_void_p, w.WORD, c.c_void_p, w.DWORD], w.BOOL),
        ("EndUpdateResourceW", [w.HANDLE, w.BOOL], w.BOOL),
    ):
        fn = getattr(kernel, name)
        fn.argtypes, fn.restype = args, result

    def pointer(name):
        return name if isinstance(name, int) else c.cast(c.c_wchar_p(name), c.c_void_p)

    groups, ids = [], []
    module = kernel.LoadLibraryExW(str(exe), None, 2)
    if not module:
        raise c.WinError(c.get_last_error())
    try:
        def collect(module, typ, name, param):
            value = name if name <= 65535 else c.wstring_at(name)
            if typ == 3:
                if isinstance(value, int):
                    ids.append(value)
            else:
                languages = []
                callback = lang_cb(lambda m, t, n, lang, p: languages.append(lang) or True)
                if not kernel.EnumResourceLanguagesW(module, typ, name, callback, 0):
                    raise c.WinError(c.get_last_error())
                groups.extend((value, lang) for lang in languages)
            return True
        callback = name_cb(collect)
        for typ in (3, 14):
            if not kernel.EnumResourceNamesW(module, typ, callback, 0):
                error = c.get_last_error()
                if error not in (1812, 1813, 1814):
                    raise c.WinError(error)
    finally:
        kernel.FreeLibrary(module)
    first = max(ids, default=0) + 1
    if first + count > 65536:
        raise ValueError("Icon resource ID space exhausted")
    group = struct.pack("<HHH", 0, 1, count) + b"".join(
        header + struct.pack("<H", first + i) for i, (header, _) in enumerate(entries)
    )
    original = exe.read_bytes()
    code = executable_sections(original)
    backup = exe.with_name(exe.name + ".before-custom-icon.bak")
    if backup.exists():
        raise FileExistsError("Backup already exists; refusing to overwrite: " + str(backup))
    shutil.copy2(exe, backup)
    with tempfile.TemporaryDirectory(dir=str(exe.parent)) as directory:
        target = Path(directory) / exe.name
        shutil.copy2(exe, target)
        handle = kernel.BeginUpdateResourceW(str(target), False)
        if not handle:
            raise c.WinError(c.get_last_error())
        try:
            for name, language in groups or [(1, 0)]:
                for i, (_, payload) in enumerate(entries):
                    if not kernel.UpdateResourceW(handle, 3, first + i, language, payload, len(payload)):
                        raise c.WinError(c.get_last_error())
                if not kernel.UpdateResourceW(handle, 14, pointer(name), language, group, len(group)):
                    raise c.WinError(c.get_last_error())
        except BaseException:
            kernel.EndUpdateResourceW(handle, True)
            raise
        if not kernel.EndUpdateResourceW(handle, False):
            raise c.WinError(c.get_last_error())
        if executable_sections(target.read_bytes()) != code:
            raise RuntimeError("Executable code changed; original preserved")
        target.replace(exe)
    print("Updated:", exe)
    print("Backup:", backup)
    print("ICO images:", count, "Executable code: unchanged")


if __name__ == "__main__":
    replace_icon(*sys.argv[1:])
