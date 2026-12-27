"""Click-only gain presentation, using the owner's existing gain/mute handlers."""
from PySide6.QtCore import Qt, QEvent, QPoint, QRectF, QSignalBlocker, QTimer
from PySide6.QtGui import QPainter, QColor, QPen
from PySide6.QtWidgets import QApplication, QWidget, QHBoxLayout, QVBoxLayout, QLabel, QAbstractSpinBox
from widgets import MuteButton, MaterialSlider, DisplaySpinBox, gain_editor_style
from theme_manager import current
from ui_i18n import tr


class VolumeButton(MuteButton):
    def __init__(self, owner, keys, parent=None, embedded=False):
        super().__init__(parent)
        self.owner, self.keys, self.embedded = owner, tuple(keys), embedded
        self.panel = None
        self.setProperty('muteButton', False)
        self.clicked.connect(self.toggle_popup)
        if embedded:
            parent.installEventFilter(self)
            self._place()
        self.refresh_text()

    def refresh_text(self):
        title = {'input': '入力音量', 'output': '出力音量', 'monitor': 'モニタ音量'}
        text = ' / '.join(tr(title[key]) for key in self.keys)
        self.setToolTip(text)
        self.setAccessibleName(text)

    def _place(self):
        self.move(4, (self.parentWidget().height() - self.height()) // 2)
        self.raise_()

    def eventFilter(self, watched, event):
        if self.embedded and watched is self.parentWidget() and event.type() in (QEvent.Resize, QEvent.Show):
            self._place()
        return super().eventFilter(watched, event)

    def toggle_popup(self):
        if QApplication.activeModalWidget() is not None:
            self.setChecked(False)
            return
        if self.panel is not None and self.panel.isVisible():
            self.panel.hide()
            return
        host = self.window()
        for panel in host.findChildren(VolumePopover):
            panel.hide()
        if self.panel is None:
            self.panel = VolumePopover(self)
        self.panel.open()

    def paintEvent(self, event):
        c = current()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self.isChecked() or self.underMouse() or self.hasFocus():
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c['BUTTON_HOVER'] if not self.isChecked() else c['PRIMARY']))
            p.drawRoundedRect(QRectF(self.rect()), 6, 6)
        ink = QColor(c['WHITE'] if self.isChecked() else c['TEXT_SECONDARY'])
        self.paint_speaker(p, self.GLYPH_LEFT + 4, self.height() / 2, ink)


class VolumePopover(QWidget):
    def __init__(self, button):
        super().__init__(button.window(), Qt.Tool | Qt.FramelessWindowHint)
        self.button, self.owner = button, button.owner
        self._gain_host = button.window()
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.rows = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)
        for key in button.keys:
            row = QHBoxLayout()
            row.setSpacing(10)
            title = QLabel()
            slider = MaterialSlider(Qt.Horizontal)
            slider.setRange(-31, 30)
            field = DisplaySpinBox()
            field.setRange(-31, 30)
            field.setSuffix(' dB')
            field.setFixedSize(74, 30)
            field.setAlignment(Qt.AlignCenter)
            field.setButtonSymbols(QAbstractSpinBox.NoButtons)
            field.setKeyboardTracking(False)
            slider.valueChanged.connect(lambda value, k=key: self.apply(k, value))
            field.valueChanged.connect(lambda value, k=key: self.apply(k, value))
            row.addWidget(title)
            title.setVisible(not button.embedded)
            row.addWidget(slider, 1)
            row.addWidget(field)
            if key == 'monitor':
                # Shared output has no independent gain. A mute left over from
                # a separate endpoint must still be reversible on both panels.
                self.unmute_monitor = MuteButton()
                self.unmute_monitor.setChecked(True)
                self.unmute_monitor.clicked.connect(self._unmute_shared_monitor)
                row.addWidget(self.unmute_monitor)
            layout.addLayout(row)
            self.rows[key] = (title, slider, field)
        self.timer = QTimer(self)
        self.timer.setInterval(150)
        self.timer.timeout.connect(self.sync)
        QApplication.instance().applicationStateChanged.connect(self._app_state)

    def _app_state(self, state):
        if state != Qt.ApplicationActive:
            self.hide()

    def source(self, key):
        return getattr(self.owner, 'footer_' + key + '_volume_slider')

    def apply(self, key, value):
        source = self.source(key)
        if source.isEnabled() and QApplication.activeModalWidget() is None:
            source.setValue(value)
        self.sync()

    def _unmute_shared_monitor(self):
        if (QApplication.activeModalWidget() is None and not self.owner._file_mode_active()
                and not self.owner.monitor_volume_row.isEnabled()):
            self.owner.monitor_mute_button.setChecked(False)
        self.sync()

    def sync(self):
        c = current()
        for key, (title, slider, field) in self.rows.items():
            source = self.source(key)
            title.setText(tr({'input': '入力', 'output': '出力', 'monitor': 'モニタ'}[key]))
            title.setStyleSheet(f'color: {c["TEXT"]}; background: transparent; border: none;')
            title.setFixedWidth(max(52, title.fontMetrics().horizontalAdvance(title.text()) + 4))
            style = gain_editor_style()
            if field.styleSheet() != style:
                field.setStyleSheet(style)
            if field.specialValueText() != tr('ミュート'):
                field.setSpecialValueText(tr('ミュート'))
            slider.setEnabled(source.isEnabled())
            field.setEnabled(source.isEnabled())
            if key == 'monitor':
                muted_shared = (not self.owner.monitor_volume_row.isEnabled()
                                and self.owner._muted('monitor') and not self.owner._file_mode_active())
                self.unmute_monitor.setVisible(muted_shared)
                self.unmute_monitor.setChecked(True)
                tip = tr('モニタのミュートを解除してください。')
                self.unmute_monitor.setToolTip(tip)
                self.unmute_monitor.setAccessibleName(tip)
            slider.setAccessibleName(tr(getattr(self.owner, key + '_volume_row').title))
            field.setAccessibleName(slider.accessibleName())
            hint = getattr(self.owner, key + '_volume_row').toolTip() or slider.accessibleName()
            slider.setToolTip(hint)
            field.setToolTip(hint)
            with QSignalBlocker(slider), QSignalBlocker(field):
                slider.setValue(source.value())
                if field.value() != source.value():
                    field.setValue(source.value())
        self.button.refresh_text()
        self.update()

    def open(self):
        self.owner._sync_footer_gains()
        self.sync()
        anchor = self.button.parentWidget() if self.button.embedded else self._gain_host
        self.setFixedSize(anchor.width(),
                          20 + len(self.rows) * 30 + (len(self.rows) - 1) * 8)
        point = anchor.mapToGlobal(QPoint(0, anchor.height()))
        bounds = anchor.screen().availableGeometry()
        x = max(bounds.left(), min(point.x(), bounds.right() - self.width() + 1))
        y = point.y()
        if y + self.height() > bounds.bottom() + 1:
            y = anchor.mapToGlobal(QPoint()).y() - self.height()
        self.move(x, max(bounds.top(), y))
        self.show()
        self.raise_()
        self.button.setChecked(True)
        self.timer.start()
        QApplication.instance().installEventFilter(self)

    def hideEvent(self, event):
        self.timer.stop()
        QApplication.instance().removeEventFilter(self)
        self.button.setChecked(False)
        for key, (_, _, field) in self.rows.items():
            if self.source(key).isEnabled():
                field.interpretText()
            field.clearFocus()
        super().hideEvent(event)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.MouseButtonPress:
            point = event.globalPosition().toPoint()
            if not self.rect().contains(self.mapFromGlobal(point)) and not self.button.rect().contains(self.button.mapFromGlobal(point)):
                self.hide()
        elif ((watched is self._gain_host and event.type() in (QEvent.Hide, QEvent.Move, QEvent.Resize))
              or (watched is self.button and event.type() == QEvent.Hide)):
            self.hide()
        return super().eventFilter(watched, event)

    def paintEvent(self, event):
        c = current()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(c['BORDER_2']), 1))
        p.setBrush(QColor(c['BG']))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 10, 10)


def attach_device_volume(owner, combo, key):
    combo.setStyleSheet('QComboBox { padding-left: 38px; }')
    return VolumeButton(owner, (key,), combo, embedded=True)
