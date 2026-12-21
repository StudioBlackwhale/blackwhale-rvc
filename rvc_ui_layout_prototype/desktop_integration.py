"""Tray lifecycle and shortcuts to existing UI actions; no audio processing."""
import hashlib
import os
import sys
from pathlib import Path
import time

# This module is also imported directly by the single-instance IPC helper.
_root = str(Path(__file__).resolve().parent.parent)
if _root not in sys.path:
    sys.path.insert(0, _root)

from PySide6.QtCore import QEvent, QLockFile, QObject, Qt, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from design_tokens import BORDER, BORDER_2, FONT_FAMILY, PRIMARY_LIGHT, TEXT, TEXT_MUTED, WHITE
from ui_i18n import tr, font_family
from widgets import popup_menu_style, RoundedMenu
from windows_identity import APP_NAME


class SingleInstance(QObject):
    restore_requested = Signal()

    def __init__(self, project_root, data_dir, parent=None):
        super().__init__(parent)
        identity = os.path.normcase(str(Path(project_root).resolve())) + "\0" + str(Path(data_dir).resolve())
        digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
        self.name = "NewRVCv2-" + digest
        Path(data_dir).mkdir(parents=True, exist_ok=True)
        self.lock = QLockFile(str(Path(data_dir) / (self.name + ".lock")))
        self.lock.setStaleLockTime(0)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        self.server.setMaxPendingConnections(4)
        self.server.newConnection.connect(self._accept_connections)
        self._owned = False

    def acquire(self):
        if not self.lock.tryLock(0):
            if self.lock.error() != QLockFile.LockFailedError:
                raise RuntimeError("起動ロックを作成できません。設定フォルダーのアクセス権を確認してください。")
            # The first process listens before constructing/loading the main window.
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                socket = QLocalSocket()
                socket.connectToServer(self.name)
                if socket.waitForConnected(500):
                    socket.write(b"show\n")
                    socket.flush()
                    acknowledged = socket.waitForReadyRead(1500) and bytes(socket.readLine(16)) == b"ok\n"
                    socket.disconnectFromServer()
                    if acknowledged:
                        return False
                socket.abort()
                time.sleep(0.05)
            raise RuntimeError("起動済みのアプリに接続できません。少し待ってから再試行してください。")
        self._owned = True
        QLocalServer.removeServer(self.name)
        if not self.server.listen(self.name):
            self.close()
            raise RuntimeError("アプリの起動受付を開始できません。")
        return True

    def _accept_connections(self):
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            socket.setReadBufferSize(16)
            socket.readyRead.connect(lambda socket=socket: self._read_request(socket))
            socket.disconnected.connect(socket.deleteLater)
            QTimer.singleShot(1000, socket, socket.abort)
            self._read_request(socket)

    def _read_request(self, socket):
        if socket.canReadLine():
            if bytes(socket.readLine(16)) == b"show\n":
                self.restore_requested.emit()
                socket.write(b"ok\n")
                socket.flush()
            socket.disconnectFromServer()
        elif socket.bytesAvailable() >= 16:
            socket.abort()

    def close(self):
        if self._owned:
            self.server.close()
            self.lock.unlock()
            self._owned = False


class TrayController(QObject):
    def __init__(self, window, parent=None):
        super().__init__(parent or window)
        self.window = window
        window.tray_controller = self
        self.app = QApplication.instance()
        self._exiting = False
        self._closed = False
        self.restart_requested = False
        self.compute_restart_requested = False
        from icon_assets import application_icon
        self.tray = QSystemTrayIcon(application_icon(True), self)
        self.menu = RoundedMenu(window)
        self._menu_font = None
        self._apply_menu_style()
        self.show_action = self.menu.addAction("")
        self.show_action.setIcon(window.windowIcon() if not window.windowIcon().isNull() else self.app.windowIcon())
        self.show_action.setIconVisibleInMenu(True)
        self.mini_action = self.menu.addAction('')
        self.mini_action.triggered.connect(window.toggle_mini_mode)
        self.menu.addSeparator()
        self.status_action = self.menu.addAction("")
        self.status_action.setEnabled(False)
        self.convert_action = self.menu.addAction("")
        self.output_action = self.menu.addAction("")
        self.monitor_action = self.menu.addAction("")
        self.output_action.setCheckable(True)
        self.monitor_action.setCheckable(True)
        self.menu.addSeparator()
        self.close_to_tray_action = self.menu.addAction("")
        self.close_to_tray_action.setCheckable(True)
        self.quit_action = self.menu.addAction("")
        from rvc_ui_layout_prototype.app_environment import PROFILE
        self.restart_action = self.menu.addAction("") if PROFILE.development else None
        if self.restart_action is not None:
            self.restart_action.triggered.connect(self.restart)
        self.show_action.triggered.connect(self.restore)
        self.convert_action.triggered.connect(self._convert)
        self.output_action.triggered.connect(lambda: self._toggle_route("output_button"))
        self.monitor_action.triggered.connect(lambda: self._toggle_route("monitor_button"))
        self.close_to_tray_action.triggered.connect(self._set_close_to_tray)
        self.quit_action.triggered.connect(self.quit)
        self.menu.aboutToShow.connect(self.retranslate)
        window.backend_controller.processing_status_changed.connect(self._sync_controls)
        window.footer_mode_switch.changed.connect(self._sync_controls)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self._activated)
        self.tray.setToolTip(APP_NAME)
        self.retranslate()
        self.tray.show()
        window.installEventFilter(self)
        self.app.aboutToQuit.connect(self.shutdown)
        self.app.commitDataRequest.connect(self.shutdown)

    def _apply_menu_style(self):
        family = font_family()
        if family == self._menu_font:
            return
        self._menu_font = family
        # Qt adds a wider trailing gap to the check column than to the icon column.
        self.menu.setStyleSheet(popup_menu_style()
                               + "QMenu::item { padding-left: 16px; }"
                               + "QMenu::icon { position: relative; left: 9px; }"
                               + "QMenu::indicator { margin-right: -6px; position: relative; left: 4px; }")

    def retranslate(self):
        self._apply_menu_style()
        self.show_action.setText(tr("ウィンドウを表示"))
        self.mini_action.setText(tr('全体モード' if getattr(self.window, '_mini_mode', False) else 'ミニモード'))
        self.quit_action.setText(tr("完全に終了"))
        if self.restart_action is not None:
            self.restart_action.setText(tr("再起動"))
        self.close_to_tray_action.setText(tr("閉じるときにトレイに最小化"))
        self._sync_controls()

    def _sync_controls(self, *args):
        # Observe the existing controls; opening/updating the menu must not dispatch audio settings.
        can_interact = not self._exiting and self.app.activeModalWidget() is None
        if self.restart_action is not None:
            self.restart_action.setEnabled(can_interact)
        self.mini_action.setEnabled(can_interact and not getattr(self.window, '_file_mode', False))
        self.close_to_tray_action.setChecked(self.window.close_to_tray)
        self.close_to_tray_action.setEnabled(can_interact)
        convert = self.window.footer_action_button
        self.convert_action.setText(tr("変換停止" if convert.isChecked() else "変換開始"))
        self.convert_action.setEnabled(can_interact and convert.isEnabled())
        self.status_action.setText(self.window.footer_status_label.text())
        self.status_action.setToolTip(tr(getattr(self.window, "_processing_reason", "") or ""))
        for action, name, text in ((self.output_action, "output_button", "出力"),
                                   (self.monitor_action, "monitor_button", "モニタ")):
            control = getattr(self.window.footer_mode_switch, name)
            action.setChecked(control.isChecked())
            action.setText(f"{tr(text)}  {'ON' if control.isChecked() else 'OFF'}")
            action.setEnabled(can_interact and control.isEnabled())

    def restart(self):
        if self.restart_action is None or self._exiting or self.app.activeModalWidget() is not None:
            return
        self.restart_requested = True
        self.quit()
        if not self._exiting:
            self.restart_requested = False  # quitting was refused; a later 完全に終了 must not restart

    def restart_application(self):
        """Restart for a setting that only applies at startup (processing device). Release too."""
        if self._exiting or self.app.activeModalWidget() is not None:
            return False
        self.restart_requested = self.compute_restart_requested = True
        self.quit()
        if not self._exiting:
            # Quitting was refused (a conversion is kept). The saved choice applies at the next start.
            self.restart_requested = self.compute_restart_requested = False
            return False
        return True

    def _convert(self):
        self._sync_controls()
        if not self.convert_action.isEnabled():
            return
        if self.window.footer_action_button.isChecked():
            self.window.on_stop_clicked()
        else:
            self.window.on_start_clicked()
        self._sync_controls()

    def _toggle_route(self, name):
        self._sync_controls()
        control = getattr(self.window.footer_mode_switch, name)
        if not self._exiting and self.app.activeModalWidget() is None:
            control.click()
        self._sync_controls()

    def eventFilter(self, watched, event):
        if watched is self.window and event.type() == QEvent.Close:
            can_hide = (self.window.close_to_tray and not self._exiting and not self.app.isSavingSession()
                        and QSystemTrayIcon.isSystemTrayAvailable()
                        and self.tray.isVisible() and not self.tray.icon().isNull())
            if can_hide:
                event.ignore()
                if not getattr(self.window, 'tray_notice_seen', False):
                    from widgets import AppMessageDialog
                    notice = AppMessageDialog('トレイで実行を続けます',
                        'ウィンドウを閉じても、アプリはトレイで動作し続けます。\n完全に終了するには、トレイアイコンを右クリックして「完全に終了」を選んでください。\n閉じるボタンの動作は「プログラム設定」で変更できます。', self.window)
                    notice.setFixedSize(480, 320)
                    notice.exec()
                    notice.deleteLater()
                    self.window.tray_notice_seen = True
                    self.window._save_ui_state()
                self.app.setQuitOnLastWindowClosed(False)
                self.window.hide()
                mini = getattr(self.window, '_mini_window', None)
                if mini is not None:
                    mini.hide()
                return True
            if not self._exiting and not self.app.isSavingSession() and not self._confirm_quit():
                event.ignore()  # keep converting; the window stays open
                return True
            if not self._exiting and not self.app.isSavingSession() and self._defer_measurement_exit():
                event.ignore()
                return True
            self._closed = True
            self.tray.hide()
            self.app.setQuitOnLastWindowClosed(True)
        return super().eventFilter(watched, event)

    def _set_close_to_tray(self, enabled):
        if self._exiting or self.app.activeModalWidget() is not None:
            self._sync_controls()
            return
        self.window.set_close_to_tray(enabled)
        self._sync_controls()

    def _activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.restore()

    def restore(self):
        if self._exiting:
            return
        if getattr(self.window, '_mini_mode', False):
            modal = self.app.activeModalWidget()
            if modal is not None:
                modal.raise_()
                modal.activateWindow()
                return
            self.window.leave_mini_mode()
        self.window.setWindowState(self.window.windowState() & ~Qt.WindowMinimized)
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()
        modal = self.app.activeModalWidget()
        if modal is not None:
            modal.raise_()
            modal.activateWindow()

    def shutdown(self, *args):
        self._exiting = True
        if not self._closed:
            self.window.close()
        self.tray.hide()

    def _confirm_quit(self):
        """False when a file conversion is running and the user chooses to keep it."""
        confirm = getattr(self.window, 'confirm_quit_during_file_conversion', None)
        if confirm is None:
            return True
        conversion = getattr(self.window, 'file_conversion', None)
        if conversion is not None and conversion.is_running and not self.window.isVisible():
            self.restore()  # from the tray: show the window so the question is not hidden behind others
        return confirm()

    def _defer_measurement_exit(self):
        dialog = getattr(self.window, '_recommendation_dialog', None)
        if dialog is None or dialog.worker is None:
            return False
        # Keep the modal loop alive until its worker has actually stopped.
        self._exiting = True
        self.quit_action.setEnabled(False)
        dialog.finished.connect(self._finish_quit)
        dialog.reject()
        return True

    def quit(self):
        if self._exiting or not self._confirm_quit():
            return
        if not self._defer_measurement_exit():
            self._finish_quit()

    def _finish_quit(self):
        self.shutdown()
        self.app.quit()
