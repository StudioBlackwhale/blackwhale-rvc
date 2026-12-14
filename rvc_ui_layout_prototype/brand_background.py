"""Static, low-contrast watermark from the studio's original curve.

The two precolored source pixmaps are cached. No timers, filters, native windows or
mouse-catching overlay widgets are involved.
"""
from functools import lru_cache
from pathlib import Path
from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QWidget, QStyle, QStyleOption, QScrollArea
from theme_manager import is_dark

ASSET = Path(__file__).parent / 'brand' / 'whale-curve.png'
LIGHT_CURVE = '#DBE0E6'
DARK_CURVE = '#263040'


@lru_cache(maxsize=2)
def curve_pixmap(dark):
    name = 'whale-curve-dark.png' if dark else 'whale-curve-light.png'
    return QPixmap(str(ASSET.with_name(name)))


def curve_rect(bounds, aspect, scale=1.0):
    width = min(bounds.width() * .78, bounds.height() * .70 * aspect) * scale
    height = width / aspect
    return QRectF(bounds.center().x() - width / 2, bounds.center().y() - height / 2, width, height)


def paint_curve(painter, bounds, target=None):
    source = curve_pixmap(is_dark())
    if source.isNull() or bounds.isEmpty():
        return
    painter.save()
    painter.setClipRect(bounds, Qt.IntersectClip)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    # Fixed theme color, not a translucent wash. Only the original silhouette
    # mask and antialiased edge retain alpha.
    painter.setOpacity(1.0)
    target = curve_rect(bounds, source.width()/source.height()) if target is None else target
    if not target.isEmpty():
        painter.drawPixmap(target, source, QRectF(source.rect()))
    painter.restore()


class BrandSurface(QWidget):
    """Paint beneath child controls, within this content area's bounds only."""
    logo_scale = 1.0
    def curve_bounds(self):
        return QRectF(self.rect())

    def curve_target(self):
        source = curve_pixmap(is_dark())
        if source.isNull():
            return QRectF()
        bounds = self.curve_bounds()
        aspect = source.width()/source.height()
        return curve_rect(bounds, aspect, self.logo_scale)

    def paintEvent(self, event):
        option = QStyleOption()
        option.initFrom(self)
        painter = QPainter(self)
        self.style().drawPrimitive(QStyle.PE_Widget, option, painter, self)
        paint_curve(painter, self.curve_bounds(), self.curve_target())


class BrandScrollArea(QScrollArea):
    """Fixed viewport watermark underneath transparent, scrolling content."""
    def setWidget(self, widget):
        super().setWidget(widget)
        # QScrollArea otherwise turns this on and covers the viewport background.
        widget.setAutoFillBackground(False)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        paint_curve(painter, QRectF(self.viewport().rect()))

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        # A scrolled viewport may reuse old pixels; repaint the stationary art.
        self.viewport().update()
