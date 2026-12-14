"""Give the Python-hosted window the same taskbar identity as its launcher."""
import ctypes
import subprocess
import sys
import uuid
from pathlib import Path
from rvc_ui_layout_prototype.app_environment import PROFILE

APP_USER_MODEL_ID = PROFILE.app_id
APP_NAME = PROFILE.name
TASKBAR_ICON_NAME = "app_icon_outlined.ico"


class GUID(ctypes.Structure):
    _fields_ = [("data", ctypes.c_ubyte * 16)]

    @classmethod
    def parse(cls, value):
        return cls.from_buffer_copy(uuid.UUID(value).bytes_le)


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", ctypes.c_uint32)]


class PROPVARIANT(ctypes.Structure):
    # A PROPVARIANT includes a counted-array union (16 bytes on Win64).
    _fields_ = [("vt", ctypes.c_ushort), ("reserved", ctypes.c_ushort * 3),
                ("data", ctypes.c_void_p * 2)]


def _check(hr):
    if hr < 0:
        raise OSError("Windows taskbar property failed: 0x%08X" % (hr & 0xFFFFFFFF))


def set_process_identity():
    if sys.platform == "win32":
        function = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
        function.argtypes = [ctypes.c_wchar_p]
        function.restype = ctypes.c_long
        _check(function(APP_USER_MODEL_ID))


def window_properties(project_root):
    root = Path(project_root).resolve()
    icon = root / "rvc_ui_layout_prototype" / TASKBAR_ICON_NAME
    if not icon.is_file():
        icon = root / "rvc_ui_layout_prototype" / "app_icon.ico"
    launcher = root / ("BlackwhaleRVC-Dev.exe" if PROFILE.development else "start.exe")
    if not PROFILE.development and (root / "BlackwhaleRVC.exe").is_file():
        launcher = root / "BlackwhaleRVC.exe"
    return (
        (2, subprocess.list2cmdline([str(launcher)])),
        (3, str(icon) + ",0"),
        (4, APP_NAME),
        (5, APP_USER_MODEL_ID),
    )


def set_window_identity(hwnd, project_root):
    if sys.platform != "win32":
        return
    iid = GUID.parse("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")
    store = ctypes.c_void_p()
    get_store = ctypes.windll.shell32.SHGetPropertyStoreForWindow
    get_store.argtypes = [ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
    get_store.restype = ctypes.c_long
    _check(get_store(int(hwnd), ctypes.byref(iid), ctypes.byref(store)))
    table = ctypes.cast(store, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    set_value = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p,
                                  ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT))(table[6])
    release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])
    try:
        # Relaunch properties must precede the explicit window AppUserModelID.
        for pid, text in window_properties(project_root):
            key = PROPERTYKEY(GUID.parse("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), pid)
            buffer = ctypes.create_unicode_buffer(text)
            value = PROPVARIANT()
            value.vt = 31  # VT_LPWSTR; SetValue copies this string.
            value.data[0] = ctypes.cast(buffer, ctypes.c_void_p).value
            _check(set_value(store, ctypes.byref(key), ctypes.byref(value)))
    finally:
        release(store)
