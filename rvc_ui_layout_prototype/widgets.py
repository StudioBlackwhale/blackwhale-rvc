from PySide6.QtCore import Qt
import os
from pathlib import Path
from button_feedback import CheckIconEngine, button_feedback_style
from press_feedback import PressFeedback
from numeric_fields import IntegerField, DecimalField
from window_presentation import PreparedDialog as QDialog, dialog_height_limit
from ui_i18n import (LocalLabel as QLabel, LocalButton as QPushButton,
                     LocalCheckBox as QCheckBox, LocalRadioButton as QRadioButton,
                     LocalizedText, tr, retranslate_tree, font_family)

from PySide6.QtCore import QEasingCurve, QEvent, QPropertyAnimation, Property, QPoint, QPointF, QRectF, QSize, QSignalBlocker, Signal, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRegion, QCursor
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QAbstractSpinBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QKeySequenceEdit,
    QMenu,
    QScrollArea,
    QScrollBar,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStyle,
    QStyleOptionComboBox,
    QVBoxLayout,
    QWidget,
)

from design_tokens import (
    BORDER,
    BORDER_2,
    CARD,
    CARD_2,
    ERROR_TEXT,
    FIELD,
    FONT_FAMILY,
    PRIMARY,
    PRIMARY_LIGHT,
    PRIMARY_PRESSED,
    PURPLE_DARK,
    PURPLE_TEXT,
    TEXT,
    TEXT_MUTED,
    TEXT_SECONDARY,
    WHITE,
)


class ShortcutEdit(QKeySequenceEdit):
    """One stable rounded field; Qt's internal line edit only draws its text."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFixedHeight(40)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.findChild(QLineEdit).installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.FocusIn, QEvent.FocusOut):
            self.update()
        return super().eventFilter(obj, event)

    def paintEvent(self, event):
        from theme_manager import current
        colors = current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        focused = self.hasFocus() or self.findChild(QLineEdit).hasFocus()
        painter.setPen(QPen(QColor(colors['PRIMARY'] if focused else colors['BORDER']), 1))
        painter.setBrush(QColor(colors['FIELD']))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 10, 10)


def paint_refresh_mark(painter, bounds, color):
    """Font-independent, clockwise near-circle with rounded tips and joins."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.translate(bounds.x(), bounds.y())
    painter.scale(bounds.width() / 32.0, bounds.height() / 32.0)
    pen = QPen(QColor(color), 3.6)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)
    arc = QPainterPath()
    ring = QRectF(4, 4, 24, 24)
    arc.arcMoveTo(ring, -35)
    arc.arcTo(ring, -35, -285)
    painter.drawPath(arc)
    head = QPainterPath()
    head.moveTo(28, 4)
    head.lineTo(28, 13)
    head.lineTo(19, 13)
    head.closeSubpath()
    pen.setWidthF(2.0)
    painter.setPen(pen)
    painter.setBrush(QColor(color))
    painter.drawPath(head)
    painter.restore()


class RefreshButton(QPushButton):
    def __init__(self, parent=None):
        super().__init__("", parent)
        self.setFixedSize(28, 28)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        color = PRIMARY if self.isEnabled() else TEXT_MUTED
        # Flush right: the glyph's right edge lines up with the field borders below.
        paint_refresh_mark(painter, QRectF(self.width() - 19 - 1,
                                         (self.height() - 19) / 2, 19, 19), color)


class MuteButton(QAbstractButton):
    """Small borderless speaker toggle; checked means muted (waves become an X)."""

    SIZE = 30  # generous hit target without enlarging the painted speaker
    WIDTH = 32
    GLYPH_WIDTH = 15.5
    GLYPH_LEFT = 8  # keep the glyph centred within the padded hit target

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(self.WIDTH, self.SIZE)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setProperty("muteButton", True)

    def paintEvent(self, event):
        from theme_manager import current
        colors = current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if (self.underMouse() and self.isEnabled()) or self.hasFocus():
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(colors['FIELD']))
            painter.drawRoundedRect(QRectF(self.rect()), 6, 6)
        ink = QColor(colors['TEXT_SECONDARY'] if self.isEnabled() else colors['TEXT_MUTED'])
        cx, cy = self.GLYPH_LEFT + 4.0, self.height() / 2
        self.paint_speaker(painter, cx, cy, ink, self.isChecked())

    @staticmethod
    def paint_speaker(painter, cx, cy, ink, muted=False):
        """Shared filled speaker and three-wave glyph for audio and mini controls."""
        speaker = QPainterPath()
        speaker.moveTo(cx - 4, cy - 2.5)
        speaker.lineTo(cx - 1.5, cy - 2.5)
        speaker.lineTo(cx + 2, cy - 6)
        speaker.lineTo(cx + 2, cy + 6)
        speaker.lineTo(cx - 1.5, cy + 2.5)
        speaker.lineTo(cx - 4, cy + 2.5)
        speaker.closeSubpath()
        painter.setPen(Qt.NoPen)
        painter.setBrush(ink)
        painter.drawPath(speaker)
        pen = QPen(ink, 1.4)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        if muted:
            painter.drawLine(QPointF(cx + 5, cy - 3), QPointF(cx + 11, cy + 3))
            painter.drawLine(QPointF(cx + 11, cy - 3), QPointF(cx + 5, cy + 3))
        else:
            for radius in (3.5, 6.5, 9.5):
                painter.drawArc(QRectF(cx + 2 - radius, cy - radius, radius * 2, radius * 2), -45 * 16, 90 * 16)

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)


class WaveLogo(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(38, 32)
        self.setAttribute(Qt.WA_TranslucentBackground)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor(PRIMARY), 5)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        heights = [18, 26, 30, 24, 18]
        for index, height in enumerate(heights):
            x = 4 + index * 7
            y = (self.height() - height) / 2
            painter.drawLine(int(x), int(y), int(x), int(y + height))


def popup_menu_style():
    from design_tokens import BG
    return f"""
        QMenu {{ background: {BG}; color: {TEXT}; border: 1px solid {BORDER_2}; border-radius: 10px;
                 padding: 8px; font-family: '{font_family()}'; font-size: 13px; font-weight: 400; }}
        QMenu::item {{ padding: 9px 12px 9px 10px; min-width: 0px; border-radius: 6px; }}
        QMenu::item:selected {{ background: {PRIMARY_LIGHT}; color: {WHITE}; }}
        QMenu::item:disabled {{ color: {TEXT_MUTED}; background: {BG}; }}
        QMenu::separator {{ height: 1px; background: {BORDER_2}; margin: 5px 8px; }}
        QMenu::indicator {{ width: 16px; height: 16px; margin-left: 10px; }}
    """


class RoundedMenu(QMenu):
    """Content-sized native actions/checkmarks with truly rounded popup bounds."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet(popup_menu_style())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 10, 10)
        self.setMask(QRegion(path.toFillPolygon().toPolygon()))


def label(text, name="Text", align=Qt.AlignLeft | Qt.AlignVCenter):
    item = QLabel(text)
    item.setObjectName(name)
    item.setAlignment(align)
    return item


def settings_detail_hint(text):
    item = label(text, "SettingsHint")
    item.setWordWrap(True)
    item.setStyleSheet("QLabel#SettingsHint { border-left: 2px solid #DFE4EC; padding-left: 10px; font-size: 11px; }")
    return item


def card(name="Card", fixed_height=None):
    frame = QFrame()
    frame.setObjectName(name)
    frame.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed if fixed_height else QSizePolicy.Expanding)
    if fixed_height:
        frame.setFixedHeight(fixed_height)
    return frame


def button(text, kind="", fixed_width=None, fixed_height=34, enabled=True):
    item = QPushButton(text)
    item.setToolTip(text)
    if kind:
        item.setObjectName(kind)
        item.setProperty("buttonKind", kind)
    item.setEnabled(enabled)
    item.setCursor(Qt.PointingHandCursor if enabled else Qt.ArrowCursor)
    item.setFixedHeight(fixed_height)
    if fixed_width:
        item.setFixedWidth(fixed_width)
    return item


def _mix_color(start, end, ratio):
    ratio = max(0.0, min(1.0, float(ratio)))
    return QColor(
        round(start.red() + (end.red() - start.red()) * ratio),
        round(start.green() + (end.green() - start.green()) * ratio),
        round(start.blue() + (end.blue() - start.blue()) * ratio),
        round(start.alpha() + (end.alpha() - start.alpha()) * ratio),
    )


class AnimatedConvertButton(LocalizedText, QAbstractButton):
    WIDTH = 144
    HEIGHT = 42
    BODY_MARGIN = 4
    DURATION = 180
    IDLE_COLOR = PRIMARY
    RUNNING_COLOR = "#EF6B5A"

    def __init__(self, parent=None):
        super().__init__(parent)
        self._press_feedback = PressFeedback(self)
        self._progress = 0.0
        self._hovered = False
        self._pressed = False
        self.setObjectName("btn_convert")
        self.setText("変換開始")
        self.setToolTip('変換開始・停止')
        self.setCheckable(True)
        self.setEnabled(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self._animation = QPropertyAnimation(self, b"progress", self)
        self._animation.setDuration(self.DURATION)
        self._animation.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._on_toggled)

    def _on_toggled(self, checked):
        self.setText("変換停止" if checked else "変換開始")
        self._animation.stop()
        self._animation.setStartValue(self._progress)
        self._animation.setEndValue(1.0 if checked else 0.0)
        self._animation.start()
        print("[UI] convert started" if checked else "[UI] convert stopped")

    def progress(self):
        return self._progress

    def setProgress(self, value):
        self._progress = max(0.0, min(1.0, float(value)))
        self.update()

    progress = Property(float, progress, setProgress)

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self._pressed = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        self._pressed = True
        self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._pressed = False
        self.update()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        bg = _mix_color(QColor(self.IDLE_COLOR), QColor(self.RUNNING_COLOR), self._progress)
        text_color = QColor(WHITE)
        if self._hovered:
            bg = _mix_color(QColor(PRIMARY_LIGHT),
                            _mix_color(QColor(self.RUNNING_COLOR), QColor(WHITE), 0.10), self._progress)
        if self._pressed or (self._press_feedback.held and self.isEnabled()):
            bg = _mix_color(QColor(PRIMARY_PRESSED), QColor(self.RUNNING_COLOR).darker(125), self._progress)

        body_height = self.height() - self.BODY_MARGIN * 2
        rect = QRectF(0.5, self.BODY_MARGIN + 0.5, self.width() - 1, body_height - 1)
        painter.setPen(Qt.NoPen)
        painter.setBrush(bg)
        painter.drawRoundedRect(rect, body_height / 2, body_height / 2)

        painter.setPen(Qt.NoPen)
        painter.setBrush(text_color)
        icon_center_x = 28
        icon_center_y = self.height() / 2
        if self.isChecked():
            painter.drawRoundedRect(QRectF(icon_center_x - 5, icon_center_y - 5, 10, 10), 2, 2)
        else:
            painter.drawPolygon([
                QPointF(icon_center_x - 4, icon_center_y - 7),
                QPointF(icon_center_x - 4, icon_center_y + 7),
                QPointF(icon_center_x + 7, icon_center_y),
            ])

        font = painter.font()
        font.setPixelSize(14)
        font.setWeight(QFont.Bold)
        painter.setFont(font)
        painter.setPen(text_color)
        painter.drawText(QRectF(44, 0, 96, self.height()), Qt.AlignCenter, self.text())


def route_toggle_style():
    from theme_manager import current
    c = current()
    selector = 'QPushButton[routeToggle="true"]'
    return f'''
        {selector} {{ background: {c['WHITE']}; border: 2px solid {c['BORDER_2']}; color: {c['TEXT_SECONDARY']}; }}
        {selector}:hover:enabled {{ background: {c['FIELD']}; border-color: {c['PRIMARY']}; }}
        {selector}:checked {{ background: {c['PRIMARY']}; border: 2px solid {c['PRIMARY_PRESSED']}; color: {c['WHITE']}; }}
        {selector}:checked:hover:enabled {{ background: {c['PRIMARY_LIGHT']}; border-color: {c['PRIMARY']}; color: {c['WHITE']}; }}
    '''


def slider_colors(enabled):
    from theme_manager import current, is_dark
    c = current()
    if not enabled and is_dark():
        return QColor('#293241'), QColor('#465163'), QColor(c['WHITE'])
    return QColor(c['BORDER']), QColor(c['PRIMARY'] if enabled else '#858B95'), QColor(c['WHITE'])


def show_route_check(item):
    """Keep the button label and accessibility text intact across both views."""
    if item.isChecked() == item.icon().isNull():
        item.setIcon(QIcon(CheckIconEngine("WHITE")) if item.isChecked() else QIcon())


class OutputToggles(QWidget):
    WIDTH = 220
    HEIGHT = 42
    changed = Signal(str)

    def __init__(self, current_mode="raw", parent=None):
        super().__init__(parent)
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.output_button = button("出力", "SegmentButton", fixed_height=42)
        self.monitor_button = button("モニタ", "SegmentButton", fixed_height=42)
        for item in (self.output_button, self.monitor_button):
            item.setObjectName("RouteToggle")
            item.setProperty("routeToggle", True)
            item.setCheckable(True)
            item.setIconSize(QSize(13, 13))
            item.toggled.connect(self._changed)
            layout.addWidget(item, 1)
        self.set_mode(current_mode, animated=False)

    def currentMode(self):
        return {(True, False): "raw", (False, True): "monitor",
                (True, True): "both", (False, False): "off"}[
                    self.output_button.isChecked(), self.monitor_button.isChecked()]

    def set_mode(self, mode, animated=True):
        del animated
        with QSignalBlocker(self.output_button), QSignalBlocker(self.monitor_button):
            self.output_button.setChecked(mode in ("raw", "both"))
            self.monitor_button.setChecked(mode in ("monitor", "both"))
        self._changed()

    def _changed(self):
        show_route_check(self.output_button)
        show_route_check(self.monitor_button)
        self.changed.emit(self.currentMode())


class AnimatedModeSwitch(QFrame):
    WIDTH = 220
    HEIGHT = 42
    DURATION = 180
    OUTPUT_LABEL = "出力"
    MONITOR_LABEL = "モニタ"
    changed = Signal(str)

    def __init__(self, current_mode="raw", parent=None):
        super().__init__(parent)
        self._current_mode = current_mode if current_mode in ("raw", "monitor") else "raw"
        self._thumb_progress = 0.0 if self._current_mode == "raw" else 1.0
        self._hover_segment = ""
        self._pressed = False
        self.setObjectName("mode_switch")
        self.setProperty("currentMode", self._current_mode)
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.raw_segment = QWidget(self)
        self.raw_segment.setObjectName("mode_raw_segment")
        self.raw_segment.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.monitor_segment = QWidget(self)
        self.monitor_segment.setObjectName("mode_monitor_segment")
        self.monitor_segment.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._layout_segments()
        self._animation = QPropertyAnimation(self, b"thumbProgress", self)
        self._animation.setDuration(self.DURATION)
        self._animation.setEasingCurve(QEasingCurve.OutCubic)

    def _layout_segments(self):
        half = self.WIDTH // 2
        self.raw_segment.setGeometry(0, 0, half, self.HEIGHT)
        self.monitor_segment.setGeometry(half, 0, self.WIDTH - half, self.HEIGHT)

    def currentMode(self):
        return self._current_mode

    def thumbProgress(self):
        return self._thumb_progress

    def setThumbProgress(self, value):
        self._thumb_progress = max(0.0, min(1.0, float(value)))
        self.update()

    thumbProgress = Property(float, thumbProgress, setThumbProgress)

    def set_mode(self, mode, animated=True):
        if mode not in ("raw", "monitor"):
            return
        target = 0.0 if mode == "raw" else 1.0
        self._current_mode = mode
        self.setProperty("currentMode", mode)
        if animated:
            self._animation.stop()
            self._animation.setStartValue(self._thumb_progress)
            self._animation.setEndValue(target)
            self._animation.start()
        else:
            self.setThumbProgress(target)
        self.changed.emit(mode)
        print(f"[UI] output mode = {mode}")

    def mouseMoveEvent(self, event):
        self._hover_segment = "raw" if event.position().toPoint().x() < self.WIDTH / 2 else "monitor"
        self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._hover_segment = ""
        self._pressed = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        self._pressed = True
        self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._pressed = False
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            mode = "raw" if event.position().toPoint().x() < self.WIDTH / 2 else "monitor"
            self.set_mode(mode, animated=True)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        outer_bg = QColor(FIELD)
        if self._hover_segment:
            outer_bg = _mix_color(outer_bg, QColor(WHITE), 0.32)
        painter.setPen(QPen(QColor(BORDER), 1))
        painter.setBrush(outer_bg)
        painter.drawRoundedRect(QRectF(0.5, 0.5, self.WIDTH - 1, self.HEIGHT - 1), 21, 21)

        margin = 4
        thumb_width = (self.WIDTH - margin * 2) / 2
        thumb_x = margin + thumb_width * self._thumb_progress
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(PRIMARY))
        painter.drawRoundedRect(QRectF(thumb_x, margin, thumb_width, self.HEIGHT - margin * 2), 18, 18)

        font = painter.font()
        font.setPointSize(10)
        font.setWeight(QFont.Bold)
        painter.setFont(font)
        raw_color = _mix_color(QColor(WHITE), QColor(TEXT_SECONDARY), self._thumb_progress)
        monitor_color = _mix_color(QColor(TEXT_SECONDARY), QColor(WHITE), self._thumb_progress)
        painter.setPen(raw_color)
        painter.drawText(QRectF(0, 0, self.WIDTH / 2, self.HEIGHT), Qt.AlignCenter, self.OUTPUT_LABEL)
        painter.setPen(monitor_color)
        painter.drawText(QRectF(self.WIDTH / 2, 0, self.WIDTH / 2, self.HEIGHT), Qt.AlignCenter, self.MONITOR_LABEL)


def field(text, fixed_width=None):
    frame = card("Field")
    frame.setFixedHeight(34)
    if fixed_width:
        frame.setFixedWidth(fixed_width)
    layout = QHBoxLayout(frame)
    layout.setContentsMargins(12, 0, 12, 0)
    frame.value_label = label(text, "FieldText")
    layout.addWidget(frame.value_label)
    return frame


class ComboChevron(QWidget):
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor(TEXT_MUTED), 1.6)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        path = QPainterPath()
        center_y = self.height() / 2
        path.moveTo(8, center_y - 2)
        path.lineTo(12, center_y + 2)
        path.lineTo(16, center_y - 2)
        painter.drawPath(path)


class MaterialComboBox(QComboBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._arrow_label = ComboChevron(self)
        self._arrow_label.setObjectName("ComboArrow")
        self._arrow_label.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._arrow_label.setStyleSheet(f"color: {TEXT_MUTED}; background: transparent; border: none; font-size: 13px;")
        self._arrow_label.setFixedSize(24, 36)

    def showPopup(self):
        if self.property('matchPopupWidth'):
            self.view().setMinimumWidth(0)
            self.view().setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.view().window().setFixedWidth(self.width())
        super().showPopup()
        if self.property('matchPopupWidth'):
            self.view().window().setFixedWidth(self.width())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrow_label.setFixedSize(24, self.height())
        self._arrow_label.move(max(0, self.width() - 30), 0)
        self._arrow_label.raise_()


class AudioDeviceComboBox(MaterialComboBox):
    def initStyleOption(self, option):
        super().initStyleOption(option)
        # Only elide the painted label. Preserve the full endpoint and any
        # trailing host or device number used to distinguish duplicate names.
        if option.currentText:
            rect = self.style().subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, self)
            available = max(0, rect.width() - 4)
            text = option.currentText
            if option.fontMetrics.horizontalAdvance(text) > available:
                # Input and output share the visible driver selector. The
                # monitor can use a different host, so keep its own suffix.
                host = self.property("visibleAudioHost")
                if host and (self.currentData() or {}).get("missing"):
                    text = text.removesuffix(f" [{host}]")
                option.currentText = option.fontMetrics.elidedText(text, Qt.ElideMiddle, available)

    def hover_description(self):
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        if option.currentText != self.currentText():
            return self.currentText() + "\n" + self.toolTip()
        return self.toolTip()


def combo_box(items=None, fixed_width=None, popup_width=None, expand=False, *, audio_device=False):
    item = AudioDeviceComboBox() if audio_device else MaterialComboBox()
    if audio_device:
        item.view().setTextElideMode(Qt.ElideMiddle)
    item.setObjectName("MaterialComboBox")
    item.setProperty("comboKind", "MaterialComboBox")
    item.setFixedHeight(36)
    item.setCursor(Qt.PointingHandCursor)
    item.setSizePolicy(QSizePolicy.Expanding if expand else QSizePolicy.Fixed, QSizePolicy.Fixed)
    if fixed_width:
        if expand:
            item.setMinimumWidth(fixed_width)
        else:
            item.setFixedWidth(fixed_width)
    if popup_width:
        item.view().setMinimumWidth(popup_width)
    if items:
        item.addItems(items)
    return item


def value_box(text):
    frame = card("ValueBox")
    frame.setFixedSize(64, 30)
    layout = QHBoxLayout(frame)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(label(text, "ValueText", Qt.AlignCenter))
    return frame


class IconAvatar(QFrame):
    def __init__(self, size=96, icon_path="", parent=None):
        super().__init__(parent)
        self.size = size
        self.pixmap = QPixmap()
        self.setObjectName("AvatarBox")
        self.setFixedSize(size, size)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.set_icon(icon_path)

    def set_icon(self, icon_path):
        self.pixmap = QPixmap()
        path = Path(icon_path) if icon_path else None
        if path and path.exists():
            pixmap = QPixmap(str(path))
            if not pixmap.isNull():
                self.pixmap = pixmap
        self.update()

    def paintEvent(self, event):
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)

        rect = QRectF(0, 0, self.width(), self.height())
        radius = max(8, round(self.width() * 0.2))
        clip_path = QPainterPath()
        clip_path.addRoundedRect(rect, radius, radius)

        if not self.pixmap.isNull():
            scaled = scaled_cover_pixmap(self.pixmap, rect, self.devicePixelRatioF())
            painter.save()
            painter.setClipPath(clip_path)
            painter.drawPixmap(rect.topLeft(), scaled)
            painter.restore()
            return

        from icon_assets import paint_placeholder
        paint_placeholder(painter, rect, clip_path, self.devicePixelRatioF())


def avatar(size=96, icon_path=""):
    return IconAvatar(size, icon_path)


def cover_source_rect(pixmap, target_rect):
    pixmap_width = float(pixmap.width())
    pixmap_height = float(pixmap.height())
    target_ratio = target_rect.width() / max(1.0, target_rect.height())
    pixmap_ratio = pixmap_width / max(1.0, pixmap_height)
    if pixmap_ratio > target_ratio:
        source_height = pixmap_height
        source_width = source_height * target_ratio
        source_x = (pixmap_width - source_width) / 2.0
        return QRectF(source_x, 0.0, source_width, source_height)
    source_width = pixmap_width
    source_height = source_width / target_ratio
    source_y = (pixmap_height - source_height) / 2.0
    return QRectF(0.0, source_y, source_width, source_height)


def scaled_cover_pixmap(pixmap, target_rect, dpr=1.0):
    dpr = max(1.0, float(dpr or 1.0))
    physical_size = QSize(
        max(1, round(target_rect.width() * dpr)),
        max(1, round(target_rect.height() * dpr)),
    )
    source = cover_source_rect(
        pixmap,
        QRectF(0, 0, physical_size.width(), physical_size.height()),
    )
    cropped = pixmap.copy(source.toRect())
    scaled = cropped.scaled(
        physical_size,
        Qt.KeepAspectRatioByExpanding,
        Qt.SmoothTransformation,
    )
    if scaled.size() != physical_size:
        x = max(0, (scaled.width() - physical_size.width()) // 2)
        y = max(0, (scaled.height() - physical_size.height()) // 2)
        scaled = scaled.copy(x, y, physical_size.width(), physical_size.height())
    scaled.setDevicePixelRatio(dpr)
    return scaled


class PresetAvatar(QFrame):
    def __init__(self, size=70, icon_path="", selected=False, parent=None):
        super().__init__(parent)
        self.avatar_size = size
        self.selected = selected
        self.pixmap = QPixmap(str(icon_path)) if icon_path and Path(icon_path).exists() else QPixmap()
        self.setFixedSize(size, size)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def paintEvent(self, event):
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)

        rect = QRectF(1, 1, self.width() - 2, self.height() - 2)
        radius = 14
        clip_path = QPainterPath()
        clip_path.addRoundedRect(rect, radius, radius)

        if not self.pixmap.isNull():
            scaled = scaled_cover_pixmap(self.pixmap, rect, self.devicePixelRatioF())
            painter.save()
            painter.setClipPath(clip_path)
            painter.drawPixmap(rect.topLeft(), scaled)
            painter.restore()
        else:
            from icon_assets import paint_placeholder
            paint_placeholder(painter, rect, clip_path, self.devicePixelRatioF())

        if self.selected:
            painter.setPen(QPen(QColor(PRIMARY), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(rect, radius, radius)


class PresetCard(QFrame):
    clicked = Signal(str)
    CARD_WIDTH = 96
    CARD_HEIGHT = 104
    AVATAR_SIZE = 76
    AVATAR_Y = 2
    NAME_Y = AVATAR_Y + AVATAR_SIZE + 3
    NAME_WIDTH = CARD_WIDTH
    NAME_HEIGHT = 18

    def __init__(self, preset, selected=False, index=None, parent=None):
        super().__init__(parent)
        self.preset_id = preset["id"]
        self.card_index = index
        self.setObjectName(f"model_card_{index}" if index is not None else "model_card")
        self.setProperty("cardIndex", index if index is not None else -1)
        self.setProperty("presetCard", True)
        self.setProperty("presetSelected", selected)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(self.CARD_WIDTH, self.CARD_HEIGHT)
        self.setMinimumSize(self.CARD_WIDTH, self.CARD_HEIGHT)
        self.setMaximumSize(self.CARD_WIDTH, self.CARD_HEIGHT)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        avatar_widget = self.avatar_widget = PresetAvatar(self.AVATAR_SIZE, preset.get("icon_path", ""), selected, self)
        avatar_widget.setObjectName(f"model_card_avatar_{index}" if index is not None else "model_card_avatar")
        avatar_widget.setProperty("cardIndex", index if index is not None else -1)
        avatar_widget.setProperty("presetSelected", selected)
        avatar_widget.setFixedSize(self.AVATAR_SIZE, self.AVATAR_SIZE)
        avatar_x = (self.CARD_WIDTH - self.AVATAR_SIZE) // 2
        avatar_widget.setGeometry(avatar_x, self.AVATAR_Y, self.AVATAR_SIZE, self.AVATAR_SIZE)

        raw_name = preset.get("name") or "未選択"
        name_label = self.name_label = label("", "model_card_name")
        name_label.setObjectName(f"model_card_name_{index}" if index is not None else "model_card_name")
        name_label.setProperty("cardIndex", index if index is not None else -1)
        name_label.setProperty("modelCardName", True)
        name_label.setProperty("plainTextName", True)
        name_label.setProperty("presetSelected", selected)
        name_label.setToolTip(raw_name)
        name_label.setFixedSize(self.NAME_WIDTH, self.NAME_HEIGHT)
        name_label.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        name_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        name_label.setAttribute(Qt.WA_TranslucentBackground, True)
        name_label.setText(name_label.fontMetrics().elidedText(raw_name, Qt.ElideRight, name_label.width()))
        name_label.setParent(self)
        name_label.setGeometry(0, self.NAME_Y, self.NAME_WIDTH, self.NAME_HEIGHT)

    def set_selected(self, selected):
        if self.avatar_widget.selected == selected:
            return
        self.avatar_widget.selected = selected
        for widget in (self, self.avatar_widget, self.name_label):
            widget.setProperty("presetSelected", selected)
            widget.style().unpolish(widget)
            widget.style().polish(widget)
            widget.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.preset_id)
            event.accept()
            return
        super().mousePressEvent(event)


class HorizontalPresetScrollArea(QScrollArea):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("PresetScrollArea")
        self.setFrameShape(QFrame.NoFrame)
        self.setWidgetResizable(False)
        self.setFixedHeight(80)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.viewport().setObjectName("PresetScrollViewport")
        self.viewport().setAttribute(Qt.WA_StyledBackground, True)

    def wheelEvent(self, event):
        delta = event.angleDelta().y() or event.angleDelta().x()
        if delta:
            bar = self.horizontalScrollBar()
            bar.setValue(bar.value() - delta)
            event.accept()
            return
        super().wheelEvent(event)


class RoundedPresetScrollBar(QScrollBar):
    def __init__(self, orientation, parent=None):
        super().__init__(orientation, parent)
        self.setObjectName("model_scrollbar")
        self.setFixedWidth(5)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        self._hovered = False

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def sizeHint(self):
        hint = super().sizeHint()
        return QSize(5, hint.height())

    def paintEvent(self, event):
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)

        bar_w = 5.0
        x = (self.width() - bar_w) / 2.0
        track = QRectF(x, 0, bar_w, self.height())
        track_color = QColor(WHITE)
        painter.setBrush(track_color)
        painter.drawRoundedRect(track, bar_w / 2.0, bar_w / 2.0)

        minimum = self.minimum()
        maximum = self.maximum()
        page_step = max(1, self.pageStep())
        total = max(1, maximum - minimum + page_step)
        handle_h = max(42.0, self.height() * page_step / total)
        handle_h = min(float(self.height()), handle_h)
        travel = max(0.0, self.height() - handle_h)
        progress = 0.0 if maximum <= minimum else (self.value() - minimum) / (maximum - minimum)
        handle_y = travel * max(0.0, min(1.0, progress))
        handle = QRectF(x, handle_y, bar_w, handle_h)

        painter.setBrush(QColor(PRIMARY_LIGHT if self._hovered else PRIMARY))
        painter.drawRoundedRect(handle, bar_w / 2.0, bar_w / 2.0)


class VerticalPresetScrollArea(QScrollArea):
    WHEEL_STEP = 84
    WHEEL_DURATION_MS = 150

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("model_scroll_area")
        self.setFrameShape(QFrame.NoFrame)
        self.setWidgetResizable(False)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setVerticalScrollBar(RoundedPresetScrollBar(Qt.Vertical, self))
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.viewport().setObjectName("PresetScrollViewport")
        self.viewport().setAttribute(Qt.WA_StyledBackground, True)
        self._smooth_scroll_target = 0
        self._smooth_scroll_animation = QPropertyAnimation(self.verticalScrollBar(), b"value", self)
        self._smooth_scroll_animation.setDuration(self.WHEEL_DURATION_MS)
        self._smooth_scroll_animation.setEasingCurve(QEasingCurve.OutCubic)

    def viewportEvent(self, event):
        if event.type() == QEvent.Wheel:
            return self._smooth_wheel_event(event)
        return super().viewportEvent(event)

    def _smooth_wheel_event(self, event):
        bar = self.verticalScrollBar()
        if bar.maximum() <= bar.minimum():
            event.accept()
            return True

        pixel_delta = event.pixelDelta().y()
        if pixel_delta:
            delta = -pixel_delta
        else:
            angle_delta = event.angleDelta().y()
            if not angle_delta:
                return super().viewportEvent(event)
            delta = int(-angle_delta / 120 * self.WHEEL_STEP)

        if self._smooth_scroll_animation.state() != QPropertyAnimation.Running:
            self._smooth_scroll_target = bar.value()

        self._smooth_scroll_target = max(
            bar.minimum(),
            min(bar.maximum(), self._smooth_scroll_target + delta),
        )
        self._smooth_scroll_animation.stop()
        self._smooth_scroll_animation.setStartValue(bar.value())
        self._smooth_scroll_animation.setEndValue(self._smooth_scroll_target)
        self._smooth_scroll_animation.start()
        event.accept()
        return True


def badge(text):
    frame = card("SegmentSelected")
    frame.setFixedSize(58, 24)
    layout = QHBoxLayout(frame)
    layout.setContentsMargins(0, 0, 0, 0)
    frame.value_label = label(text, "BadgeText", Qt.AlignCenter)
    layout.addWidget(frame.value_label)
    return frame


def checkbox(text, checked=False):
    return SquareCheckBox(text, checked)


def round_checkbox(text, checked=False):
    return RoundCheckBox(text, checked)


def radio(text, checked=False):
    return DotRadioButton(text, checked)


def _paint_round_toggle(button):
    painter = QPainter(button)
    painter.setRenderHint(QPainter.Antialiasing)
    if not button.isEnabled():
        painter.setOpacity(0.52)

    y = (button.height() - button.INDICATOR_SIZE) // 2
    indicator_rect = QRectF(1, y + 1, button.INDICATOR_SIZE - 2, button.INDICATOR_SIZE - 2)
    circle_color = QColor(PRIMARY if button.isChecked() else BORDER_2)
    painter.setPen(QPen(circle_color, 1))
    painter.setBrush(Qt.NoBrush)
    painter.drawEllipse(indicator_rect)

    if button.isChecked():
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(PRIMARY))
        painter.drawEllipse(QRectF(4, y + 4, 8, 8))

    painter.setPen(QColor(TEXT_SECONDARY))
    text_x = button.INDICATOR_SIZE + button.TEXT_GAP
    painter.drawText(text_x, 0, button.width() - text_x, button.height(), Qt.AlignLeft | Qt.AlignVCenter, button.text())


class RoundCheckBox(QCheckBox):
    INDICATOR_SIZE = 16
    TEXT_GAP = 8

    def __init__(self, text, checked=False, parent=None):
        super().__init__(text, parent)
        self.setObjectName("RoundCheckControl")
        self.setChecked(checked)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(22)

    def sizeHint(self):
        width = self.INDICATOR_SIZE + self.TEXT_GAP + self.fontMetrics().horizontalAdvance(self.text())
        return QSize(width, max(22, super().sizeHint().height()))

    def paintEvent(self, event):
        _paint_round_toggle(self)


class SquareCheckBox(QCheckBox):
    INDICATOR_SIZE = 16
    TEXT_GAP = 8

    def __init__(self, text, checked=False, parent=None):
        super().__init__(text, parent)
        self.setObjectName("CheckControl")
        self.setChecked(checked)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(22)

    def sizeHint(self):
        width = 1 + self.INDICATOR_SIZE + self.TEXT_GAP + self.fontMetrics().horizontalAdvance(self.text())
        return QSize(width, max(22, super().sizeHint().height()))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(0.52)

        y = (self.height() - self.INDICATOR_SIZE) // 2
        indicator_rect = QRectF(1, y + 1, self.INDICATOR_SIZE - 2, self.INDICATOR_SIZE - 2)
        border_color = QColor(PRIMARY if self.isChecked() else BORDER_2)
        painter.setPen(QPen(border_color, 1))
        painter.setBrush(QColor(FIELD))
        painter.drawRoundedRect(indicator_rect, 4, 4)

        if self.isChecked():
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(PRIMARY))
            painter.drawRoundedRect(QRectF(4, y + 4, 8, 8), 3, 3)

        painter.setPen(QColor(TEXT_SECONDARY))
        text_x = 1 + self.INDICATOR_SIZE + self.TEXT_GAP
        painter.drawText(text_x, 0, self.width() - text_x, self.height(), Qt.AlignLeft | Qt.AlignVCenter, self.text())


class DotRadioButton(QRadioButton):
    INDICATOR_SIZE = 16
    TEXT_GAP = 8

    def __init__(self, text, checked=False, parent=None):
        super().__init__(text, parent)
        self.setObjectName("RadioControl")
        self.setChecked(checked)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(22)

    def sizeHint(self):
        width = self.INDICATOR_SIZE + self.TEXT_GAP + self.fontMetrics().horizontalAdvance(self.text())
        return QSize(width, max(22, super().sizeHint().height()))

    def paintEvent(self, event):
        _paint_round_toggle(self)


class MaterialSlider(QSlider):
    TRACK_HEIGHT = 6
    KNOB_RADIUS = 9
    KNOB_BORDER = 3

    def __init__(self, orientation=Qt.Horizontal, parent=None):
        super().__init__(orientation, parent)
        self.setObjectName("MaterialSlider")
        self.setFixedHeight(28)

    def _track_rect(self):
        left = self.KNOB_RADIUS
        width = max(1, self.width() - self.KNOB_RADIUS * 2)
        top = (self.height() - self.TRACK_HEIGHT) / 2
        return QRectF(left, top, width, self.TRACK_HEIGHT)

    def _value_ratio(self):
        span = self.maximum() - self.minimum()
        if span <= 0:
            return 0.0
        return (self.value() - self.minimum()) / span

    def _set_value_from_x(self, x):
        if not self.isEnabled():
            return
        track = self._track_rect()
        ratio = (x - track.left()) / track.width()
        ratio = max(0.0, min(1.0, ratio))
        self.setValue(round(self.minimum() + ratio * (self.maximum() - self.minimum())))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.isEnabled():
            self._set_value_from_x(event.position().x())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.isEnabled() and event.buttons() & Qt.LeftButton:
            self._set_value_from_x(event.position().x())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        track = self._track_rect()
        radius = self.TRACK_HEIGHT / 2
        track_color, accent, knob_border = slider_colors(self.isEnabled())
        painter.setPen(Qt.NoPen)
        painter.setBrush(track_color)
        painter.drawRoundedRect(track, radius, radius)

        ratio = self._value_ratio()
        knob_x = track.left() + track.width() * ratio
        fill_width = max(0.0, knob_x - track.left())
        if fill_width:
            fill = QRectF(track.left(), track.top(), fill_width, track.height())
            painter.setBrush(accent)
            painter.drawRoundedRect(fill, radius, radius)

        painter.setBrush(accent)
        painter.setPen(QPen(knob_border, self.KNOB_BORDER))
        painter.drawEllipse(
            QRectF(
                knob_x - self.KNOB_RADIUS,
                (self.height() / 2) - self.KNOB_RADIUS,
                self.KNOB_RADIUS * 2,
                self.KNOB_RADIUS * 2,
            )
        )


def gain_editor_style():
    from theme_manager import current
    c = current()
    return (f'QSpinBox, QDoubleSpinBox {{ background: {c["BUTTON_HOVER"]}; color: {c["TEXT"]};'
            f' border: 1px solid {c["BORDER_2"]}; border-radius: 6px; padding: 0 3px; font-size: 12px; }}'
            f' QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {c["PRIMARY"]}; }}'
            f' QLineEdit {{ background: {c["BUTTON_HOVER"]}; color: {c["TEXT"]}; border: none;'
            f' selection-background-color: {c["PRIMARY"]}; selection-color: {c["WHITE"]}; }}')


class GainPopup(QWidget):
    """A shared, non-modal horizontal gain editor for main and mini routes."""
    def __init__(self, source):
        super().__init__(source.window(), Qt.Tool | Qt.FramelessWindowHint)
        self.source = source
        self._gain_host = source.window()
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        compact = getattr(source, 'compact_popup', False)
        self.setFixedSize(round(source.window().width() / 2) if compact else 320, 40 if compact else 50)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10 if compact else 14, 6 if compact else 10,
                                  10 if compact else 14, 6 if compact else 10)
        layout.setSpacing(8 if compact else 12)
        self.slider = MaterialSlider(Qt.Horizontal)
        self.slider.setRange(source.minimum(), source.maximum())
        self.slider.setCursor(Qt.PointingHandCursor)
        self.value_box = DisplaySpinBox()
        self.value_box.setRange(source.minimum(), source.maximum())
        self.value_box.setSuffix(' dB')
        self.value_box.setFixedSize(66 if compact else 86, 28 if compact else 30)
        self.value_box.setAlignment(Qt.AlignCenter)
        self.value_box.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.value_box.setKeyboardTracking(False)
        self.slider.valueChanged.connect(source.setValue)
        self.value_box.valueChanged.connect(source.setValue)
        layout.addWidget(self.slider, 1)
        layout.addWidget(self.value_box)
        self.refresh_theme()

    def refresh_theme(self):
        self.value_box.setStyleSheet(gain_editor_style())
        self.update()

    def paintEvent(self, event):
        from theme_manager import current
        c = current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(c['BORDER_2']), 1))
        painter.setBrush(QColor(c['BG']))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 12, 12)

    def hideEvent(self, event):
        super().hideEvent(event)
        if self.source._expanded:
            self.source.collapse_editor()


class FooterGainSlider(MaterialSlider):
    """A stable thin bar; its route button and bar share one floating editor."""
    def __init__(self, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.setObjectName("FooterGainSlider")
        self.setFixedHeight(18)
        self.setRange(-31, 30)
        self.setValue(0)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setMouseTracking(True)
        self._expanded = False
        self._popup = None
        self._trigger = None
        self._close_queued = False
        self._watched_host = None
        self.value_box = None
        self.valueChanged.connect(self.sync_popup)

    def bind_button(self, button):
        self._trigger = button
        button.installEventFilter(self)

    def show_gain_popup(self):
        if not self.isEnabled() or not self.isVisible() or QApplication.activeModalWidget() is not None:
            return
        if self._expanded:
            return
        host = self.window()
        if self._watched_host is not host:
            native_leave = getattr(host, 'nativePointerLeftClient', None)
            if native_leave is not None:
                native_leave.connect(self.schedule_close)
            self._watched_host = host
        for slider in host.findChildren(FooterGainSlider):
            if slider is not self:
                slider.collapse_editor()
        if self._popup is None:
            self._popup = GainPopup(self)
            self.value_box = self._popup.value_box
        self._expanded = True
        self.sync_popup()
        if getattr(self, 'compact_popup', False):
            self._popup.setFixedSize(round(host.width() / 2), 40)
        top = self.mapToGlobal(QPoint(0, 0))
        screen = QApplication.screenAt(top) or self.screen()
        bounds = screen.availableGeometry()
        x = top.x() + (self.width() - self._popup.width()) // 2
        y = top.y() + self.height()
        if y + self._popup.height() > bounds.bottom() + 1:
            anchor = self._trigger or self
            y = anchor.mapToGlobal(QPoint(0, 0)).y() - self._popup.height()
        self._popup.move(max(bounds.left(), min(x, bounds.right() - self._popup.width() + 1)),
                         max(bounds.top(), min(y, bounds.bottom() - self._popup.height() + 1)))
        self._popup.show()
        self._popup.raise_()
        QApplication.instance().installEventFilter(self)

    def collapse_editor(self):
        if not self._expanded:
            return
        self._expanded = False
        QApplication.instance().removeEventFilter(self)
        if self._trigger is not None:
            self._trigger.installEventFilter(self)
        if self.value_box is not None:
            if self.isEnabled():
                self.value_box.interpretText()
            self.value_box.clearFocus()
        self._popup.hide()
        self.setSliderDown(False)

    def sync_popup(self, *args):
        if self._popup is not None:
            with QSignalBlocker(self.value_box), QSignalBlocker(self._popup.slider):
                if self.value_box.value() != self.value():
                    self.value_box.setValue(self.value())
                self._popup.slider.setValue(self.value())
            self.value_box.setAccessibleName(self.accessibleName())
            self._popup.slider.setAccessibleName(self.accessibleName())
            special = tr('ミュート')
            if self.value_box.specialValueText() != special:
                self.value_box.setSpecialValueText(special)

    def refresh_theme(self):
        if self._popup is not None:
            self._popup.refresh_theme()
        self.update()

    def _pointer_inside(self):
        point = QCursor.pos()
        items = (self, self._trigger, self._popup)
        return any(item is not None and item.isVisible() and item.rect().contains(item.mapFromGlobal(point))
                   for item in items)

    def schedule_close(self):
        if not self._close_queued:
            self._close_queued = True
            QTimer.singleShot(0, self, self._close_if_idle)

    def _close_if_idle(self):
        self._close_queued = False
        if self._expanded and not self._pointer_inside():
            # Native tool-window transitions can omit the adjacent button's Enter.
            point = QCursor.pos()
            for other in self.window().findChildren(FooterGainSlider):
                if other is self or not other.isEnabled() or not other.isVisible():
                    continue
                trigger = other._trigger
                if (other.rect().contains(other.mapFromGlobal(point)) or
                        (trigger is not None and trigger.rect().contains(trigger.mapFromGlobal(point)))):
                    other.show_gain_popup()
                    return
            self.collapse_editor()

    def edit_value(self):
        self.show_gain_popup()
        if self._expanded:
            self._popup.activateWindow()
            self.value_box.setFocus(Qt.MouseFocusReason)
            self.value_box.lineEdit().selectAll()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.edit_value()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_F2):
            self.edit_value()
            event.accept()
        else:
            super().keyPressEvent(event)

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is self._trigger and kind == QEvent.Enter:
            self.show_gain_popup()
        if self._expanded:
            if watched in (self.window(), self, self._trigger) and kind in (QEvent.Hide, QEvent.Resize, QEvent.Move):
                self.collapse_editor()
            elif kind in (QEvent.Leave, QEvent.MouseMove, QEvent.NonClientAreaMouseMove, QEvent.WindowDeactivate):
                self.schedule_close()
            elif kind == QEvent.MouseButtonPress and not self._pointer_inside():
                self.collapse_editor()
        return super().eventFilter(watched, event)

    def hideEvent(self, event):
        self.collapse_editor()
        super().hideEvent(event)

    def changeEvent(self, event):
        if event.type() == QEvent.EnabledChange and not self.isEnabled():
            self.collapse_editor()
        super().changeEvent(event)

    def _track_rect(self):
        return QRectF(4, (self.height() - 2) / 2, max(1, self.width() - 8), 2)

    def enterEvent(self, event):
        super().enterEvent(event)
        self.show_gain_popup()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.schedule_close()

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        track = self._track_rect()
        painter.setBrush(QColor(BORDER))
        painter.drawRoundedRect(track, 1, 1)
        painter.setBrush(QColor(PRIMARY if self.isEnabled() else TEXT_MUTED))
        painter.drawRoundedRect(QRectF(track.left(), track.top(), track.width() * self._value_ratio(), 2), 1, 1)


class DisplaySpinBox(IntegerField):
    """Optional translated step labels without changing the stored numeric value."""
    def __init__(self, parent=None):
        self._labels = None
        self._zero_label = None
        super().__init__(parent)

    def set_labels(self, labels):
        self._labels = tuple(labels)
        self.lineEdit().setReadOnly(True)
        self.retranslate()

    def set_zero_label(self, text):
        self._zero_label = text
        self.retranslate()

    def textFromValue(self, value):
        if self._labels is not None and 0 <= value < len(self._labels):
            return tr(self._labels[value])
        return super().textFromValue(value)

    def retranslate(self):
        if self._zero_label:
            self.setSpecialValueText(tr(self._zero_label))
        self.lineEdit().setText(self.textFromValue(self.value()) if self.value() or not self._zero_label else tr(self._zero_label))


class LinkedSliderRow(QWidget):
    # Emitted after every value change, including set_value (which blocks the child signals).
    value_applied = Signal()
    LABEL_WIDTH = 126
    VALUE_WIDTH = 64
    UNIT_WIDTH = 28
    GAP_LABEL_SLIDER = 14
    GAP_SLIDER_VALUE = 14
    GAP_VALUE_UNIT = 8
    MIN_SLIDER_WIDTH = 160
    MAX_SLIDER_WIDTH = 225
    ROW_HEIGHT = 34
    LEADING_PAD = 4  # space before a leading control; the label gap follows it

    def __init__(
        self,
        title,
        value_type,
        minimum,
        maximum,
        step,
        default,
        unit="",
        decimals=0,
        available_width=None,
        label_width=None,
        parent=None,
        leading=None,
        leading_pad=None,
    ):
        super().__init__(parent)
        self.title = title
        # Optional small control (e.g. a mute button) between the label and the slider.
        self.leading = leading
        self.leading_pad = self.LEADING_PAD if leading_pad is None else int(leading_pad)
        self.value_gap_width = self.GAP_SLIDER_VALUE
        # Column 1 holds the label/slider gap (and the leading control, if any).
        self.gap_width = self.GAP_LABEL_SLIDER + ((leading.width() + self.leading_pad) if leading is not None else 0)
        self.minimum = minimum
        self.maximum = maximum
        self.step = step
        self.value_type = value_type
        self.decimals = decimals
        self.steps = int(round((maximum - minimum) / step))
        self.label_width = int(label_width) if label_width is not None else self.LABEL_WIDTH

        unit_width = self.UNIT_WIDTH if unit else 0
        unit_gap = self.GAP_VALUE_UNIT if unit else 0
        fixed_width = (
            self.label_width
            + self.gap_width
            + self.VALUE_WIDTH
            + unit_width
            + self.value_gap_width
            + unit_gap
        )
        if available_width is None:
            available_width = fixed_width + self.MAX_SLIDER_WIDTH
        self.available_width = int(available_width)
        requested_slider_width = self.available_width - fixed_width
        self.slider_width = max(self.MIN_SLIDER_WIDTH, min(self.MAX_SLIDER_WIDTH, requested_slider_width))
        self.row_total_width = fixed_width + self.slider_width
        self.setFixedSize(self.row_total_width, self.ROW_HEIGHT)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setHorizontalSpacing(0)
        layout.setVerticalSpacing(0)

        display_title = ('フェード' if title in ('フェードイン/アウト', 'フェード長') else
                         '追加推論待機' if title == '後方文脈' else title)
        self.title_label = label(display_title, "SubText")
        self.title_label.setFixedWidth(self.label_width)
        self.title_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        layout.addWidget(self.title_label, 0, 0)

        # Column 1: the label/slider gap; a leading control sits at its left.
        label_gap = QWidget()
        label_gap.setFixedWidth(self.gap_width)
        label_gap.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        if leading is not None:
            gap_layout = QHBoxLayout(label_gap)
            gap_layout.setContentsMargins(self.leading_pad, 0, 0, 0)
            gap_layout.setSpacing(0)
            gap_layout.addWidget(leading, 0, Qt.AlignVCenter)
            gap_layout.addStretch(1)
        self.label_gap = label_gap
        layout.addWidget(label_gap, 0, 1)

        self.slider = MaterialSlider(Qt.Horizontal)
        self.slider.setRange(0, self.steps)
        self.slider.setFixedSize(self.slider_width, 28)
        self.slider.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.slider.setCursor(Qt.PointingHandCursor)
        layout.addWidget(self.slider, 0, 2, Qt.AlignVCenter)

        slider_gap = QWidget()
        slider_gap.setFixedWidth(self.value_gap_width)
        slider_gap.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.slider_gap = slider_gap
        layout.addWidget(slider_gap, 0, 3)

        if value_type == "int":
            self.value_box = DisplaySpinBox()
            self.value_box.setRange(int(minimum), int(maximum))
            self.value_box.setSingleStep(int(step))
        else:
            self.value_box = DecimalField()
            self.value_box.setRange(float(minimum), float(maximum))
            self.value_box.setSingleStep(float(step))
            self.value_box.setDecimals(decimals)
        self.value_box.setObjectName("ValueSpinBox")
        self.value_box.setFixedSize(self.VALUE_WIDTH, 28)
        if title in ('追加推論時間', '後方文脈'):
            tip = ('指定した秒数分の過去の音声を変換時に参照します。' if title == '追加推論時間'
                   else '指定した秒数分の未来の音声を変換時に参照します。')
            self.value_box.setProperty('i18n_toolTip', tip)
            self.value_box.setToolTip(tr(tip))
        self.value_box.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.value_box.setAlignment(Qt.AlignCenter)
        self.value_box.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.value_box.setKeyboardTracking(True)
        layout.addWidget(self.value_box, 0, 4)

        value_gap = QWidget()
        value_gap.setFixedWidth(unit_gap)
        value_gap.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        layout.addWidget(value_gap, 0, 5)

        self.unit_label = label(unit, "SubText")
        self.unit_label.setFixedWidth(unit_width)
        self.unit_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        layout.addWidget(self.unit_label, 0, 6)

        for column in range(7):
            layout.setColumnStretch(column, 0)

        self.slider.valueChanged.connect(self._on_slider_changed)
        self.value_box.valueChanged.connect(self._on_value_changed)
        self.set_value(default)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.EnabledChange and hasattr(self, 'value_box'):
            self.value_box.setReadOnly(not self.isEnabled())
            if isinstance(self.value_box, DisplaySpinBox) and self.value_box._labels is not None:
                self.value_box.lineEdit().setReadOnly(True)
            self.slider.setCursor(Qt.PointingHandCursor if self.isEnabled() else Qt.ArrowCursor)
            self.slider.update()

    def set_available_width(self, available_width, label_width=None, gap_width=None, value_gap_width=None):
        if label_width is not None and int(label_width) != self.label_width:
            self.label_width = int(label_width)
            self.title_label.setFixedWidth(self.label_width)
        if gap_width is not None and int(gap_width) != self.gap_width:
            self.gap_width = int(gap_width)
            self.label_gap.setFixedWidth(self.gap_width)
        if value_gap_width is not None and int(value_gap_width) != self.value_gap_width:
            self.value_gap_width = max(0, int(value_gap_width))
            self.slider_gap.setFixedWidth(self.value_gap_width)

        unit_width = self.unit_label.width()
        unit_gap = self.GAP_VALUE_UNIT if unit_width else 0
        fixed_width = (
            self.label_width
            + self.gap_width
            + self.VALUE_WIDTH
            + unit_width
            + self.value_gap_width
            + unit_gap
        )
        self.available_width = int(available_width)
        requested_slider_width = self.available_width - fixed_width
        self.slider_width = max(self.MIN_SLIDER_WIDTH, min(self.MAX_SLIDER_WIDTH, requested_slider_width))
        self.row_total_width = fixed_width + self.slider_width
        self.setFixedSize(self.row_total_width, self.ROW_HEIGHT)
        self.slider.setFixedSize(self.slider_width, 28)
        self.updateGeometry()

    def _slider_to_value(self, slider_value):
        value = self.minimum + slider_value * self.step
        if self.value_type == "int":
            return int(round(value))
        return round(value, self.decimals)

    def _value_to_slider(self, value):
        actual_value = float(value)
        if hasattr(self, "value_box") and self.value_type != "int":
            spin_value = float(self.value_box.value())
            if abs(spin_value - actual_value) <= float(self.step):
                actual_value = spin_value
        return int(round((actual_value - self.minimum) / self.step))

    def set_range(self, minimum, maximum):
        self.minimum, self.maximum = minimum, maximum
        self.steps = int(round((maximum - minimum) / self.step))
        with QSignalBlocker(self.slider), QSignalBlocker(self.value_box):
            self.slider.setRange(0, self.steps)
            self.value_box.setRange(minimum, maximum)

    def set_value(self, value):
        # A programmatic restore must use the requested value, not the previous
        # spinbox value. In particular 0 -> 0.01 is a real lookahead/default change.
        # Bound finite legacy values before scaling so a small step cannot overflow.
        bounded = max(self.minimum, min(self.maximum, float(value)))
        slider_value = max(0, min(self.steps, int(round((bounded - self.minimum) / self.step))))
        actual_value = self._slider_to_value(slider_value)
        with QSignalBlocker(self.slider), QSignalBlocker(self.value_box):
            self.slider.setValue(slider_value)
            self.value_box.setValue(actual_value)
        self.value_applied.emit()

    def _on_slider_changed(self, slider_value):
        value = self._slider_to_value(slider_value)
        with QSignalBlocker(self.value_box):
            self.value_box.setValue(value)
        self.value_applied.emit()

    def _on_value_changed(self, value):
        slider_value = max(0, min(self.steps, self._value_to_slider(value)))
        with QSignalBlocker(self.slider):
            self.slider.setValue(slider_value)
        self.value_applied.emit()


class ContextRangeSlider(QWidget):
    """One time axis with a "now" mark: the left knob is past context, the right one lookahead.

    Both knobs use the same seconds-per-pixel scale. A press left of "now" moves the
    past knob, a press right of it moves the lookahead knob.
    """
    pastChanged = Signal(float)
    futureChanged = Signal(float)
    TRACK_HEIGHT = MaterialSlider.TRACK_HEIGHT
    KNOB_RADIUS = MaterialSlider.KNOB_RADIUS
    KNOB_BORDER = MaterialSlider.KNOB_BORDER
    NOW_MARK_HEIGHT = 16

    def __init__(self, past_range, future_range, step=0.01, parent=None):
        super().__init__(parent)
        self.setObjectName("ContextRangeSlider")
        self.past_min, self.past_max = float(past_range[0]), float(past_range[1])
        self.future_min, self.future_max = float(future_range[0]), float(future_range[1])
        self.step = float(step)
        self._past = self.past_min
        self._future = self.future_min
        self._drag = None
        self.setFixedHeight(28)
        self.setCursor(Qt.PointingHandCursor)

    # -- geometry -----------------------------------------------------------------
    def _track_rect(self):
        left = self.KNOB_RADIUS
        width = max(1, self.width() - self.KNOB_RADIUS * 2)
        top = (self.height() - self.TRACK_HEIGHT) / 2
        return QRectF(left, top, width, self.TRACK_HEIGHT)

    def _span(self):
        return max(self.step, self.past_max + self.future_max)

    def _x_for(self, seconds_from_now):
        track = self._track_rect()
        return track.left() + track.width() * (self.past_max + seconds_from_now) / self._span()

    def now_x(self):
        return self._x_for(0.0)

    def past_x(self):
        return self._x_for(-self._past)

    def future_x(self):
        return self._x_for(self._future)

    def _seconds_at(self, x):
        track = self._track_rect()
        return (x - track.left()) / track.width() * self._span() - self.past_max

    # -- values -------------------------------------------------------------------
    def _snap(self, value, low, high):
        value = round(round(float(value) / self.step) * self.step, 6)
        return max(low, min(high, value))

    def past(self):
        return self._past

    def future(self):
        return self._future

    def set_values(self, past, future):
        """Programmatic update; no signals."""
        self._past = self._snap(past, self.past_min, self.past_max)
        self._future = self._snap(future, self.future_min, self.future_max)
        self.update()

    def _drag_to(self, x):
        seconds = self._seconds_at(x)
        if self._drag == "past":
            value = self._snap(-seconds, self.past_min, self.past_max)
            if value != self._past:
                self._past = value
                self.update()
                self.pastChanged.emit(value)
        elif self._drag == "future":
            value = self._snap(seconds, self.future_min, self.future_max)
            if value != self._future:
                self._future = value
                self.update()
                self.futureChanged.emit(value)

    # -- input --------------------------------------------------------------------
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.isEnabled():
            x = event.position().x()
            self._drag = "past" if x < self.now_x() else "future"
            self._drag_to(x)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag and self.isEnabled() and event.buttons() & Qt.LeftButton:
            self._drag_to(event.position().x())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag = None
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        event.ignore()  # let the page scroll, like a plain widget

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.EnabledChange:
            self.setCursor(Qt.PointingHandCursor if self.isEnabled() else Qt.ArrowCursor)
            self.update()

    # -- paint --------------------------------------------------------------------
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        track = self._track_rect()
        radius = self.TRACK_HEIGHT / 2
        track_color, accent, knob_border = slider_colors(self.isEnabled())
        painter.setPen(Qt.NoPen)
        painter.setBrush(track_color)
        painter.drawRoundedRect(track, radius, radius)

        left, right = self.past_x(), self.future_x()
        if right - left > 0:
            painter.setBrush(accent)
            painter.drawRoundedRect(QRectF(left, track.top(), right - left, track.height()), radius, radius)

        now = self.now_x()
        mark = QColor(TEXT_SECONDARY)
        painter.setBrush(mark)
        painter.drawRoundedRect(QRectF(now - 1, (self.height() - self.NOW_MARK_HEIGHT) / 2, 2,
                                       self.NOW_MARK_HEIGHT), 1, 1)

        painter.setBrush(accent)
        painter.setPen(QPen(knob_border, self.KNOB_BORDER))
        for x in (left, right):
            painter.drawEllipse(QRectF(x - self.KNOB_RADIUS, (self.height() / 2) - self.KNOB_RADIUS,
                                       self.KNOB_RADIUS * 2, self.KNOB_RADIUS * 2))


class ContextRangeRow(QWidget):
    """追加コンテキスト: full-width slider with paired values above its right end.

    The two LinkedSliderRow objects stay the saved data (hidden); this row only shows
    and edits them, so save/restore, presets and exports are unchanged.
    """
    ROW_HEIGHT = 2 * LinkedSliderRow.ROW_HEIGHT + 6
    VALUE_WIDTH = LinkedSliderRow.VALUE_WIDTH
    BOX_GAP = 8
    PAIR_WIDTH = 128
    MIN_SLIDER_WIDTH = 80

    def __init__(self, title, past_row, future_row, available_width=378, label_width=None, parent=None, leading=None):
        super().__init__(parent)
        self.title = title
        self.leading = leading
        self.past_row, self.future_row = past_row, future_row
        self.label_width = int(label_width) if label_width is not None else LinkedSliderRow.LABEL_WIDTH
        self.gap_width = LinkedSliderRow.GAP_LABEL_SLIDER
        self.value_gap_width = LinkedSliderRow.GAP_SLIDER_VALUE
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.setVerticalSpacing(6)
        self.title_label = label(title, "SubText")
        self.title_label.setFixedWidth(self.label_width)
        self.label_gap = QWidget()
        self.value_pair = QFrame()
        self.value_pair.setObjectName('ContextValuePair')
        self.value_pair.setFixedSize(self.PAIR_WIDTH, 30)
        self.value_pair.setStyleSheet(
            f'QFrame#ContextValuePair {{ background: {FIELD}; border: 1px solid {BORDER}; border-radius: 10px; }} '
            f'QFrame#ContextValuePair QDoubleSpinBox {{ background: transparent; color: {TEXT}; border: none; padding: 0; }} '
            'QFrame#ContextValuePair QLineEdit { background: transparent; border: none; padding: 0; }')
        pair = QHBoxLayout(self.value_pair)
        pair.setContentsMargins(4, 0, 4, 0)
        pair.setSpacing(0)
        self.past_box = self._value_box(past_row, past=True)
        self.slider = ContextRangeSlider((past_row.minimum, past_row.maximum),
                                         (future_row.minimum, future_row.maximum), past_row.step)
        self.future_box = self._value_box(future_row)
        self.future_box.setPrefix('+')
        divider = label('/', 'SubText', Qt.AlignCenter)
        divider.setFixedWidth(8)
        pair.addWidget(self.past_box)
        pair.addWidget(divider)
        pair.addWidget(self.future_box)
        for widget in (self.title_label, self.label_gap, self.slider, self.value_pair):
            widget.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        layout.addWidget(self.value_pair, 0, 0, 1, 3, Qt.AlignRight | Qt.AlignVCenter)
        if self.leading is not None:
            layout.addWidget(self.leading, 0, 0, 1, 3, Qt.AlignLeft | Qt.AlignVCenter)
        layout.addWidget(self.title_label, 1, 0, Qt.AlignVCenter)
        layout.addWidget(self.label_gap, 1, 1)
        layout.addWidget(self.slider, 1, 2, Qt.AlignVCenter)
        for row in (0, 1):
            layout.setRowMinimumHeight(row, LinkedSliderRow.ROW_HEIGHT)
        self.past_box.setToolTip("指定した秒数分の過去の音声を変換時に参照します。")
        self.future_box.setToolTip("指定した秒数分の未来の音声を変換時に参照します。")

        self.past_box.valueChanged.connect(lambda v: self._edit(self.past_row, -v))
        self.future_box.valueChanged.connect(lambda v: self._edit(self.future_row, v))
        self.slider.pastChanged.connect(lambda v: self._edit(self.past_row, v))
        self.slider.futureChanged.connect(lambda v: self._edit(self.future_row, v))
        for row in (past_row, future_row):
            row.value_applied.connect(self.refresh)
            row.installEventFilter(self)
        self.set_available_width(available_width)
        self.refresh()
        self._sync_enabled()

    def _value_box(self, row, past=False):
        box = DecimalField()
        box.setRange(-float(row.maximum), -float(row.minimum)) if past else box.setRange(float(row.minimum), float(row.maximum))
        box.setSingleStep(float(row.step))
        box.setDecimals(row.decimals)
        box.setObjectName("ValueSpinBox")
        box.setFixedSize(56, 28)
        box.setAlignment(Qt.AlignCenter)
        box.setButtonSymbols(QAbstractSpinBox.NoButtons)
        box.setKeyboardTracking(False)
        return box

    def _edit(self, row, value):
        # Through the carrier's own spin box, so its valueChanged reaches the
        # runtime-state sync exactly as a direct edit of that row would.
        if abs(row.value_box.value() - value) > 1e-9:
            row.value_box.setValue(value)
        else:
            self.refresh()

    def refresh(self):
        past, future = self.past_row.value_box.value(), self.future_row.value_box.value()
        with QSignalBlocker(self.past_box), QSignalBlocker(self.future_box):
            self.past_box.setValue(-past)
            self.future_box.setValue(future)
        self.slider.set_values(past, future)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.EnabledChange and watched in (self.past_row, self.future_row):
            self._sync_enabled()
        return False

    def _sync_enabled(self):
        for row, box in ((self.past_row, self.past_box), (self.future_row, self.future_box)):
            box.setReadOnly(not row.isEnabled())
        self.slider.setEnabled(self.past_row.isEnabled() or self.future_row.isEnabled())

    def slider_left(self):
        """x of the slider column in the other rows."""
        return self.label_width + self.gap_width

    def set_available_width(self, available_width, label_width=None, gap_width=None, value_gap_width=None):
        if label_width is not None:
            self.label_width = int(label_width)
            self.title_label.setFixedWidth(self.label_width)
        if gap_width is not None:
            self.gap_width = int(gap_width)
        if value_gap_width is not None:
            self.value_gap_width = max(0, int(value_gap_width))
        self.label_gap.setFixedWidth(self.gap_width)
        fixed = self.label_width + self.gap_width
        self.available_width = int(available_width)
        self.slider_width = max(self.MIN_SLIDER_WIDTH, self.available_width - fixed)
        self.slider.setFixedSize(self.slider_width, 28)
        self.row_total_width = fixed + self.slider_width
        if self.leading is not None:
            self.leading.setFixedWidth(max(0, self.row_total_width - self.PAIR_WIDTH - self.BOX_GAP))
        self.setFixedSize(self.row_total_width, self.ROW_HEIGHT)
        self.updateGeometry()


def slider_row(title, value_type, minimum, maximum, step, default, unit="", decimals=0, available_width=None, label_width=None):
    return LinkedSliderRow(
        title,
        value_type,
        minimum,
        maximum,
        step,
        default,
        unit,
        decimals,
        available_width=available_width,
        label_width=label_width,
    )


class SegmentedControl(QFrame):
    value_changed = Signal(str)

    def __init__(self, default="output", parent=None):
        super().__init__(parent)
        self.current_value = None
        self.setObjectName("Segmented")
        self.setFixedHeight(28)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        self.output_button = QPushButton("出力")
        self.output_button.setObjectName("output_mode_button")
        self.output_button.setProperty("buttonKind", "SegmentButton")
        self.output_button.setProperty("action_connected", True)
        self.output_button.setCheckable(True)
        self.output_button.setCursor(Qt.PointingHandCursor)

        self.monitoring_button = QPushButton("モニタ")
        self.monitoring_button.setObjectName("monitoring_mode_button")
        self.monitoring_button.setProperty("buttonKind", "SegmentButton")
        self.monitoring_button.setProperty("action_connected", True)
        self.monitoring_button.setCheckable(True)
        self.monitoring_button.setCursor(Qt.PointingHandCursor)

        self.output_button.clicked.connect(lambda: self.set_value("output"))
        self.monitoring_button.clicked.connect(lambda: self.set_value("monitoring"))

        layout.addWidget(self.output_button, 1)
        layout.addWidget(self.monitoring_button, 1)
        self.set_value(default, emit=False)

    def set_value(self, value, emit=True):
        if value not in {"output", "monitoring"}:
            return
        changed = self.current_value != value
        self.current_value = value
        self.output_button.setChecked(value == "output")
        self.monitoring_button.setChecked(value == "monitoring")
        if emit and changed:
            print(value)
            self.value_changed.emit(value)


def segmented_control():
    return SegmentedControl()


def status_bar():
    frame = card("StatusBar")
    frame.setFixedHeight(32)
    frame.value_labels = {}
    layout = QHBoxLayout(frame)
    layout.setContentsMargins(14, 0, 14, 0)
    layout.setSpacing(0)
    items = [
        ("状態", "待機中", "SuccessText"),
        ("遅延", "0 ms", "StatusValue"),
        ("推論", "0 ms", "StatusValue"),
    ]
    keys = ["status", "latency", "inference"]
    for index, (name, value, value_name) in enumerate(items):
        item = QWidget()
        item_layout = QHBoxLayout(item)
        item_layout.setContentsMargins(10, 0, 10, 0)
        item_layout.setSpacing(8)
        name_label = label(name, "Muted")
        value_label = label(value, value_name)
        frame.value_labels[keys[index]] = value_label
        item_layout.addWidget(name_label)
        item_layout.addWidget(value_label)
        item_layout.addStretch(1)
        layout.addWidget(item, 1)
        if index < len(items) - 1:
            divider = QFrame()
            divider.setObjectName("Divider")
            divider.setFixedSize(1, 16)
            layout.addWidget(divider)
    return frame


def empty_pill():
    frame = card("SmallCard")
    frame.setFixedHeight(34)
    frame.setMaximumWidth(300)
    layout = QHBoxLayout(frame)
    layout.setContentsMargins(11, 0, 13, 0)
    layout.setSpacing(10)
    icon = label("?", "Muted", Qt.AlignCenter)
    icon.setFixedSize(20, 20)
    layout.addWidget(icon)
    layout.addWidget(label("まだモデルが追加されていません", "SubText"))
    return frame


class FilePickerRow(QWidget):
    pathChanged = Signal(str)

    def __init__(self, label_text, file_filter, initial_path="", parent=None, allow_clear=False,
                 editable=False, unlink_tip=None):
        super().__init__(parent)
        self.setProperty("focusFileLocation", True)
        self.file_filter = file_filter
        self.full_path = initial_path or ""
        self.allow_clear = allow_clear

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        field_label = QLabel(label_text)
        field_label.setObjectName("DialogFieldLabel")
        root.addWidget(field_label)

        row = QHBoxLayout()
        row.setSpacing(10)
        self.display = QLineEdit()
        self.display.setReadOnly(not editable)
        if editable:
            self.display.textEdited.connect(self._path_edited)
        else:
            self.display.setFocusPolicy(Qt.NoFocus)
            self.display.setCursor(Qt.ArrowCursor)
        row.addWidget(self.display, 1)

        choose_btn = self.choose_button = QPushButton("選択")
        choose_btn.setObjectName("DialogOutlined")
        choose_btn.clicked.connect(self._choose_or_clear)
        row.addWidget(choose_btn)
        self.unlink_button = None
        if unlink_tip:
            self.unlink_button = QPushButton("解除")
            self.unlink_button.setObjectName("DialogOutlined")
            self.unlink_button.setToolTip(unlink_tip)
            self.unlink_button.clicked.connect(lambda: self.set_path(""))
            row.addWidget(self.unlink_button)
        if allow_clear and not editable:
            self.display.setCursor(Qt.PointingHandCursor)
            self.display.setToolTip(tr('クリックして画像を選択・変更'))
            self.display.setProperty('i18n_toolTip', 'クリックして画像を選択・変更')
            self.display.installEventFilter(self)

        root.addLayout(row)
        self.set_path(self.full_path)

    def set_path(self, path):
        self.full_path = path or ""
        if self.display.isReadOnly():
            self.display.setText(Path(self.full_path).name if self.full_path else tr("未選択"))
        else:
            self.display.setPlaceholderText(tr("未選択"))
            self.display.setText(self.full_path)
        self._update_path_controls()

    def _path_edited(self, text):
        # Preserve the draft and undo stack when pasting Explorer's quoted paths.
        text = text.strip()
        if len(text) >= 2 and text[0] == text[-1] == '"':
            text = text[1:-1]
        self.full_path = os.path.expanduser(os.path.expandvars(text))
        self._update_path_controls()

    def _update_path_controls(self):
        if not self.allow_clear or not self.display.isReadOnly():
            tip = self.full_path or 'ファイルを選択'
            self.display.setProperty('i18n_toolTip', tip)
            self.display.setToolTip(tr(tip))
        self.choose_button.setText('解除' if self.allow_clear and self.full_path else '選択')
        self.choose_button.setToolTip('画像の指定だけを解除します。元の画像ファイルは削除しません。'
                                      if self.allow_clear and self.full_path else 'ファイルを選択')
        if self.unlink_button is not None:
            self.unlink_button.setEnabled(bool(self.value()))
        self.pathChanged.emit(self.full_path)

    def _choose_or_clear(self):
        if not self.allow_clear or not self.full_path:
            self.choose_file()
        elif AppMessageDialog('画像の指定を解除',
                'このモデルの画像の指定を解除しますか？元の画像ファイルは削除しません。', self, confirm=True, confirm_text='解除').exec():
            self.set_path('')

    def eventFilter(self, obj, event):
        if event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton and self.isEnabled():
            self.choose_file()
            return True
        return super().eventFilter(obj, event)

    def retranslate(self):
        self.set_path(self.full_path)

    def choose_file(self):
        # The application customizes the dialog's children during Show. Keep
        # their owner alive until the modal loop and its callbacks have returned.
        dialog = QFileDialog(self, tr("ファイルを選択"), "", tr(self.file_filter))
        dialog.setOption(QFileDialog.DontUseNativeDialog, True)
        dialog.setFileMode(QFileDialog.ExistingFile)
        try:
            if dialog.exec():
                paths = dialog.selectedFiles()
                if paths:
                    self.set_path(paths[0])
        finally:
            dialog.deleteLater()

    def value(self):
        return self.full_path.strip()


class AppMessageDialog(QDialog):
    def __init__(self, title, message, parent=None, confirm=False, *, confirm_text="OK"):
        super().__init__(parent)
        self.setModal(True)
        self.setWindowTitle(title)
        self.setFixedSize(420, 230)
        self.setObjectName("AppMessageDialog")
        self.setStyleSheet(
            f"""
            QDialog#AppMessageDialog {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 18px; color: {TEXT}; font-family: "{font_family()}"; }}
            QLabel {{ background: transparent; border: none; }}
            QLabel#MessageIcon {{ background: {PURPLE_DARK}; border: 1px solid {BORDER}; border-radius: 18px; color: {PRIMARY}; font-size: 24px; font-weight: 800; }}
            QLabel#MessageTitle {{ color: {TEXT}; font-size: 20px; font-weight: 800; }}
            QLabel#MessageBody {{ color: {TEXT_SECONDARY}; font-size: 14px; font-weight: 500; }}
            QPushButton {{ background: {PRIMARY}; border: 1px solid {PRIMARY}; border-radius: 18px; color: {WHITE}; font-size: 13px; font-weight: 800; min-width: 140px; min-height: 36px; max-width: 140px; max-height: 36px; padding: 0 16px; }}
            QPushButton:hover {{ background: {PRIMARY_LIGHT}; border-color: {PRIMARY_LIGHT}; }}
            QPushButton:pressed {{ background: {PRIMARY_PRESSED}; border-color: {PRIMARY_PRESSED}; }}
            QPushButton#CancelAction {{ background: {CARD}; border-color: {BORDER_2}; color: {TEXT}; }}
            QPushButton#CancelAction:hover {{ background: {FIELD}; border-color: {PRIMARY}; }}
            QPushButton#CancelAction:pressed {{ background: {PURPLE_DARK}; }}
            QPushButton:focus {{ border: 2px solid {PRIMARY_LIGHT}; }}
            """
        )
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 22)
        root.setSpacing(10)

        icon = QLabel("!")
        icon.setObjectName("MessageIcon")
        icon.setFixedSize(36, 36)
        icon.setAlignment(Qt.AlignCenter)
        root.addWidget(icon, 0, Qt.AlignHCenter)

        title_label = QLabel(title)
        title_label.setObjectName("MessageTitle")
        title_label.setTextFormat(Qt.PlainText)
        title_label.setProperty('messageWrapWidth', 364)
        title_label.setAlignment(Qt.AlignCenter)
        root.addWidget(title_label)

        message_label = QLabel(message)
        message_label.setObjectName("MessageBody")
        message_label.setTextFormat(Qt.PlainText)
        message_label.setAlignment(Qt.AlignCenter)
        message_label.setProperty('messageWrapWidth', 364)
        root.addWidget(message_label)
        root.addStretch(1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        if confirm:
            cancel_button = QPushButton("キャンセル")
            cancel_button.setObjectName("CancelAction")
            cancel_button.setCursor(Qt.PointingHandCursor)
            cancel_button.clicked.connect(self.reject)
            footer.addWidget(cancel_button)
            cancel_button.setAutoDefault(False)
            cancel_button.setFocus()
        ok_button = QPushButton(confirm_text)
        if confirm:
            ok_button.setCursor(Qt.PointingHandCursor)
            ok_button.setAutoDefault(False)
        ok_button.clicked.connect(self.accept)
        footer.addWidget(ok_button)
        footer.addStretch(1)
        root.addLayout(footer)
        retranslate_tree(self)
        # Long translated warnings need more than the old fixed 230px height.
        self.setFixedHeight(max(230, root.sizeHint().height()))


class ModelPresetDialog(QDialog):
    def __init__(self, mode="add", preset=None, parent=None):
        super().__init__(parent)
        self.mode = mode
        self.preset = preset or {}
        self.action = "save"
        self.edits = {}
        self.setModal(True)
        self.setWindowTitle("モデルプリセットを追加" if mode == "add" else "モデルプリセットを編集")
        height = min(508, dialog_height_limit(self))
        self._compact = height < 508
        self.setFixedSize(680 if mode == "add" else 760, height)
        self.setObjectName("ModelPresetDialog")
        self.setStyleSheet(self._style_sheet())
        self._build()
        retranslate_tree(self)

    def _style_sheet(self):
        return f"""
            QDialog#ModelPresetDialog {{ background: {CARD}; color: {TEXT}; font-family: "{font_family()}"; }}
            QLabel {{ background: transparent; border: none; color: {TEXT_SECONDARY}; font-size: 13px; }}
            QLabel#DialogTitle {{ color: {TEXT}; font-size: 20px; font-weight: 700; }}
            QLabel#DialogSubText {{ color: {TEXT_MUTED}; font-size: 12px; }}
            QLabel#DialogFieldLabel {{ color: {TEXT_SECONDARY}; font-size: 13px; font-weight: 600; }}
            QLabel#DialogAvatarText {{ color: {TEXT_SECONDARY}; font-size: 42px; font-weight: 700; }}
            QFrame#DialogDivider {{ background: {BORDER}; border: none; }}
            QFrame#DialogAvatar {{ background: {PURPLE_DARK}; border: 1px solid {BORDER_2}; border-radius: 14px; }}
            QLineEdit {{ background: {FIELD}; border: 1px solid {BORDER}; border-radius: 10px; color: {TEXT}; font-size: 13px; padding: 0 12px; min-height: 38px; }}
            QKeySequenceEdit {{ min-height: 38px; max-height: 38px; background: transparent; border: none; padding: 0; }}
            QKeySequenceEdit QLineEdit {{ background: transparent; border: none; border-radius: 0; min-height: 26px; max-height: 26px; padding: 0 12px; color: {TEXT}; font-size: 13px; }}
            QPushButton {{ background: {FIELD}; border: 1px solid {BORDER_2}; border-radius: 10px; color: {TEXT}; font-size: 13px; font-weight: 700; min-width: 92px; min-height: 38px; padding: 0 16px; }}
            QPushButton#DialogPrimary {{ background: {PRIMARY}; border: 1px solid {PRIMARY}; color: {WHITE}; }}
            QPushButton#DialogPrimary:hover:enabled {{ background: {PRIMARY_LIGHT}; border-color: {PRIMARY_LIGHT}; }}
            QPushButton#DialogPrimary:pressed:enabled {{ background: {PRIMARY_PRESSED}; border-color: {PRIMARY_PRESSED}; }}
            QPushButton#DialogOutlined {{ background: {CARD}; border: 1px solid {BORDER_2}; color: {TEXT}; }}
            QPushButton#DialogOutlined:disabled {{ background: {FIELD}; border-color: {BORDER}; color: {TEXT_MUTED}; }}
            QPushButton#DialogDanger {{ background: transparent; border: 1px solid transparent; color: {ERROR_TEXT}; min-width: 80px; }}
            {button_feedback_style()}
        """

    def _make_name_field(self, parent_layout):
        field_label = QLabel("モデル名")
        field_label.setObjectName("DialogFieldLabel")
        parent_layout.addWidget(field_label)
        parent_layout.addSpacing(4)
        edit = QLineEdit()
        edit.setPlaceholderText("例: my_rvc_model")
        edit.setText(self.preset.get("name", ""))
        edit.setToolTip('表示名と画像は実時間・ファイル変換で共通です。モデルファイルは変更しません。')
        parent_layout.addWidget(edit)
        parent_layout.addSpacing(8 if self._compact else 12)
        self.edits["name"] = edit

    def _make_file_picker(self, parent_layout, key, label_text, file_filter):
        unlink_tip = "インデックスの指定だけを解除します。元のファイルは削除しません。" if key == "index_path" else None
        picker = FilePickerRow(label_text, file_filter, self.preset.get(key, ""),
                               allow_clear=key == "icon_path", editable=self.mode == "add",
                               unlink_tip=unlink_tip)
        picker.layout().setSpacing(4)
        if key == "icon_path" and hasattr(self, "preview_avatar"):
            picker.pathChanged.connect(self.preview_avatar.set_icon)
            self.preview_avatar.setCursor(Qt.PointingHandCursor)
            self.preview_avatar.setToolTip(tr('クリックして画像を選択・変更'))
            self.preview_avatar.setProperty('i18n_toolTip', 'クリックして画像を選択・変更')
            self.preview_avatar.installEventFilter(picker)
        parent_layout.addWidget(picker)
        parent_layout.addSpacing(8 if self._compact else 12)
        self.edits[key] = picker

    def data(self):
        return {
            "name": self.edits["name"].text().strip(),
            "icon_path": self.edits["icon_path"].value(),
            "model_path": self.edits["model_path"].value(),
            "index_path": self.edits["index_path"].value(),
        }

    def accept(self):
        if self.action != "delete" and not self.edits["name"].text().strip():
            AppMessageDialog("入力が必要です", "モデル名を入力してください。", self).exec()
            self.edits["name"].setFocus()
            return
        # Allow metadata edits while model storage is offline. Changing either
        # conversion path makes the pair a new selection, so check both files.
        changed = self.mode == "add" or any(
            self.edits[key].value() != (self.preset.get(key) or "")
            for key in ("model_path", "index_path")
        )
        for key, suffixes in (("model_path", (".pth",)), ("index_path", (".index",)),
                              ("icon_path", (".png", ".jpg", ".jpeg", ".webp"))):
            picker = self.edits[key]
            path = picker.value()
            if not path and key != "model_path":
                continue
            if key == "icon_path":
                if self.mode == "edit" and path == self.preset.get(key):
                    continue
            elif path and not changed:
                continue
            if not path.lower().endswith(suffixes):
                message = {
                    "model_path": "モデルファイルは .pth を選択してください。",
                    "index_path": "インデックスには .index ファイルを選択してください。",
                }.get(key, picker.file_filter)
            elif not Path(path).is_file():
                message = "ファイルが見つかりません。"
            else:
                continue
            AppMessageDialog("ファイルを選択", message, self).exec()
            if picker.display.isReadOnly():
                picker.choose_button.setFocus()
            else:
                picker.display.setFocus()
                picker.display.selectAll()
            return
        super().accept()

    def _delete(self):
        self.action = "delete"
        super().accept()

    def _build(self):
        root = QVBoxLayout(self)
        inset = 12 if self._compact else 28
        root.setContentsMargins(34, inset, 34, inset)
        root.setSpacing(0)
        header = QVBoxLayout()
        header.setSpacing(3 if self._compact else 6)
        title = QLabel("モデルプリセットを追加" if self.mode == "add" else "モデルプリセットを編集")
        title.setObjectName("DialogTitle")
        subtitle = QLabel("モデル名と .pth ファイルは必須です。画像と .index ファイルは任意です。")
        subtitle.setObjectName("DialogSubText")
        header.addWidget(title)
        header.addWidget(subtitle)
        root.addLayout(header)
        root.addSpacing(9 if self._compact else 22)
        body = QHBoxLayout() if self.mode == "edit" else QVBoxLayout()
        body.setSpacing(28 if self.mode == "edit" else 0)
        if self.mode == "edit":
            self.preview_avatar = avatar(156, self.preset.get("icon_path", ""))
            body.addWidget(self.preview_avatar, 0, Qt.AlignTop)
            fields = QVBoxLayout()
            body.addLayout(fields, 1)
        else:
            fields = body
        fields.setSpacing(0)
        self._make_name_field(fields)
        self._make_file_picker(fields, "icon_path", "アイコン画像", "画像ファイル (*.png *.jpg *.jpeg *.webp)")
        self._make_file_picker(fields, "model_path", "モデルファイル (.pth)", "モデルファイル (*.pth)")
        self._make_file_picker(fields, "index_path", "インデックスファイル (.index)", "インデックスファイル (*.index)")
        if self.mode == "edit":
            fields.addStretch(1)
        if self._compact:
            # Keep the name and file pickers scrollable with the actions always visible.
            body.setContentsMargins(0, 0, 0, 0)
            form = QWidget()
            form.setLayout(body)
            scroll = QScrollArea()
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.setWidget(form)
            scroll.setStyleSheet(
                f"QScrollArea, QScrollArea > QWidget > QWidget {{ background: {CARD}; }}"
                "QLineEdit, QPushButton#DialogOutlined { min-height: 32px; }")
            root.addWidget(scroll, 1)
        else:
            root.addLayout(body)
            root.addStretch(1)
        divider = QFrame()
        divider.setObjectName("DialogDivider")
        divider.setFixedHeight(1)
        root.addWidget(divider)
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 8 if self._compact else 16, 0, 0)
        footer.setSpacing(12)
        footer_frame = QFrame()
        footer_frame.setFixedHeight(48 if self._compact else 72)
        footer_frame.setLayout(footer)
        if self.mode == "edit":
            delete_btn = QPushButton("削除")
            delete_btn.setObjectName("DialogDanger")
            delete_btn.setToolTip('このモデルを一覧から削除します。モデルファイルは削除しません。')
            delete_btn.clicked.connect(self._delete)
            footer.addWidget(delete_btn)
        footer.addStretch(1)
        ok_btn = QPushButton("追加" if self.mode == "add" else "保存")
        ok_btn.setObjectName("DialogPrimary")
        ok_btn.setToolTip('追加' if self.mode == 'add' else '保存')
        ok_btn.clicked.connect(self.accept)
        cancel_btn = QPushButton("キャンセル")
        cancel_btn.setObjectName("DialogOutlined")
        cancel_btn.setToolTip('この編集を破棄して閉じます。')
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)
        footer.addWidget(ok_btn)
        self.setTabOrder(cancel_btn, ok_btn)
        root.addWidget(footer_frame)


