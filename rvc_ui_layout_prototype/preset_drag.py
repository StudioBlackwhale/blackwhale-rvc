"""Drag reordering for existing preset cards, with insertion feedback and scrolling."""
from PySide6.QtCore import Qt, QMimeData, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QDrag, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget, QScrollArea
from widgets import PresetCard
from design_tokens import PRIMARY

MIME = "application/x-newrvc-model"


class DragPresetCard(PresetCard):
    reordered = Signal(str, str, bool)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._press_position = None
        self._drop_target = None
        self.dragging = False
        for child in self.findChildren(QWidget):
            child.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press_position = event.position().toPoint()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        pressed = self._press_position
        self._press_position = None
        if event.button() == Qt.LeftButton and pressed is not None:
            if self.rect().contains(event.position().toPoint()):
                self.clicked.emit(self.preset_id)
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event):
        if (self._press_position is None or not event.buttons() & Qt.LeftButton
                or (event.position().toPoint() - self._press_position).manhattanLength() < QApplication.startDragDistance()):
            super().mouseMoveEvent(event)
            return
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(MIME, self.preset_id.encode("utf-8"))
        drag.setMimeData(mime)
        drag.setPixmap(self.grab())
        drag.setHotSpot(self._press_position)
        self._press_position = None
        self._drop_target = None
        self.dragging = True
        try:
            result = drag.exec(Qt.MoveAction)
        finally:
            self.dragging = False
            self.parentWidget().clear_drop_indicator()
            drag.deleteLater()
        # Defer rebuilding cards until the native drag loop has returned.
        if result == Qt.MoveAction and self._drop_target is not None:
            target, after = self._drop_target
            self.reordered.emit(self.preset_id, target, after)


class PresetGrid(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self._target = None
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setInterval(50)
        self._scroll_timer.timeout.connect(self._scroll_drag)

    def _internal_drag(self, event):
        source = event.source()
        return (isinstance(source, DragPresetCard) and source.parentWidget() is self
                and event.mimeData().hasFormat(MIME))

    def target_at(self, position):
        cards = sorted(self.findChildren(DragPresetCard, options=Qt.FindDirectChildrenOnly), key=lambda card: card.card_index)
        if not cards:
            return None
        if position.y() > cards[-1].geometry().bottom():
            return cards[-1], True
        if position.y() < cards[0].geometry().top():
            return cards[0], False
        target = min(cards, key=lambda card: (position.x() - card.geometry().center().x()) ** 2
                     + (position.y() - card.geometry().center().y()) ** 2)
        return target, position.x() >= target.geometry().center().x()

    def dragEnterEvent(self, event):
        if self._internal_drag(event):
            event.setDropAction(Qt.MoveAction)
            event.accept()
            self._scroll_timer.start()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self._internal_drag(event):
            self._target = self.target_at(event.position().toPoint())
            self.update()
            event.setDropAction(Qt.MoveAction)
            event.accept()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self.clear_drop_indicator()
        event.accept()

    def dropEvent(self, event):
        if self._internal_drag(event):
            target = self.target_at(event.position().toPoint())
            if target:
                event.source()._drop_target = (target[0].preset_id, target[1])
                event.setDropAction(Qt.MoveAction)
                event.accept()
        else:
            event.ignore()
        self.clear_drop_indicator()

    def clear_drop_indicator(self):
        self._scroll_timer.stop()
        self._target = None
        self.update()

    def _scroll_drag(self):
        viewport = self.parentWidget()
        area = viewport.parentWidget() if viewport else None
        if not isinstance(area, QScrollArea):
            return
        y = viewport.mapFromGlobal(QCursor.pos()).y()
        step = -16 if y < 28 else 16 if y >= viewport.height() - 28 else 0
        if step:
            bar = area.verticalScrollBar()
            bar.setValue(bar.value() + step)
            self._target = self.target_at(self.mapFromGlobal(QCursor.pos()))
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._target:
            card, after = self._target
            rect = card.geometry()
            x = rect.right() + 3 if after else rect.left() - 3
            painter = QPainter(self)
            painter.setPen(QPen(QColor(PRIMARY), 3))
            painter.drawLine(x, rect.top(), x, rect.bottom())
