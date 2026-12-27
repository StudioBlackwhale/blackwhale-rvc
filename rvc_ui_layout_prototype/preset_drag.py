"""Drag reordering for existing preset cards, with insertion feedback and scrolling."""
from PySide6.QtCore import Qt, QMimeData, QTimer, Signal, QPointF, QRectF
from PySide6.QtGui import QColor, QCursor, QDrag, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QApplication, QWidget, QGridLayout, QScrollArea
from ui_i18n import tr
from widgets import PresetCard
from design_tokens import PRIMARY

MIME = "application/x-newrvc-model"


class ModelMenuButton(QAbstractButton):
    """One visible menu affordance. Keyboard users can still use the card itself."""
    def __init__(self, card):
        super().__init__(card)
        self.setObjectName("ModelMenuButton")
        self.setFixedSize(24, 24)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setProperty("i18n_accessibleName", "モデルのメニュー")
        self.setProperty("i18n_toolTip", "モデルのメニュー")
        self.setAccessibleName(tr("モデルのメニュー"))
        self.setToolTip(tr("モデルのメニュー"))
        self.move(card.width() - self.width() - 1, card.AVATAR_Y + card.AVATAR_SIZE - self.height())
        self.clicked.connect(self._show_menu)

    def _show_menu(self):
        self.parentWidget().customContextMenuRequested.emit(self.geometry().bottomLeft())

    def paintEvent(self, event):
        from theme_manager import current
        colors = current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        fill = "PRIMARY" if self.isDown() else "BUTTON_HOVER" if self.underMouse() else "CARD"
        painter.setBrush(QColor(colors[fill]))
        painter.setPen(QPen(QColor(colors["PRIMARY"] if self.underMouse() else colors["BORDER_2"]), 1))
        painter.drawEllipse(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(colors["WHITE" if self.isDown() else "TEXT"]))
        for x in (7, 12, 17):
            painter.drawEllipse(QPointF(x, 12), 1.5, 1.5)

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)


class DragPresetCard(PresetCard):
    reordered = Signal(str, str, bool)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName(self.name_label.toolTip())
        self._press_position = None
        self._drop_target = None
        self.dragging = False
        for child in self.findChildren(QWidget):
            child.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.menu_button = ModelMenuButton(self)
        self.menu_button.setVisible(self.avatar_widget.selected)

    def fit_height(self, height):
        """Keep two complete rows, including titles and the 24 px menu target."""
        if height == self.height():
            return
        self.setFixedHeight(height)
        size = self.AVATAR_SIZE - (self.CARD_HEIGHT - height)
        self.avatar_widget.setFixedSize(size, size)
        self.avatar_widget.move((self.width() - size) // 2, self.AVATAR_Y)
        self.name_label.move(0, self.AVATAR_Y + size + 3)
        self.menu_button.move(min(self.width() - self.menu_button.width() - 1,
                                  self.avatar_widget.geometry().right() - self.menu_button.width() // 2),
                              self.AVATAR_Y + size - self.menu_button.height())

    def set_selected(self, selected):
        super().set_selected(selected)
        self.menu_button.setVisible(selected)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        parent = self.parentWidget()
        while parent is not None and not isinstance(parent, QScrollArea):
            parent = parent.parentWidget()
        if parent is not None:
            parent.ensureWidgetVisible(self, 0, 0)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.hasFocus():
            from theme_manager import current
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(QPen(QColor(current()['PRIMARY']), 2))
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 8, 8)

    def keyPressEvent(self, event):
        key, modifiers = event.key(), event.modifiers() & ~Qt.KeypadModifier
        if ((key == Qt.Key_Menu and modifiers == Qt.NoModifier)
                or (key == Qt.Key_F10 and modifiers == Qt.ShiftModifier)):
            event.accept()
            if not event.isAutoRepeat():
                self.customContextMenuRequested.emit(self.rect().center())
            return
        if modifiers == Qt.NoModifier and key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            event.accept()
            if not event.isAutoRepeat():
                self.clicked.emit(self.preset_id)
            return
        # Moving focus must not load the model. Use the live grid after a resize.
        directions = {Qt.Key_Left: (0, -1), Qt.Key_Right: (0, 1),
                      Qt.Key_Up: (-1, 0), Qt.Key_Down: (1, 0)}
        if modifiers == Qt.NoModifier and key in directions and self.parentWidget():
            grid = self.parentWidget().layout()
            if isinstance(grid, QGridLayout) and grid.indexOf(self) >= 0:
                row, col, _, _ = grid.getItemPosition(grid.indexOf(self))
                dr, dc = directions[key]
                item = grid.itemAtPosition(row + dr, col + dc)
                target = item.widget() if item else None
                if isinstance(target, DragPresetCard) and target.isEnabled() and target.isVisible():
                    target.setFocus(Qt.TabFocusReason)
                event.accept()
                return
        super().keyPressEvent(event)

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
