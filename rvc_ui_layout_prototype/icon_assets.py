"""Precomposited branding assets. No per-frame alpha processing."""
from functools import lru_cache
from pathlib import Path
from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QIcon, QPixmap, QColor, QPainter

ROOT = Path(__file__).parent


@lru_cache(maxsize=2)
def application_icon(outlined=True):
    path = ROOT / ('app_icon_outlined.ico' if outlined else 'app_icon.ico')
    return QIcon(str(path if path.exists() else ROOT / 'app_icon.ico'))


def caption_icon():
    from theme_manager import is_dark
    return application_icon(is_dark())


@lru_cache(maxsize=2)
def caption_source(dark):
    return QPixmap(str(ROOT / ('app_icon_outlined.png' if dark else 'app_icon_caption.png')))


def caption_pixmap(ratio, canvas_size=30):
    """One scaling pass; the same 1px safety inset in main and mini headers."""
    from theme_manager import is_dark
    size = max(1, round(canvas_size * ratio))
    source = caption_source(is_dark())
    source = source.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    canvas = QPixmap(size, size)
    canvas.fill(Qt.transparent)
    painter = QPainter(canvas)
    painter.drawPixmap((size-source.width())//2, (size-source.height())//2, source)
    painter.end()
    canvas.setDevicePixelRatio(ratio)
    return canvas


@lru_cache(maxsize=32)
def placeholder_pixmap(size, dpr, dark):
    name = 'silhouette-dark.png' if dark else 'silhouette-light.png'
    pix = QPixmap(str(ROOT / 'brand' / name))
    pix = pix.scaled(round(size*dpr), round(size*dpr), Qt.KeepAspectRatio, Qt.SmoothTransformation)
    pix.setDevicePixelRatio(dpr)
    return pix


def paint_placeholder(painter, rect, clip_path, dpr):
    from theme_manager import is_dark
    dark = is_dark()
    painter.fillPath(clip_path, QColor('#2C394E' if dark else '#E9EDF3'))
    pix = placeholder_pixmap(max(1, round(min(rect.width(), rect.height())*.90)), round(dpr, 2), dark)
    painter.save()
    painter.setClipPath(clip_path)
    painter.drawPixmap(rect.center().x()-pix.width()/pix.devicePixelRatio()/2,
                       rect.center().y()-pix.height()/pix.devicePixelRatio()/2, pix)
    painter.restore()
