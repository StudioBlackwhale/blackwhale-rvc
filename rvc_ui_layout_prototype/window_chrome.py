"""A tall, centered caption; Windows still owns moving, resizing and snapping."""
import sys

from PySide6.QtCore import Qt, QEvent, QPoint, QRectF, QTimer, QSize, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QIcon, QPainterPath, QRegion, QPixmap
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QPushButton, QWidget, QMenu

from design_tokens import BG, TEXT, FIELD, BORDER_2, BUTTON_HOVER, BUTTON_PRESSED, PRIMARY
from file_dialog_style import NavigationIcon
from ui_i18n import LocalButton, tr
from widgets import RoundedMenu
from text_mode import text_mode_available

TITLE_HEIGHT = 42
BUTTON_WIDTH = 46
CORNER_RADIUS = 8
RESIZE_EDGE = 8
RESIZE_CORNER = 18
MODE_ARROW_INSET = 4
MODE_MENU_RIGHT_MARGIN = 6
MODE_TEXT_RIGHT_INSET = 24
MODES = (('realtime', 'リアルタイム'), ('file', 'ファイル変換'))


if sys.platform == 'win32':
    import ctypes
    from ctypes import wintypes

    class _TrackMouse(ctypes.Structure):
        _fields_ = [('cbSize', wintypes.DWORD), ('dwFlags', wintypes.DWORD),
                    ('hwndTrack', wintypes.HWND), ('dwHoverTime', wintypes.DWORD)]

    class _MonitorInfo(ctypes.Structure):
        _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', wintypes.RECT),
                    ('rcWork', wintypes.RECT), ('dwFlags', wintypes.DWORD)]

    # Keep our prototypes private. Native mouse and sizing events are hot paths.
    _user32 = ctypes.WinDLL('user32')
    _user32.IsZoomed.argtypes = [wintypes.HWND]
    _user32.IsZoomed.restype = wintypes.BOOL
    _user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    _user32.ScreenToClient.restype = wintypes.BOOL
    _user32.TrackMouseEvent.argtypes = [ctypes.POINTER(_TrackMouse)]
    _user32.TrackMouseEvent.restype = wintypes.BOOL
    _user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    _user32.MonitorFromWindow.restype = wintypes.HMONITOR
    _user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MonitorInfo)]
    _user32.GetMonitorInfoW.restype = wintypes.BOOL
    _user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.SendMessageW.restype = ctypes.c_ssize_t
    _user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    _user32.SetWindowPos.restype = wintypes.BOOL
    _get_style = getattr(_user32, 'GetWindowLongPtrW', _user32.GetWindowLongW)
    _get_style.argtypes = [wintypes.HWND, ctypes.c_int]
    _get_style.restype = ctypes.c_ssize_t
    _set_style = getattr(_user32, 'SetWindowLongPtrW', _user32.SetWindowLongW)
    _set_style.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    _set_style.restype = ctypes.c_ssize_t
    _set_dwm_attribute = ctypes.WinDLL('dwmapi').DwmSetWindowAttribute
    _set_dwm_attribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    _set_dwm_attribute.restype = ctypes.c_long


class ModeMenu(RoundedMenu):
    """Use alpha edges instead of a binary mask for this caption popup."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlag(Qt.FramelessWindowHint, True)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setStyleSheet(self.styleSheet() + ' QMenu { background: transparent; border: 1px solid transparent; }')

    def resizeEvent(self, event):
        QMenu.resizeEvent(self, event)

    def paintEvent(self, event):
        from theme_manager import current
        colors = current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(colors['BG']))
        painter.setPen(QPen(QColor(colors['BORDER_2']), 1))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 10, 10)
        painter.end()
        super().paintEvent(event)


class ModeButton(LocalButton):
    """Keep native menu behavior with distinct caption and arrow bounds."""
    def paintEvent(self, event):
        from theme_manager import current
        colors = current()
        color = colors['BORDER_2'] if not self.isEnabled() else colors['PRIMARY'] if self.underMouse() else colors['TEXT']
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QColor(color))
        painter.setFont(self.font())
        painter.drawText(self.rect().adjusted(8, 0, -MODE_TEXT_RIGHT_INSET, 0), Qt.AlignRight | Qt.AlignVCenter, self.text())
        right = self.width() - 1 - MODE_ARROW_INSET
        cy = self.height() / 2
        painter.setPen(QPen(QColor(color), 1.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        path = QPainterPath()
        path.moveTo(right - 8, cy - 2)
        path.lineTo(right - 4, cy + 2)
        path.lineTo(right, cy - 2)
        painter.drawPath(path)


class CaptionButton(QPushButton):
    def __init__(self, kind, parent):
        super().__init__(parent)
        self.kind = kind
        self.native_hover = False
        self.setObjectName('CaptionButton')
        source = {'Minimize': '最小化', 'Maximize': '最大化・元に戻す', 'Close': '閉じる'}[kind]
        self.setProperty('i18n_accessibleName', source)
        self.setAccessibleName(tr(source))
        self.setProperty('i18n_toolTip', source)
        self.setToolTip(tr(source))
        self.setFixedSize(BUTTON_WIDTH, TITLE_HEIGHT-1)
        self.setStyleSheet('QPushButton#CaptionButton { border: none; padding: 0; border-radius: 0; background: transparent; }')

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        hovered = self.underMouse() or self.native_hover or self.isDown()
        from theme_manager import current
        hover = current()['PURPLE_DARK']
        painter.fillRect(self.rect(), QColor('#C42B1C' if hovered and self.kind == 'Close' else hover if hovered else BG))
        painter.setPen(QPen(QColor('white' if hovered and self.kind == 'Close' else TEXT), 1.3))
        cx, cy = self.width() / 2, self.height() / 2
        if self.kind == 'Minimize':
            painter.drawLine(QPoint(int(cx-5), int(cy)), QPoint(int(cx+5), int(cy)))
        elif self.kind == 'Close':
            painter.drawLine(QPoint(int(cx-5), int(cy-5)), QPoint(int(cx+5), int(cy+5)))
            painter.drawLine(QPoint(int(cx-5), int(cy+5)), QPoint(int(cx+5), int(cy-5)))
        elif self.window().isMaximized():
            painter.drawRect(QRectF(cx-3, cy-6, 9, 9))
            painter.setBrush(QColor(hover if hovered else BG))
            painter.drawRect(QRectF(cx-6, cy-3, 9, 9))
        else:
            painter.drawRect(QRectF(cx-5, cy-5, 10, 10))


class TitleBar(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.setFixedHeight(TITLE_HEIGHT)
        self.setObjectName('TitleBar')
        self.setStyleSheet(f'QWidget#TitleBar {{ background: {BG}; border-bottom: 1px solid {BORDER_2}; }}')
        self.logo = QLabel(self)
        self.logo.setGeometry(14, 6, 30, 30)
        self.logo.setAlignment(Qt.AlignCenter)
        self.logo.setStyleSheet('background: transparent; border: none; padding: 0; margin: 0;')
        self.logo.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.title = QLabel(window.windowTitle(), self)
        self.title.setAlignment(Qt.AlignCenter)
        self.title.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.title.setStyleSheet(f'color: {TEXT}; font-size: 15px; font-weight: 600; background: transparent;')
        self.minimize = CaptionButton('Minimize', self)
        self.maximize = CaptionButton('Maximize', self)
        self.close_button = CaptionButton('Close', self)
        self.minimize.clicked.connect(window.showMinimized)
        self.maximize.clicked.connect(self.toggle_maximized)
        # Always use the existing close event / tray policy, never force quit.
        self.close_button.clicked.connect(window.close)
        from ui_i18n import LocalButton
        self.settings_button = LocalButton('', self)
        self.settings_button.setObjectName('program_settings_button')
        self.settings_button.setGeometry(20, 7, 28, 28)
        self.settings_button.setToolTip('詳細設定')
        self.settings_button.setProperty('i18n_accessibleName', '詳細設定')
        self.settings_button.setAccessibleName(tr('詳細設定'))
        self.settings_button.setCursor(Qt.PointingHandCursor)
        self.settings_button.setIconSize(QSize(18, 18))
        self.settings_button.clicked.connect(window.open_program_settings)
        self.mini_button = LocalButton('', self)
        self.mini_button.setGeometry(56, 7, 28, 28)
        self._refresh_mini_icon()
        self.mini_button.setIconSize(QSize(16, 16))
        self.mini_button.setToolTip('ミニモード')
        self.mini_button.setProperty('i18n_accessibleName', 'ミニモード')
        self.mini_button.setAccessibleName(tr('ミニモード'))
        self.mini_button.setCursor(Qt.PointingHandCursor)
        self.mini_button.setStyleSheet(f'QPushButton {{ color: {TEXT}; background: {FIELD}; border: 1px solid {BORDER_2}; border-radius: 7px; padding: 2px 8px; font-size: 12px; }} QPushButton:hover {{ border-color: {TEXT}; }}')
        self.mini_button.clicked.connect(window.toggle_mini_mode)
        self.file_button = ModeButton('リアルタイム', self)
        self.file_button.setObjectName('file_mode_button')
        self.file_button.setToolTip('変換モードを選択')
        self.file_button.setCursor(Qt.PointingHandCursor)
        self.file_button.setStyleSheet(
            f'QPushButton {{ color: {TEXT}; background: transparent; border: none;'
            ' padding: 2px 24px 2px 8px; font-size: 14px; text-align: right; }'
            f' QPushButton:hover {{ color: {PRIMARY}; }}'
            f' QPushButton:disabled {{ color: {BORDER_2}; }}'
            ' QPushButton::menu-indicator { subcontrol-origin: padding;'
            f' subcontrol-position: right center; right: {MODE_ARROW_INSET}px; width: 8px; height: 8px; }}')
        self.mode_menu = ModeMenu(self.file_button)
        self.mode_menu.installEventFilter(self)
        self.modes = MODES
        if text_mode_available():
            self.modes += (('text', 'Text to RVC'),)
        self.mode_actions = {}
        for mode, text in self.modes:
            action = self.mode_menu.addAction(text)
            action.setCheckable(True)
            action.triggered.connect(lambda checked=False, mode=mode: self._select_mode(mode))
            self.mode_actions[mode] = action
        self.file_button.setMenu(self.mode_menu)
        self.mode_menu.aboutToShow.connect(self.sync_mode_menu)
        self.sync_mode_menu()
        self.mini_button.setStyleSheet(self.mini_button.styleSheet()
                                      + f' QPushButton:disabled {{ color: {BORDER_2}; }}')
        self.mini_button.setStyleSheet(self.mini_button.styleSheet() + ' QPushButton { padding: 0; }')
        self.settings_button.setStyleSheet(self.mini_button.styleSheet()
            + f' QPushButton:hover {{ background: {BUTTON_HOVER}; }}'
              f' QPushButton:pressed {{ background: {BUTTON_PRESSED}; }}'
              f' QPushButton:disabled {{ background: {FIELD}; }}')
        window.windowTitleChanged.connect(self._title_changed)
        window.windowIconChanged.connect(self.set_icon)
        self.set_icon(window.windowIcon() if not window.windowIcon().isNull() else QApplication.windowIcon())

    def set_icon(self, icon):
        from icon_assets import caption_pixmap
        self._icon = icon
        self.logo.setPixmap(caption_pixmap(self.devicePixelRatioF()))

    def sync_mode_menu(self):
        from ui_i18n import tr
        active = ('text' if getattr(self.window(), '_text_mode', False) else
                  'file' if getattr(self.window(), '_file_mode', False) else 'realtime')
        self.file_button.setText(dict(self.modes)[active])
        for mode, text in self.modes:
            self.mode_actions[mode].setText(tr(text))
            self.mode_actions[mode].setChecked(mode == active)

    def _select_mode(self, mode):
        self.window().select_conversion_mode(mode)
        # Switching can be cancelled. The check follows the actual mode.
        self.sync_mode_menu()
        self._layout_caption()

    def mode_arrow_right(self):
        return self.file_button.mapToGlobal(QPoint(self.file_button.width() - 1 - MODE_ARROW_INSET, 0)).x()

    def eventFilter(self, watched, event):
        if watched is getattr(self, 'mode_menu', None) and event.type() == QEvent.Show:
            # QPushButton computes the vertical popup placement; only realign X.
            menu = self.mode_menu
            bounds = self.file_button.screen().availableGeometry()
            x = self.mode_arrow_right() + MODE_MENU_RIGHT_MARGIN - menu.width() + 1
            x = max(bounds.left(), min(x, bounds.right() - menu.width() + 1))
            menu.move(x, menu.y())
        return super().eventFilter(watched, event)

    def refresh_theme(self):
        self.set_icon(self._icon)
        self._refresh_mini_icon()
        self.update()

    def _refresh_mini_icon(self):
        self.mini_button.setIcon(QIcon(NavigationIcon('mini')))
        self.settings_button.setIcon(QIcon(NavigationIcon('settings')))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(BG))
        painter.setPen(QColor(BORDER_2))
        painter.drawLine(0, self.height()-1, self.width(), self.height()-1)

    def toggle_maximized(self):
        self.window().request_toggle_maximized()

    def _title_changed(self, text):
        self.title.setText(text)
        self._layout_caption()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_caption()

    def _layout_caption(self):
        reserved = BUTTON_WIDTH * 3
        mini = self.mini_button.geometry()
        from ui_i18n import tr
        width = max(self.file_button.fontMetrics().horizontalAdvance(tr(text))
                    for _, text in self.modes) + 38
        self.file_button.setGeometry(self.width() - reserved - 12 - width,
                                     mini.y(), width, mini.height())
        left_bound = mini.right() + 1 + 12 + 37
        right_bound = self.file_button.x() - 16
        available = max(0, right_bound - left_bound)
        full_title = self.window().windowTitle()
        title = full_title
        metrics = self.title.fontMetrics()
        if metrics.horizontalAdvance(title) + 4 > available and " [DEV " in title:
            title = title.partition(" [DEV ")[0] + " [DEV]"
        title = metrics.elidedText(title, Qt.ElideRight, max(0, available - 4))
        if self.title.text() != title:
            self.title.setText(title)
        self.title.setAccessibleName(full_title)
        title_width = min(self.title.sizeHint().width()+4, available)
        left = max(left_bound, min((self.width()-title_width)//2, right_bound-title_width))
        self.title.setGeometry(left, 0, title_width, TITLE_HEIGHT)
        self.logo.move(left-37, 6)
        # Keep the mode selector between the title and native caption buttons.
        for index, button in enumerate((self.minimize, self.maximize, self.close_button)):
            button.move(self.width()-reserved+index*BUTTON_WIDTH, 0)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.window().windowHandle():
            self.window().windowHandle().startSystemMove()
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.toggle_maximized()
            event.accept()


class ChromeWindow(QMainWindow):
    """Keep WS_CAPTION/THICKFRAME and replace only the non-client painting.

    Native hit testing preserves drag-to-snap, resize edges, caption double-click,
    the system menu and Windows 11 maximize hover. Non-Windows test runs use a
    frameless Qt window with the same buttons and geometry.
    """
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._custom_chrome = True
        # Tell Qt there are no *external* frame margins. Keeping Qt's native
        # caption margins would grow the restored client size by 16 px each time.
        self.setWindowFlag(Qt.FramelessWindowHint, True)
        self._toggle_pending = False

    def request_toggle_maximized(self):
        """Caption double-click and button share one deferred native command.

        Never mix Qt showNormal with Windows' default caption maximize route.
        Defer out of the mouse/native-event stack to avoid reentrant NCCALCSIZE.
        """
        if self._toggle_pending:
            return
        self._toggle_pending = True
        QTimer.singleShot(0, self, self._toggle_maximized_once)

    def _toggle_maximized_once(self):
        try:
            if sys.platform == 'win32' and QApplication.platformName() == 'windows':
                handle = int(self.winId())
                command = 0xF120 if _user32.IsZoomed(handle) else 0xF030
                _user32.SendMessageW(handle, 0x0112, command, 0)
            else:
                self.showNormal() if self.isMaximized() else self.showMaximized()
        finally:
            self._toggle_pending = False

    def _update_corner_mask(self):
        if sys.platform == 'win32' and QApplication.platformName() == 'windows' and sys.getwindowsversion().build >= 22000:
            # A binary QRegion creates stair-steps and prevents DWM smoothing.
            # Let Windows 11 render its regular ~8 DIP rounded window corners.
            self.clearMask()
            preference = ctypes.c_int(2)
            self._native_rounding_result = _set_dwm_attribute(
                int(self.winId()), 33, ctypes.byref(preference), ctypes.sizeof(preference))
            return
        if self.isMaximized() or self.isFullScreen():
            self.clearMask()
        else:
            path = QPainterPath()
            path.addRoundedRect(QRectF(self.rect()), CORNER_RADIUS, CORNER_RADIUS)
            self.setMask(QRegion(path.toFillPolygon().toPolygon()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_corner_mask()

    def _prepare_native_frame(self):
        if sys.platform == 'win32' and QApplication.platformName() == 'windows':
            handle = int(self.winId())
            style = _get_style(handle, -16)
            # Native frame capabilities without native frame painting.
            desired = style | 0x00C00000 | 0x00040000 | 0x00080000 | 0x00030000
            if style != desired:
                _set_style(handle, -16, desired)
                _user32.SetWindowPos(handle, None, 0, 0, 0, 0, 0x0037)
        self._update_corner_mask()

    def setVisible(self, visible):
        if visible and not self.isVisible():
            from window_presentation import prepare_window
            prepare_window(self)
            self._prepare_native_frame()
        super().setVisible(visible)

    def showEvent(self, event):
        super().showEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange and hasattr(self, 'title_bar'):
            self.title_bar.maximize.update()
            QTimer.singleShot(0, self, self._update_corner_mask)

    nativePointerLeftClient = Signal()

    def nativeEvent(self, event_type, message):
        if sys.platform == 'win32' and getattr(self, '_custom_chrome', False):
            msg = wintypes.MSG.from_address(int(message))
            if msg.message in (0x0085, 0x00AE, 0x00AF):  # Native caption paint
                return True, 0
            if msg.message == 0x0086:  # WM_NCACTIVATE: all caption painting is ours
                return True, 1
            if hasattr(self, 'title_bar'):
                button = self.title_bar.maximize
                if msg.message == 0x00A3 and msg.wParam in (2, 9):  # WM_NCLBUTTONDBLCLK
                    self.request_toggle_maximized()
                    return True, 0  # Never also let DefWindowProc toggle it.
                if msg.message == 0x00A0:  # WM_NCMOUSEMOVE
                    self.nativePointerLeftClient.emit()
                    button.native_hover = msg.wParam == 9
                    button.update()
                    tracking = _TrackMouse(ctypes.sizeof(_TrackMouse), 0x12, msg.hWnd, 0)
                    _user32.TrackMouseEvent(ctypes.byref(tracking))
                    return True, 0
                if msg.message == 0x02A2:  # WM_NCMOUSELEAVE
                    self.nativePointerLeftClient.emit()
                    button.native_hover = False
                    button.setDown(False)
                    self._caption_max_pressed = False
                    button.update()
                    return True, 0
                if msg.message == 0x00A1 and msg.wParam == 9:
                    self._caption_max_pressed = True
                    button.setDown(True)
                    return True, 0
                if msg.message == 0x00A2 and msg.wParam == 9:
                    pressed = getattr(self, '_caption_max_pressed', False)
                    self._caption_max_pressed = False
                    button.setDown(False)
                    if pressed:
                        self.title_bar.toggle_maximized()
                    return True, 0
            if msg.message == 0x0083 and msg.wParam:  # WM_NCCALCSIZE
                rect = wintypes.RECT.from_address(msg.lParam)
                if _user32.IsZoomed(msg.hWnd):
                    # The maximized outer frame extends beyond the work area.
                    info = _MonitorInfo()
                    info.cbSize = ctypes.sizeof(info)
                    monitor = _user32.MonitorFromWindow(msg.hWnd, 2)
                    if _user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                        work = info.rcWork
                        # IsZoomed can still describe the OLD state during a
                        # restore. Only trim a proposed rectangle that actually
                        # covers the work area; never expand a restored rectangle.
                        if (rect.left <= work.left and rect.top <= work.top
                                and rect.right >= work.right and rect.bottom >= work.bottom):
                            rect.left, rect.top = work.left, work.top
                            rect.right, rect.bottom = work.right, work.bottom
                return True, 0
            if msg.message == 0x0084 and hasattr(self, 'title_bar'):  # WM_NCHITTEST
                x = ctypes.c_short(msg.lParam & 0xffff).value
                y = ctypes.c_short((msg.lParam >> 16) & 0xffff).value
                point = wintypes.POINT(x, y)
                _user32.ScreenToClient(msg.hWnd, ctypes.byref(point))
                ratio = self.devicePixelRatioF()
                local = QPoint(round(point.x/ratio), round(point.y/ratio))
                hit = self.caption_hit_test(local)
                return True, hit
        return super().nativeEvent(event_type, message)

    def caption_hit_test(self, point):
        x, y, w, h = point.x(), point.y(), self.width(), self.height()
        if not self.isMaximized():
            # Corners get a generous independent square before edge testing.
            # Coordinates have already been converted from screen pixels to DIP.
            if x < RESIZE_CORNER and y < RESIZE_CORNER: return 13
            if x >= w-RESIZE_CORNER and y < RESIZE_CORNER: return 14
            if x < RESIZE_CORNER and y >= h-RESIZE_CORNER: return 16
            if x >= w-RESIZE_CORNER and y >= h-RESIZE_CORNER: return 17
            left, right, top, bottom = x < RESIZE_EDGE, x >= w-RESIZE_EDGE, y < RESIZE_EDGE, y >= h-RESIZE_EDGE
            if left: return 10
            if right: return 11
            if top: return 12
            if bottom: return 15
        bar = self.title_bar
        local = bar.mapFrom(self, point)
        if bar.rect().contains(local):
            if any(control.geometry().contains(local) for control in
                   (bar.settings_button, bar.mini_button, bar.file_button)):
                return 1
            if bar.maximize.geometry().contains(local):
                return 9  # HTMAXBUTTON: native maximize and Windows 11 snap menu
            if bar.minimize.geometry().contains(local) or bar.close_button.geometry().contains(local):
                return 1
            return 2  # HTCAPTION
        return 1
