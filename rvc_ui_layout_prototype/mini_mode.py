"""Small presentation-only controller. The main window owns all audio state."""
from PySide6.QtCore import Qt, QTimer, QPoint, QRectF, QEvent, QSignalBlocker, QSize
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget, QLabel, QHBoxLayout, QVBoxLayout, QSizePolicy
from press_feedback import FeedbackButton as QPushButton
from widgets import IconAvatar, RoundedMenu, popup_menu_style, AppMessageDialog, route_toggle_style, show_route_check
from click_volume import VolumeButton
from ui_i18n import tr, font_family, backend_message_source
from theme_manager import current, is_dark
from window_presentation import PreparedDialog


class ModelPopup(RoundedMenu):
    def mousePressEvent(self, event):
        # Set on each outside press: Qt clears this attribute on new mouse events.
        # Closing the popup must not replay that click onto its opening button.
        if not self.rect().contains(event.position().toPoint()):
            self.setAttribute(Qt.WA_NoMouseReplay, True)
        super().mousePressEvent(event)


class MiniWindow(PreparedDialog):
    OUTER_MARGIN = 24
    COLLAPSED_HEIGHT = 132

    def __init__(self, owner):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint)
        self.owner = owner
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle('Blackwhale RVCv2 Client — Mini')
        self.setWindowIcon(owner.windowIcon())
        self.setModal(False)
        self._signature = None
        self._avatar_path = None
        self._drag_offset = None
        self._model_menu = None
        self._avatar_pressed = False
        saved = owner.ui_state.get('mini_window', {})
        saved = saved if isinstance(saved, dict) else {}
        self.pinned = saved.get('always_on_top', True) is not False
        self.setWindowFlag(Qt.WindowStaysOnTopHint, self.pinned)
        root = QVBoxLayout(self)
        root.setContentsMargins(self.OUTER_MARGIN, self.OUTER_MARGIN,
                                self.OUTER_MARGIN, self.OUTER_MARGIN)
        root.setSpacing(12)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.model_group = QWidget()
        self.model_group.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.model_group.setFixedHeight(42)
        model_layout = QHBoxLayout(self.model_group)
        model_layout.setContentsMargins(0, 0, 0, 0)
        model_layout.setSpacing(8)
        self.avatar = IconAvatar(42)
        self.avatar.setCursor(Qt.PointingHandCursor)
        self.avatar.installEventFilter(self)
        model_layout.addWidget(self.avatar)
        self.details = QWidget()
        self.details.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        details = QVBoxLayout(self.details)
        details.setContentsMargins(0, 0, 0, 0)
        details.setSpacing(0)
        self.model = QPushButton()
        self.model.setObjectName('MiniModel')
        self.model.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.model.clicked.connect(self.choose_model)
        self.status = QLabel()
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.status.setAttribute(Qt.WA_TransparentForMouseEvents)
        details.addWidget(self.model, 0, Qt.AlignLeft)
        details.addWidget(self.status)
        model_layout.addWidget(self.details, 1)
        top.addWidget(self.model_group, 1)
        # Reserve a centre column, but let the decorative drag handle rise into
        # the top margin without being clipped by a row/container.
        logo_slot = QWidget()
        logo_slot.setFixedSize(36, 36)
        logo_slot.setAttribute(Qt.WA_TransparentForMouseEvents)
        top.addWidget(logo_slot)
        self.logo = QLabel(self)
        self.logo.setFixedSize(36, 36)
        self.logo.setAlignment(Qt.AlignCenter)
        self.logo.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.metrics_group = QWidget()
        self.metrics_group.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.metrics_group.setFixedHeight(36)
        metrics_layout = QHBoxLayout(self.metrics_group)
        metrics_layout.setContentsMargins(0, 0, 0, 0)
        metrics_layout.setSpacing(8)
        metrics_layout.addStretch(1)
        self.latency_button = QPushButton()
        self.latency_button.setObjectName('MiniMetric')
        self.latency_button.setFixedSize(72, 36)
        self.latency_button.clicked.connect(self.show_error)
        metrics_layout.addWidget(self.latency_button)
        self.restore = QPushButton()
        self.restore.clicked.connect(owner.leave_mini_mode)
        metrics_layout.addWidget(self.restore)
        top.addWidget(self.metrics_group, 1)
        root.addLayout(top)
        controls = QHBoxLayout()
        controls.setSpacing(6)
        self.buttons = {}
        self.volume_button = VolumeButton(owner, ('output', 'monitor'), self)
        for key in ('convert', 'output', 'monitor', 'passthrough'):
            button = QPushButton()
            button.setCheckable(True)
            if key in ('output', 'monitor'):
                button.setProperty('routeToggle', True)
                button.setIconSize(QSize(11, 11))
            button.setFixedHeight(30)
            button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            button.clicked.connect(lambda checked=False, key=key: self.dispatch(key))
            controls.addWidget(button, 1 if key in ('output', 'monitor') else 2)
            if key == 'output':
                controls.addWidget(self.volume_button)
            self.buttons[key] = button
        self.buttons['passthrough'].setObjectName('MiniPassthrough')
        root.addLayout(controls)
        for button in self.findChildren(QPushButton):
            button.setCursor(Qt.PointingHandCursor)
        self.timer = QTimer(self)
        self.timer.setInterval(150)
        self.timer.timeout.connect(self.sync)
        owner.destroyed.connect(self.deleteLater)
        QApplication.instance().screenRemoved.connect(self.clamp_to_screen)
        self.sync()
        position = saved.get('position')
        if (isinstance(position, list) and len(position) == 2
                and all(type(x) is int and abs(x) < 1000000 for x in position)):
            self.move(*position)
        else:
            self.move(owner.pos() + QPoint(24, 60))

    def sync(self):
        from ui_i18n import language
        signature = (language, is_dark(), self.devicePixelRatioF())
        if signature != self._signature:
            self._signature = signature
            c = current()
            self.setStyleSheet(f'''
                QWidget {{ color: {c['TEXT']}; font-family: "{font_family()}"; font-size: 12px; }}
                QLabel {{ background: transparent; }}
                QPushButton {{ background: {c['FIELD']}; border: 1px solid {c['BORDER']};
                    border-radius: 7px; padding: 5px 8px; }}
                QPushButton:hover:enabled {{ background: {c['BUTTON_HOVER']}; border-color: {c['PRIMARY']}; }}
                QPushButton:pressed:enabled {{ background: {c['BUTTON_PRESSED']}; }}
                QPushButton:checked {{ background: {c['PRIMARY']}; color: {c['WHITE']}; border-color: {c['PRIMARY']}; }}
                QPushButton:checked:pressed:enabled {{ background: {c['PRIMARY_PRESSED']}; }}
                QPushButton:disabled {{ color: {c['TEXT_MUTED']}; }}
                QPushButton#MiniPassthrough:checked {{ background: {c['DANGER']}; color: #F9FAFC; }}
                QPushButton#MiniModel {{ background: transparent; border: none; text-align: left; padding: 0; font-size: 13px; font-weight: 600; }}
                QPushButton#MiniMetric {{ background: transparent; border: none; padding: 0 4px; font-size: 11px; text-align: center; }}
                {route_toggle_style()}
                QPushButton[routeToggle="true"] {{ padding: 0 3px; }}
            ''')
            self.restore.setText(tr('全体モード'))
            self.restore.setFixedSize(self.restore.fontMetrics().horizontalAdvance(self.restore.text()) + 20, 30)
            self.restore.setToolTip(tr('全体モード'))
            from icon_assets import caption_pixmap
            scale = self.devicePixelRatioF()
            # Use the main caption's single-pass sizing, in the existing 36px slot.
            logo = caption_pixmap(scale, 36)
            self.logo.setPixmap(logo)
            self.model.setToolTip(tr('モデルを選択'))
            self.volume_button.refresh_text()
            for key, text in (('output', '出力'), ('monitor', 'モニタ'), ('passthrough', 'パススルー')):
                self.buttons[key].setText(tr(text))
            # Accommodate long English labels without changing the main window.
            width = max(400, sum(self.fontMetrics().horizontalAdvance(tr(t)) + 25 for t in
                        ('変換開始', '出力', 'モニタ', 'パススルー')) + 104)
            # Equal side groups keep the logo at the actual window centre, even
            # when translations change the width of the right-hand controls.
            metric = self.latency_button
            metric.ensurePolished()
            required = max(metric.fontMetrics().horizontalAdvance(tr(key)) for key in ('エラー詳細', '準備状況'))
            metric.setFixedWidth(max(72, required + 10))
            width = max(width, 48 + 36 + 16 + 2 * (metric.width() + 8 + self.restore.width()))
            route_width = max(self.fontMetrics().horizontalAdvance(tr(t)) + 27 for t in ('出力', 'モニタ'))
            side_width = max(self.fontMetrics().horizontalAdvance(tr(t)) + 24 for t in ('変換開始', '変換停止', 'パススルー'))
            for key in ('output', 'monitor'):
                self.buttons[key].setMinimumWidth(route_width)
            width = max(width, 48 + 24 + self.volume_button.width() + 2 * (route_width + side_width))
            self.setFixedSize(width, self.COLLAPSED_HEIGHT)
            self._position_logo()
            self.update()
        owner = self.owner
        preset = owner._selected_preset() or {}
        name = preset.get('name') or tr('未選択')
        metrics = self.model.fontMetrics()
        available = max(1, self.details.width())
        text = metrics.elidedText(name, Qt.ElideRight, max(1, available - 4))
        self.model.setText(text)
        self.model.setFixedWidth(min(available, metrics.horizontalAdvance(text) + 4))
        path = preset.get('icon_path', '')
        if path != self._avatar_path:
            self._avatar_path = path
            self.avatar.set_icon(path)
        status = (tr('原音送出中') if owner._passthrough_enabled() and owner._processing_state == 'running'
                  else owner.footer_status_label.text())
        self.status.setText(self.status.fontMetrics().elidedText(status, Qt.ElideRight, max(80, self.status.width())))
        self.status.setToolTip(status)
        self.status.setStyleSheet('color: %s;' % current()['TEXT_SECONDARY'])
        title, reason = self._details()
        self.latency_button.setText(tr(title) if reason else owner.footer_delay_label.text())
        self.latency_button.setToolTip(tr(reason))
        self.latency_button.setEnabled(bool(reason))
        self.latency_button.setAttribute(Qt.WA_TransparentForMouseEvents, not bool(reason))
        self.latency_button.setCursor(Qt.PointingHandCursor if reason else Qt.ArrowCursor)
        source = dict(convert=owner.footer_action_button, output=owner.footer_mode_switch.output_button,
                      monitor=owner.footer_mode_switch.monitor_button, passthrough=owner.passthrough_button)
        can_interact = QApplication.activeModalWidget() is None
        self.volume_button.setEnabled(can_interact)
        for key, button in self.buttons.items():
            button.setChecked(source[key].isChecked())
            if key in ('output', 'monitor'):
                show_route_check(button)
            button.setEnabled(can_interact and source[key].isEnabled())
            button.setToolTip(source[key].toolTip())
        self.buttons['convert'].setText(tr('変換停止' if source['convert'].isChecked() else '変換開始'))
        self.status.setStyleSheet('color: %s;' % current()[
            'DANGER' if source['passthrough'].isChecked() else 'TEXT_SECONDARY'])

    def set_volume(self, key, value):
        source = getattr(self.owner, 'footer_' + key + '_volume_slider')
        if QApplication.activeModalWidget() is None and source.isEnabled():
            source.setValue(value)
        self.sync()

    def dispatch(self, key):
        if QApplication.activeModalWidget() is not None:
            self.sync()
            return
        source = dict(convert=self.owner.footer_action_button,
                      output=self.owner.footer_mode_switch.output_button,
                      monitor=self.owner.footer_mode_switch.monitor_button,
                      passthrough=self.owner.passthrough_button)[key]
        if source.isEnabled():
            # Use the same handlers, including the user's passthrough confirmation.
            source.click()
        self.sync()

    def choose_model(self):
        if QApplication.activeModalWidget() is not None:
            return
        if self._model_menu is not None and self._model_menu.isVisible():
            self._model_menu.close()
            return
        menu = ModelPopup(self)
        self._model_menu = menu
        menu.setStyleSheet(popup_menu_style())
        for preset in self.owner._visible_presets():
            action = menu.addAction(preset.get('name', ''))
            action.setCheckable(True)
            action.setChecked(preset['id'] == self.owner.selected_preset_id)
            action.triggered.connect(lambda checked=False, key=preset['id']: self.owner.select_preset(key))
        try:
            menu.exec(self.model.mapToGlobal(self.model.rect().bottomLeft()))
        finally:
            self._model_menu = None
            menu.deleteLater()
        self.sync()

    def _details(self):
        reason = self.owner._processing_reason
        preparing = reason and self.owner._processing_state == 'loading'
        return ('準備状況' if preparing else 'エラー詳細',
                backend_message_source(reason or getattr(self.owner, '_monitor_status', '')))

    def show_error(self):
        title, reason = self._details()
        if reason and QApplication.activeModalWidget() is None:
            dialog = AppMessageDialog(title, tr(reason), self)
            dialog.exec()
            dialog.deleteLater()

    def remember(self):
        self.owner.ui_state['mini_window'] = dict(position=[self.x(), self.y()], always_on_top=self.pinned)
        self.owner._save_ui_state()

    def clamp_to_screen(self, *args):
        screen = QApplication.screenAt(self.geometry().center()) or self.owner.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        bounds = screen.availableGeometry()
        self.move(max(bounds.left(), min(self.x(), bounds.right() - self.width() + 1)),
                  max(bounds.top(), min(self.y(), bounds.bottom() - self.height() + 1)))

    def set_pinned(self, checked):
        self.pinned = bool(checked)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, self.pinned)
        self.show()
        self.remember()

    def contextMenuEvent(self, event):
        menu = RoundedMenu(self)
        menu.setStyleSheet(popup_menu_style())
        menu.addAction(tr('全体モード'), self.owner.leave_mini_mode)
        pin = menu.addAction(tr('常に手前に表示'))
        pin.setCheckable(True)
        pin.setChecked(self.pinned)
        pin.triggered.connect(self.set_pinned)
        menu.addAction(tr('プログラム設定'), self.open_settings)
        tray = getattr(self.owner, 'tray_controller', None)
        if tray is not None:
            # The shared action may still be disabled from an earlier settings
            # dialog. Refresh now, just as opening the tray menu does.
            tray.retranslate()
            menu.addSeparator()
            menu.addAction(tr('トレイに隠す'), self.hide)
            menu.addAction(tr('完全に終了'), tray.quit)
            if tray.restart_action is not None:
                menu.addAction(tray.restart_action)
        menu.exec(event.globalPos())
        menu.deleteLater()

    def open_settings(self):
        self.owner.open_program_settings()

    def _position_logo(self):
        self.logo.move((self.width() - self.logo.width()) // 2, 8)
        self.logo.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'logo'):
            self._position_logo()

    def showEvent(self, event):
        super().showEvent(event)
        self.clamp_to_screen()
        self.sync()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        if self.volume_button.panel is not None:
            self.volume_button.panel.hide()
        if self._model_menu is not None:
            self._model_menu.close()
        super().hideEvent(event)

    def closeEvent(self, event):
        event.ignore()
        self.owner.leave_mini_mode()

    def reject(self):
        self.owner.leave_mini_mode()

    def eventFilter(self, watched, event):
        if watched is self.avatar:
            if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                self._avatar_pressed = True
                return True
            if event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                pressed = self._avatar_pressed
                self._avatar_pressed = False
                if pressed and self.avatar.rect().contains(event.position().toPoint()):
                    self.choose_model()
                return True
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.pos()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, event):
        if self._drag_offset is not None:
            self._drag_offset = None
            self.clamp_to_screen()
            self.remember()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.owner.leave_mini_mode()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(current()['BG']))
        painter.setPen(QPen(QColor(current()['BORDER_2']), 1))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 8, 8)


class MiniModeActions:
    def enter_mini_mode(self):
        # The mini window only drives realtime conversion.
        if QApplication.activeModalWidget() is not None or getattr(self, '_file_mode', False):
            return
        if getattr(self, '_mini_window', None) is None:
            self._mini_window = MiniWindow(self)
        self._mini_mode = True
        self.hide()
        self._mini_window.show()
        self._mini_window.raise_()
        self._mini_window.activateWindow()

    def leave_mini_mode(self):
        if QApplication.activeModalWidget() is not None:
            return
        mini = getattr(self, '_mini_window', None)
        if mini is not None:
            mini.remember()
            mini.hide()
        self._mini_mode = False
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def toggle_mini_mode(self):
        if getattr(self, '_mini_mode', False):
            self.leave_mini_mode()
        else:
            self.enter_mini_mode()
