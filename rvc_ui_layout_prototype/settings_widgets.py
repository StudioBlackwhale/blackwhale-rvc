"""Shared settings frames and branding; never changes model/audio state."""
from pathlib import Path
from PySide6.QtCore import Qt, QSize, QRectF, Signal, QEvent
import time
from PySide6.QtGui import QPainter, QPainterPath, QPixmap, QColor, QDesktopServices, QPalette, QPen, QBrush
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (QFrame, QVBoxLayout, QTabBar, QAbstractButton, QLabel, QSizePolicy,
                              QTableWidget, QStyledItemDelegate, QStyleOptionViewItem, QStyle)
from theme_manager import current, is_dark
from ui_i18n import tr


class InlineErrorLabel(QLabel):
    """Keep a status row stable and retain the full text for hover and assistive tools."""
    def __init__(self, parent=None, *, elide_mode=Qt.ElideRight):
        super().__init__(parent)
        self._elide_mode = elide_mode
        self._full_text = ''
        self._source_text = ''
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setFixedHeight(40)

    def setText(self, text):
        self._source_text = str(text)
        self.retranslate()

    def retranslate(self):
        self._full_text = tr(self._source_text)
        self.setProperty('i18n_toolTip', self._source_text)
        self.setToolTip(self._full_text)
        self.setAccessibleName(self._full_text)
        self._fit_text()

    def _fit_text(self):
        line = ' '.join(self._full_text.splitlines())
        super().setText(self.fontMetrics().elidedText(line, self._elide_mode, max(0, self.width())))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_text()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange) and hasattr(self, '_full_text'):
            self._fit_text()


class BackupRowDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        table = self.parent()
        colors = current()
        selected = bool(option.state & QStyle.State_Selected)
        hover = index.row() == table.hover_row
        background = ('#354B6B' if is_dark() else '#DEE7F4') if selected else colors['FIELD'] if hover else colors['BG']
        painter.save()
        painter.fillRect(option.rect, QColor(background))
        opt = QStyleOptionViewItem(option)
        opt.state &= ~(QStyle.State_Selected | QStyle.State_MouseOver | QStyle.State_HasFocus)
        opt.backgroundBrush = QBrush(Qt.NoBrush)
        opt.palette.setColor(QPalette.Text, QColor(colors['TEXT']))
        if selected:
            opt.font.setBold(True)
        super().paint(painter, opt, index)
        accent = hover and not selected
        painter.setPen(QPen(QColor(colors['PRIMARY'] if accent else colors['BORDER']),
                            1))
        painter.drawLine(option.rect.bottomLeft(), option.rect.bottomRight())
        if selected and index.column() == 0:
            painter.setPen(QPen(QColor(colors['PRIMARY']), 2))
            painter.drawLine(option.rect.topLeft(), option.rect.bottomLeft())
        painter.restore()


class BackupTable(QTableWidget):
    def __init__(self, columns=3):
        super().__init__(0, columns)
        self.hover_row = -1
        self.setItemDelegate(BackupRowDelegate(self))

    def mouseMoveEvent(self, event):
        row = self.indexAt(event.position().toPoint()).row()
        if row != self.hover_row:
            self.hover_row = row
            self.viewport().update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self.hover_row = -1
        self.viewport().update()
        super().leaveEvent(event)


class EqualTabBar(QTabBar):
    STYLE = """
            QTabBar::tab { background: #E9EDF3; color: #4B596D; padding: 6px 14px; border: none; }
            QTabBar::tab:selected { background: #202F49; color: white; }
            QTabBar::tab:first { border-top-left-radius: 8px; border-bottom-left-radius: 8px; }
            QTabBar::tab:last { border-top-right-radius: 8px; border-bottom-right-radius: 8px; }
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDrawBase(False)

    def tabSizeHint(self, index):
        width = max((self.fontMetrics().horizontalAdvance(self.tabText(i)) for i in range(self.count())), default=60)
        return QSize(max(92, width + 28), max(32, self.fontMetrics().height() + 12))


class TableFrame(QFrame):
    """Inset the viewport so it cannot erase the anti-aliased outer corners."""
    def __init__(self, table):
        super().__init__()
        self.setObjectName('RoundedTableFrame')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(0)
        layout.addWidget(table)
        table.setFrameShape(QFrame.NoFrame)
        table.setObjectName('SettingsTable')
        table.setMouseTracking(True)
        table.viewport().setMouseTracking(True)


class StudioLogo(QAbstractButton):
    easter_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(340, 108)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName('Studio Blackwhale — X @StudioKokugei')
        self.setToolTip('https://x.com/StudioKokugei')
        self.clicked.connect(lambda: QDesktopServices.openUrl(QUrl('https://x.com/StudioKokugei')))
        self._right_clicks = 0
        self._last_right_click = 0.0
        folder = Path(__file__).parent/'brand'
        self._logos = {False: QPixmap(str(folder/'studio-light.png')),
                       True: QPixmap(str(folder/'studio-dark.png'))}
        # Optimized copies preserve the original artboard. Display its logo area,
        # not the large empty print margins; both variants share this rectangle.
        self._logos = {key: pix.copy(40, 280, 1120, 350) if not pix.isNull() else pix
                       for key, pix in self._logos.items()}

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()), 8, 8)
        painter.setClipPath(clip)
        painter.fillRect(self.rect(), QColor('#000000' if is_dark() else '#FFFFFF'))
        pixmap = self._logos[is_dark()]
        if not pixmap.isNull():
            scaled = pixmap.scaled(self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            painter.drawPixmap((self.width()-scaled.width())//2, (self.height()-scaled.height())//2, scaled)

    def refresh_theme(self):
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.RightButton and self.rect().contains(event.position().toPoint()):
            now = time.monotonic()
            self._right_clicks = self._right_clicks + 1 if now-self._last_right_click < 2.0 else 1
            self._last_right_click = now
            if self._right_clicks == 6:
                self._right_clicks = 0
                self.easter_requested.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)
