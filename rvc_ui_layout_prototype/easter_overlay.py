"""A silent, dismissible in-window Easter egg; never opens another native window."""
from pathlib import Path
import random
from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QWidget


class EasterOverlay(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.setAccessibleName('Studio Blackwhale — Esc')
        self._previous_focus = None
        self._pixmaps = {}
        parent.installEventFilter(self)
        self.hide()

    def reveal(self):
        if self.isVisible():
            return
        self._previous_focus = self.window().focusWidget()
        self.glasses = random.randrange(100) < 6
        name = 'easter-glasses.png' if self.glasses else 'easter-normal.png'
        if name not in self._pixmaps:
            self._pixmaps[name] = QPixmap(str(Path(__file__).parent/'brand'/name))
        self._original = self._pixmaps[name]
        if self._original.isNull():
            return
        self.setGeometry(self.parentWidget().rect())
        self._scale()
        self.show()
        self.raise_()
        self.setFocus(Qt.OtherFocusReason)

    def _scale(self):
        if hasattr(self, '_original'):
            ratio = self.devicePixelRatioF()
            self._scaled = self._original.scaled(round(self.width()*ratio), round(self.height()*ratio),
                                                Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            self._scaled.setDevicePixelRatio(ratio)

    def resizeEvent(self, event):
        self._scale()
        super().resizeEvent(event)

    def eventFilter(self, obj, event):
        if obj is self.parentWidget() and event.type() == QEvent.Resize:
            self.setGeometry(obj.rect())
        return False

    def dismiss(self):
        self.hide()
        from shiboken6 import isValid
        if self._previous_focus is not None and isValid(self._previous_focus):
            self._previous_focus.setFocus(Qt.OtherFocusReason)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.dismiss()
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.dismiss()
        # Do not tab through or activate the covered Save/Cancel controls.
        event.accept()

    def focusNextPrevChild(self, next):
        return False

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.black)
        pix = self._scaled
        painter.drawPixmap(round((self.width()-pix.width()/pix.devicePixelRatio())/2),
                           round((self.height()-pix.height()/pix.devicePixelRatio())/2), pix)
