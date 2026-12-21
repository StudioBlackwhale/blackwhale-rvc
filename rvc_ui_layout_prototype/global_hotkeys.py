"""Windows thread-scoped global hotkeys; no keyboard hook or polling loop."""

import ctypes
from ctypes import wintypes
import itertools
import sys

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid


_ids = itertools.count(0x2000)
WM_HOTKEY = 0x0312


def parse_hotkey(text):
    if not isinstance(text, str):
        raise ValueError("ホットキーの形式が正しくありません。")
    if not text.strip():
        return "", 0, 0
    sequence = QKeySequence.fromString(text, QKeySequence.PortableText)
    if sequence.count() != 1:
        raise ValueError("ホットキーは1つの組み合わせで指定してください。")
    combination = sequence[0]
    key = combination.key().value
    modifiers = combination.keyboardModifiers().value
    ctrl, alt, shift = (Qt.ControlModifier.value, Qt.AltModifier.value, Qt.ShiftModifier.value)
    if not modifiers & (ctrl | alt) or modifiers & ~(ctrl | alt | shift):
        raise ValueError("Ctrl または Alt と、英数字・F1～F24を組み合わせてください。")
    if ord("A") <= key <= ord("Z") or ord("0") <= key <= ord("9"):
        vk = key
    elif Qt.Key_F1.value <= key <= Qt.Key_F24.value and key != Qt.Key_F12.value:
        vk = 0x70 + key - Qt.Key_F1.value
    else:
        raise ValueError("英数字・F1～F24を使用してください。F12は使用できません。")
    native_modifiers = (2 if modifiers & ctrl else 0) | (1 if modifiers & alt else 0) | (4 if modifiers & shift else 0)
    return sequence.toString(QKeySequence.PortableText), native_modifiers, vk


class WindowsHotkeyApi:
    def __init__(self):
        self.user32 = ctypes.WinDLL("user32", use_last_error=True) if sys.platform == "win32" else None
        if self.user32:
            self.user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
            self.user32.RegisterHotKey.restype = wintypes.BOOL
            self.user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
            self.user32.UnregisterHotKey.restype = wintypes.BOOL

    def register(self, identifier, modifiers, vk):
        if self.user32 is None:
            raise ValueError("グローバルホットキーはWindowsでのみ使用できます。")
        if not self.user32.RegisterHotKey(None, identifier, modifiers | 0x4000, vk):
            raise ValueError("ホットキーを登録できません。他のアプリとの競合を確認してください。")

    def unregister(self, identifier):
        if self.user32:
            self.user32.UnregisterHotKey(None, identifier)


class _NativeFilter(QAbstractNativeEventFilter):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner

    def nativeEventFilter(self, event_type, message):
        if bytes(event_type) in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and self.owner.dispatch(int(msg.wParam)):
                return True, 0
        return False, 0


class GlobalHotkeys(QObject):
    activated = Signal(str)

    def __init__(self, parent=None, api=None, inert_while_paused=False):
        super().__init__(parent)
        self.api = api if api is not None else WindowsHotkeyApi()
        self.bindings = {}
        self.registered = set()
        self.suspended = False
        self.paused = False
        self.inert_while_paused = bool(inert_while_paused)
        self.errors = {}
        self.closed = False
        self.filter = _NativeFilter(self)
        QApplication.instance().installNativeEventFilter(self.filter)
        QApplication.instance().aboutToQuit.connect(self.close)
        if parent is not None:
            parent.destroyed.connect(self.close)

    def assign(self, model_id, text, commit=lambda text: None):
        """Reserve first, persist second, release old last; failures keep old binding."""
        if self.closed:
            raise ValueError("ホットキーは終了しています。")
        normalized, modifiers, vk = parse_hotkey(text)
        old = self.bindings.get(model_id)
        for other_id, binding in self.bindings.items():
            if other_id != model_id and binding[1] == normalized:
                raise ValueError("このホットキーは別のモデルに設定されています。")
        if old and old[1] == normalized and old[0] in self.registered:
            commit(normalized)
            self.errors.pop(model_id, None)
            return
        identifier = None
        if normalized:
            identifier = next(_ids)
            if identifier > 0xBFFF:
                raise ValueError("ホットキーの登録上限です。アプリを再起動してください。")
            if not (self.inert_while_paused and self.paused):
                self.api.register(identifier, modifiers, vk)
                self.registered.add(identifier)
        try:
            commit(normalized)
        except Exception:
            if identifier is not None:
                self.api.unregister(identifier)
                self.registered.discard(identifier)
            raise
        self.remove(model_id)
        if identifier is not None:
            self.bindings[model_id] = (identifier, normalized)
            if self.paused and model_id != "app:pause" and identifier in self.registered:
                self.api.unregister(identifier)
                self.registered.discard(identifier)

    def replace_all(self, values, commit=lambda values: None):
        """Validate/reserve an entire map, with rollback on conflict or disk failure."""
        if self.closed:
            raise ValueError("ホットキーは終了しています。")
        parsed = {key: parse_hotkey(value) for key, value in values.items()}
        names = [value[0] for value in parsed.values() if value[0]]
        if len(names) != len(set(names)):
            raise ValueError("このホットキーは既に使用されています。")
        old = self.bindings.copy()
        was_suspended = self.suspended
        self.suspend()
        candidates = {}
        try:
            for key, (name, modifiers, vk) in parsed.items():
                if not name:
                    continue
                identifier = next(_ids)
                if identifier > 0xBFFF:
                    raise ValueError("ホットキーの登録上限です。アプリを再起動してください。")
                if not (self.inert_while_paused and self.paused):
                    self.api.register(identifier, modifiers, vk)
                    self.registered.add(identifier)
                candidates[key] = (identifier, name)
            commit({key: value[0] for key, value in parsed.items()})
        except Exception:
            self.suspend()
            self.bindings = old
            if not was_suspended:
                self.resume()
            raise
        self.suspend()
        self.bindings = candidates
        self.errors.clear()
        if not was_suspended:
            self.resume()

    def set_paused(self, paused):
        was_suspended = self.suspended
        self.suspend()
        self.paused = bool(paused)
        if not was_suspended:
            self.resume()

    def load(self, presets):
        for preset in presets:
            if preset.get("id") and preset.get("hotkey"):
                try:
                    self.assign(preset["id"], preset["hotkey"])
                except ValueError as exc:
                    self.errors[preset["id"]] = str(exc)

    def remove(self, model_id):
        old = self.bindings.pop(model_id, None)
        if old and old[0] in self.registered:
            self.api.unregister(old[0])
            self.registered.discard(old[0])
        self.errors.pop(model_id, None)

    def dispatch(self, identifier):
        if not self.closed and not self.suspended and identifier in self.registered:
            for model_id, binding in self.bindings.items():
                if binding[0] == identifier:
                    self.activated.emit(model_id)
                    return True
        return False

    def suspend(self):
        self.suspended = True
        for identifier in self.registered:
            self.api.unregister(identifier)
        self.registered.clear()

    def resume(self):
        if self.closed:
            return
        for model_id, (identifier, text) in self.bindings.items():
            if self.paused and (self.inert_while_paused or model_id != "app:pause"):
                continue
            if identifier not in self.registered:
                try:
                    _, modifiers, vk = parse_hotkey(text)
                    self.api.register(identifier, modifiers, vk)
                    self.registered.add(identifier)
                    self.errors.pop(model_id, None)
                except ValueError as exc:
                    self.errors[model_id] = str(exc)
        self.suspended = False

    def close(self, *args):
        if self.closed:
            return
        self.closed = True
        for model_id in list(self.bindings):
            self.remove(model_id)
        # The parent may be destroyed after the application itself.
        app = QApplication.instance()
        if app is not None and isValid(app) and not QApplication.closingDown():
            app.removeNativeEventFilter(self.filter)
