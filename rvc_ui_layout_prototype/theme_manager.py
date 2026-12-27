"""One persisted light/dark theme for QSS and custom-painted controls.

No audio/device operations. Original styles are retained so toggling is lossless.
"""
import re
import sys
from PySide6.QtCore import QObject, QEvent, QTimer, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QWidget
import design_tokens

LIGHT = {k: v for k, v in vars(design_tokens).items()
         if isinstance(v, str) and re.fullmatch(r'#[0-9a-fA-F]{6}', v)}
DARK = dict(LIGHT, BG='#171E29', CARD='#171E29', CARD_2='#171E29',
            FIELD='#222C3B', BORDER='#3A475B', BORDER_2='#53647D',
            PRIMARY='#91A9D4', PRIMARY_LIGHT='#B1C4E5', PRIMARY_PRESSED='#6B8DC1',
            BUTTON_HOVER='#2A3950', BUTTON_PRESSED='#4A6387', BUTTON_PRESS_BORDER='#96B1D6',
            TEXT='#E7EDF7', TEXT_SECONDARY='#D2DCEB', TEXT_MUTED='#B5C4DA',
            PURPLE_DARK='#2C394E', PURPLE_TEXT='#91A9D4', WHITE='#171E29', ERROR_TEXT='#FFA397')
_manager = None


def is_dark():
    return bool(_manager and _manager.dark)


def current():
    return DARK if is_dark() else LIGHT


def _translate_css(css, dark):
    mapping = {LIGHT[key].lower(): value for key, value in DARK.items()}
    if not dark:
        mapping = {value.lower(): key for key, value in mapping.items()}
    css = re.sub(r'#[0-9a-fA-F]{6}\b', lambda m: mapping.get(m[0].lower(), m[0]), css)
    if dark:
        css = re.sub(r'rgba\(255,\s*255,\s*255,\s*[.0-9]+\)', DARK['BG'], css)
        css = re.sub(r'\bwhite\b', DARK['BG'], css, flags=re.I)
    return css


class ThemeManager(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.dark = False
        self.busy = False
        self.original_palette = QPalette(app.palette())
        app.installEventFilter(self)

    def _native_caption(self, widget):
        if widget.isWindow():
            from icon_assets import caption_icon
            widget.setWindowIcon(caption_icon())
        if (sys.platform != 'win32' or QApplication.platformName() != 'windows'
                or not widget.isWindow() or not widget.testAttribute(Qt.WA_WState_Created)):
            return
        import ctypes
        from ctypes import wintypes
        setter = ctypes.windll.dwmapi.DwmSetWindowAttribute
        setter.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        handle = int(widget.winId())
        signature = (handle, self.dark)
        if getattr(widget, '_native_caption_signature', None) == signature:
            return
        dark = ctypes.c_int(self.dark)
        setter(handle, 20, ctypes.byref(dark), 4)
        # Native dialog title bars also follow the selected app theme, not only
        # the Windows-wide appearance. Restore OS defaults in the light theme.
        for attribute, key in ((34, 'BORDER_2'), (35, 'BG'), (36, 'TEXT')):
            color = QColor(current()[key])
            value = ctypes.c_uint(color.red() | color.green()<<8 | color.blue()<<16 if self.dark else 0xFFFFFFFF)
            setter(handle, attribute, ctypes.byref(value), 4)
        widget._native_caption_signature = signature

    def _style(self, widget):
        css = widget.styleSheet()
        last = getattr(widget, '_theme_last_css', None)
        if css != last:
            # Newly constructed controls may already use the active tokens.
            widget._theme_light_css = _translate_css(css, False) if self.dark else css
        original = getattr(widget, '_theme_light_css', css)
        rendered = _translate_css(original, True) if self.dark else original
        widget._theme_last_css = rendered
        if css != rendered:
            widget.setStyleSheet(rendered)

    def eventFilter(self, watched, event):
        if not self.busy and isinstance(watched, QWidget) and event.type() in (
                QEvent.Polish, QEvent.StyleChange, QEvent.Show):
            self.busy = True
            try:
                self._style(watched)
                if event.type() == QEvent.Show:
                    self._native_caption(watched)
            finally:
                self.busy = False
        return False

    def apply(self, dark):
        app = QApplication.instance()
        self.busy = True
        try:
            # Capture styles under their previous theme before switching tokens.
            for widget in app.allWidgets():
                self._style(widget)
            self.dark = bool(dark)
            colors = current()
            for name in ('design_tokens', 'main_window', 'widgets', 'window_chrome', 'desktop_integration'):
                module = sys.modules.get(name)
                if module:
                    for key, value in colors.items():
                        if hasattr(module, key):
                            setattr(module, key, value)
            widgets = sys.modules.get('widgets')
            if widgets:
                widgets.AnimatedConvertButton.IDLE_COLOR = colors['PRIMARY']
            palette = QPalette(self.original_palette)
            for role, key in ((QPalette.Window, 'BG'), (QPalette.Base, 'FIELD'),
                              (QPalette.AlternateBase, 'PURPLE_DARK'), (QPalette.Button, 'FIELD'),
                              (QPalette.WindowText, 'TEXT'), (QPalette.Text, 'TEXT'),
                              (QPalette.ButtonText, 'TEXT'), (QPalette.Highlight, 'PRIMARY'),
                              (QPalette.HighlightedText, 'WHITE'), (QPalette.ToolTipBase, 'FIELD'),
                              (QPalette.ToolTipText, 'TEXT'), (QPalette.PlaceholderText, 'TEXT_MUTED')):
                palette.setColor(role, QColor(colors[key]))
            palette.setColor(QPalette.Disabled, QPalette.Text, QColor(colors['TEXT_MUTED']))
            palette.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(colors['TEXT_MUTED']))
            palette.setColor(QPalette.Link, QColor(colors['PRIMARY']))
            app.setPalette(palette)
            for widget in app.allWidgets():
                self._style(widget)
                self._native_caption(widget)
                if hasattr(widget, 'refresh_theme'):
                    widget.refresh_theme()
                widget.update()
        finally:
            self.busy = False


def set_dark(enabled):
    global _manager
    app = QApplication.instance()
    if _manager is None:
        _manager = ThemeManager(app)
    elif _manager.dark == bool(enabled):
        return
    _manager.apply(enabled)
