"""UI-only interaction styling and transient, localized save confirmation."""
from PySide6.QtCore import Qt, QTimer, QRect, QPointF, QSize
from PySide6.QtGui import QIcon, QIconEngine, QPainter, QPainterPath, QPen, QPixmap, QColor
from ui_i18n import LocalButton


def button_feedback_style():
    from theme_manager import current
    c = current()
    kinds = ('Outlined', 'MutedOutlined', 'Purple', 'PurpleLow', 'DialogOutlined')
    selectors = [selector for kind in kinds for selector in
                 (f'QPushButton#{kind}', f'QPushButton[buttonKind="{kind}"]')]
    def state(suffix):
        return ', '.join(selector + suffix for selector in selectors)
    return f'''
        {state(':hover:enabled')} {{ background: {c['BUTTON_HOVER']}; border-color: {c['BORDER_2']}; color: {c['TEXT']}; }}
        {state(':pressed:enabled')} {{ background: {c['BUTTON_PRESSED']}; border-color: {c['BUTTON_PRESS_BORDER']}; color: {c['TEXT']}; }}
        {state('[keyboardFocus="true"]:focus:enabled')} {{ border-color: {c['BUTTON_PRESS_BORDER']}; }}
        QPushButton[routeToggle="true"]:pressed:enabled {{ background: {c['BUTTON_PRESSED']}; border-color: {c['BUTTON_PRESS_BORDER']}; color: {c['TEXT']}; }}
        QPushButton[routeToggle="true"]:checked:pressed:enabled {{ background: {c['PRIMARY_PRESSED']}; border-color: {c['PRIMARY_PRESSED']}; color: {c['WHITE']}; }}
        QPushButton#DialogDanger:hover:enabled {{ background: {c['BUTTON_HOVER']}; }}
        QPushButton#DialogDanger:pressed:enabled {{ background: {c['BUTTON_PRESSED']}; }}
    '''


class CheckIconEngine(QIconEngine):
    """Rounded vector strokes, independent of font glyphs and screen scale."""
    def __init__(self, foreground='TEXT'):
        super().__init__()
        self.foreground = foreground

    def clone(self):
        return CheckIconEngine(self.foreground)

    def paint(self, painter, rect, mode, state):
        from theme_manager import current
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(rect.x(), rect.y())
        painter.scale(rect.width() / 16.0, rect.height() / 16.0)
        key = 'TEXT_MUTED' if mode == QIcon.Disabled else self.foreground
        pen = QPen(QColor(current()[key]), 1.9, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)
        path = QPainterPath(QPointF(3, 8))
        path.lineTo(6.5, 11.5)
        path.lineTo(13, 4.5)
        painter.drawPath(path)
        painter.restore()

    def pixmap(self, size, mode, state):
        pixmap = QPixmap(size)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        self.paint(painter, QRect(0, 0, size.width(), size.height()), mode, state)
        painter.end()
        return pixmap


class SaveFeedbackButton(LocalButton):
    def __init__(self, parent=None):
        super().__init__('設定を保存', parent)
        self.setProperty('buttonKind', 'Outlined')
        self.setIconSize(QSize(14, 14))
        self.setFixedHeight(32)
        self._saved = False
        self._feedback_timer = QTimer(self)
        self._feedback_timer.setSingleShot(True)
        self._feedback_timer.setInterval(1000)
        self._feedback_timer.timeout.connect(self.reset_feedback)

    def show_saved(self):
        self._saved = True
        self.setText('保存完了')
        self.refresh_theme()
        self._feedback_timer.start()

    def reset_feedback(self):
        self._feedback_timer.stop()
        if not self._saved:
            return
        self._saved = False
        self.setIcon(QIcon())
        self.setText('設定を保存')

    def refresh_theme(self):
        # New icon key invalidates Qt's cached pixmaps after a theme switch.
        if self._saved:
            self.setIcon(QIcon(CheckIconEngine()))
