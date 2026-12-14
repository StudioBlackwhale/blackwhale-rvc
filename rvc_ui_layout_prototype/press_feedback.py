"""Minimum visual press duration, without delaying or changing button actions."""
from PySide6.QtCore import QObject, QTimer, QEvent, Qt
from PySide6.QtWidgets import QPushButton, QStyle, QStyleOptionButton, QStylePainter

PRESS_FEEDBACK_MS = 120


class PressFeedback(QObject):
    def __init__(self, button):
        super().__init__(button)
        self.button = button
        self.held = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(PRESS_FEEDBACK_MS)
        self.timer.timeout.connect(self.clear)
        button.pressed.connect(self.begin)
        button.installEventFilter(self)

    def begin(self):
        self.held = True
        self.timer.start()
        self.button.update()

    def clear(self):
        self.timer.stop()
        self.held = False
        self.button.update()

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Hide, QEvent.Leave) or (
                event.type() == QEvent.EnabledChange and not obj.isEnabled()):
            self.clear()
        return False


class FeedbackButton(QPushButton):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._press_feedback = PressFeedback(self)
        self.setProperty('keyboardFocus', False)

    def _set_keyboard_focus(self, enabled):
        if bool(self.property('keyboardFocus')) == bool(enabled):
            return
        self.setProperty('keyboardFocus', bool(enabled))
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def focusInEvent(self, event):
        if event.reason() != Qt.ActiveWindowFocusReason:
            self._set_keyboard_focus(event.reason() in (
                Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason))
        super().focusInEvent(event)

    def mousePressEvent(self, event):
        self._set_keyboard_focus(False)
        super().mousePressEvent(event)

    def paintEvent(self, event):
        option = QStyleOptionButton()
        self.initStyleOption(option)
        if not self.property('keyboardFocus'):
            option.state &= ~QStyle.State_HasFocus
        if self._press_feedback.held and self.isEnabled():
            option.state |= QStyle.State_Sunken
        painter = QStylePainter(self)
        painter.drawControl(QStyle.CE_PushButton, option)
