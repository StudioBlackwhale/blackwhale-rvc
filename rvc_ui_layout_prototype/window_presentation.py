"""Prepare native frame/theme while hidden; never pump events or sleep here."""
import sys
import logging
from PySide6.QtCore import QObject, QEvent, QTimer, Qt
from PySide6.QtWidgets import QDialog, QApplication
from shiboken6 import isValid

log = logging.getLogger(__name__)


def _dwm_attribute(window, attribute, enabled):
    if sys.platform != 'win32' or QApplication.platformName() != 'windows':
        return None
    import ctypes
    from ctypes import wintypes
    setter = ctypes.windll.dwmapi.DwmSetWindowAttribute
    setter.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    setter.restype = ctypes.c_long
    value = wintypes.BOOL(enabled)
    return setter(int(window.winId()), attribute, ctypes.byref(value), ctypes.sizeof(value))


def _prepare_surface(window):
    # winId() on an owned dialog must not promote sibling controls to HWNDs.
    # Native translucent avatar children otherwise mix with the mini backing
    # store at fractional DPI. Explicit native widgets remain native.
    QApplication.setAttribute(Qt.AA_DontCreateNativeWidgetSiblings, True)
    import theme_manager
    manager = theme_manager._manager
    if manager is not None:
        manager._style(window)
    window.ensurePolished()
    if window.layout() is not None:
        window.layout().activate()
    # Palette applies before the first native erase as well as Qt painting.
    window.setAutoFillBackground(True)
    window.winId()
    from icon_assets import caption_icon
    window.setWindowIcon(caption_icon())
    result = _dwm_attribute(window, 3, True)
    window._transition_disable_result = result
    if result not in (None, 0):
        log.warning('Window transition disable failed: %s %s', type(window).__name__, result)
    if manager is not None:
        manager._native_caption(window)


def dialog_height_limit(window):
    """Reserve the native caption even before Qt has created the frame."""
    parent = window.parentWidget()
    screen = parent.screen() if parent and not window.isVisible() else window.screen()
    if not screen:
        return 16777215
    frame_height = window.frameGeometry().height() - window.height()
    return max(1, screen.availableGeometry().height() - max(48, frame_height + 8))


def keep_dialog_visible(window):
    """A child gaining an error row or extra controls must keep its actions on screen."""
    if not window.isVisible() or not window.screen():
        return
    bounds = window.screen().availableGeometry().adjusted(4, 4, -4, -4)
    frame = window.frameGeometry()
    if not bounds.contains(frame):
        window.move(max(bounds.left(), min(frame.x(), bounds.right() + 1 - frame.width())),
                    max(bounds.top(), min(frame.y(), bounds.bottom() + 1 - frame.height())))


def prepare_window(window):
    if window.isVisible():
        return
    _prepare_surface(window)


class DialogPresentationPolicy(QObject):
    """Cloak top-level dialogs until their first real paint has returned.

    Qt sends Show before showing the platform window. Cover static file/message
    dialogs too, not just our subclasses. The watchdog is failure recovery, NOT
    the normal reveal trigger. Never processEvents or sleep in paint/show.
    """
    def eventFilter(self, window, event):
        if not isinstance(window, QDialog) or not window.isWindow():
            return False
        kind = event.type()
        if kind == QEvent.Show and not getattr(window, '_presentation_pending', False):
            _prepare_surface(window)
            window._presentation_generation = getattr(window, '_presentation_generation', 0) + 1
            generation = window._presentation_generation
            result = _dwm_attribute(window, 13, True)  # DWMWA_CLOAK
            window._presentation_pending = result == 0
            window._presentation_reveal_queued = False
            window._presentation_outcome = 'painting' if result == 0 else 'unsupported-or-failed'
            if result not in (None, 0):
                log.warning('Dialog cloak failed: %s %s', type(window).__name__, result)
            if result == 0:
                QTimer.singleShot(1500, window, lambda: self._reveal(window, generation, watchdog=True))
        elif kind == QEvent.Paint and getattr(window, '_presentation_pending', False):
            if not window._presentation_reveal_queued:
                window._presentation_reveal_queued = True
                generation = window._presentation_generation
                # Queued after the complete Qt paint/update stack, not inside paintEvent.
                QTimer.singleShot(0, window, lambda: self._reveal(window, generation))
        elif kind == QEvent.Hide:
            window._presentation_generation = getattr(window, '_presentation_generation', 0) + 1
            if getattr(window, '_presentation_pending', False):
                _dwm_attribute(window, 13, False)
                window._presentation_pending = False
        return False

    def _reveal(self, window, generation, watchdog=False):
        if (not isValid(window) or not getattr(window, '_presentation_pending', False)
                or generation != window._presentation_generation):
            return
        try:
            if not watchdog and window.isVisible():
                # Finish dirty child content synchronously, then flush outstanding
                # compositor work. Neither paint nor DwmFlush alone proves every
                # pixel: native repeated-open capture is part of acceptance testing.
                window.repaint()
                import ctypes
                result = ctypes.windll.dwmapi.DwmFlush()
                if result != 0:
                    log.warning('Dialog DwmFlush failed: %s', result)
        except Exception:
            log.exception('Dialog first-frame preparation failed')
        finally:
            result = _dwm_attribute(window, 13, False)
            window._presentation_pending = False
            window._presentation_outcome = 'watchdog' if watchdog else 'painted'
            if watchdog or result != 0:
                log.warning('Dialog reveal: %s outcome=%s result=%s', type(window).__name__, window._presentation_outcome, result)
            if result != 0:
                # A hidden modal must not lock the application. Close it instead.
                window.reject()


def install_presentation_policy():
    app = QApplication.instance()
    if not hasattr(app, '_dialog_presentation_policy'):
        app._dialog_presentation_policy = DialogPresentationPolicy(app)
        app.installEventFilter(app._dialog_presentation_policy)


class PreparedDialog(QDialog):
    def setVisible(self, visible):
        if visible and not self.isVisible():
            prepare_window(self)
        super().setVisible(visible)
