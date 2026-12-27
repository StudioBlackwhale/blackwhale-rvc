"""Development Text to RVC controls for captured/imported voices and local preview."""
from concurrent.futures import Future
from pathlib import Path
from threading import Event, Thread

import numpy as np
from PySide6.QtCore import QObject, Qt, QTimer, QSize, QRectF, QPointF
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
                               QSizePolicy, QVBoxLayout, QWidget)

import reference_audio as audio
from rvc_ui_layout_prototype.monitor_output import monitor_db_to_volume
from theme_manager import current
from ui_i18n import tr, retranslate_tree
from widgets import AppMessageDialog, button, checkbox, combo_box, label
from window_presentation import PreparedDialog, dialog_height_limit, keep_dialog_visible


def _icon(name):
    colors = current()
    col = QColor(colors['TEXT_SECONDARY'])
    pix = QPixmap(40, 40)
    pix.fill(Qt.transparent)
    a = QPainter(pix)
    a.scale(2, 2)
    a.setRenderHint(QPainter.Antialiasing)
    a.setPen(QPen(col, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    if name == 'play':
        a.setBrush(col)
        a.setPen(Qt.NoPen)
        a.drawPolygon(QPolygonF([QPointF(5, 3), QPointF(17, 10), QPointF(5, 17)]))
    elif name == 'stop':
        a.setBrush(col)
        a.drawRoundedRect(QRectF(5, 5, 10, 10), 1, 1)
    elif name == 'mic':
        a.drawRoundedRect(QRectF(7.4, 1.4, 5.2, 10), 2.6, 2.6)
        a.drawArc(QRectF(4, 3, 12, 12), 180 * 16, 180 * 16)
        a.drawLine(10, 15, 10, 18)
        a.drawLine(7, 18, 13, 18)
    elif name == 'folder':
        a.drawPolyline(QPolygonF([QPointF(2, 16), QPointF(2, 4), QPointF(8, 4),
                                  QPointF(10, 6), QPointF(16, 6), QPointF(16, 9)]))
        a.drawPolygon(QPolygonF([QPointF(2, 16), QPointF(5, 9), QPointF(18, 9), QPointF(15, 16)]))
    elif name == 'settings':
        for y, x in [(5, 7), (10, 14), (15, 9)]:
            a.drawLine(2, y, 18, y)
            a.setBrush(QColor(colors['CARD']))
            a.drawEllipse(QPointF(x, y), 1.65, 1.65)
    a.end()
    return QIcon(pix)


def set_symbol(control, symbol):
    control.setProperty('symbol', symbol)
    control.setIcon(_icon(symbol))


def action(text, symbol='', width=None, height=32, kind='Outlined'):
    control = button(text, kind, fixed_width=width, fixed_height=height)
    control.setAutoDefault(False)
    control.setProperty('menuAction', True)
    if symbol:
        control.setIconSize(QSize(16, 16))
        set_symbol(control, symbol)
        control.refresh_theme = lambda: set_symbol(control, control.property('symbol'))
    return control


def notice(parent, message):
    AppMessageDialog('Text to RVC', message, parent).exec()


def _execute(result, function, args, stop):
    # Never access Qt widgets from the I/O thread, even during shutdown.
    try:
        result.set_result(function(*args, stop))
    except Exception as error:
        result.set_exception(error)


class AudioJob(QObject):
    """Poll from the owner thread. Cancelled dialogs receive no late callbacks."""

    # Audition and recording have different owners, and a replacement dialog
    # may open before a cancelled stream has released PortAudio. Keep its
    # Python thread independent of the lifetime of the old Qt widgets.
    _active_thread = None

    def __init__(self, parent):
        super().__init__(parent)
        self.timer = QTimer(self, interval=40)
        self.timer.timeout.connect(self._tick)
        self.result = None

    def start(self, work, done, *args):
        self.cancel()
        self.stop = Event()
        self.result = Future()
        self.done = done
        self.thread = Thread(target=_execute, args=(self.result, work, args, self.stop), daemon=True)
        self._pending = True
        self._start_when_idle()
        self.timer.start()

    def _start_when_idle(self):
        if self.stop.is_set():
            self._pending = False
            self.result.set_result(None)
            return
        previous = AudioJob._active_thread
        if previous is not None and previous.is_alive():
            return
        self._pending = False
        AudioJob._active_thread = self.thread
        try:
            self.thread.start()
        except RuntimeError as error:
            self.result.set_exception(error)

    def _tick(self):
        if self.result is None:
            return
        if self._pending:
            self._start_when_idle()
        if self.result.done() and not self.thread.is_alive():
            self.timer.stop()
            result, self.result = self.result, None
            done, self.done = self.done, None
            try:
                value = result.result()
            except audio.VoiceError as exc:
                done(None, str(exc))
            except Exception:
                done(None, audio.DEVICE_ERROR)
            else:
                done(value, '')

    def cancel(self):
        self.timer.stop()
        if self.result is not None:
            self.stop.set()
            # Give cooperative 20 ms I/O one cycle to close. If blocked,
            # new work stays pending on its owner's timer, never in the UI.
            if self._pending:
                self.thread = None  # Discard unstarted work and captured samples.
            elif self.thread.is_alive():
                self.thread.join(timeout=.04)
            self._pending = False
            self.result = self.done = None


class Audition(AudioJob):
    def __init__(self, parent, window):
        super().__init__(parent)
        self.window = window
        self.control = None

    def toggle(self, control, source):
        same = control is self.control
        self.cancel()
        if same or source is None:
            return
        w = self.window
        monitor = w._combo_device_data(w.audio_monitor_combo)
        output = w._combo_device_data(w.audio_output_combo)
        gain = 0. if w._muted('monitor') else monitor_db_to_volume(w.monitor_volume_spin.value())
        self.start(audio.play, self._finished, source, monitor, output, gain)
        self.control = control
        self.caption = control._source_text
        self.hint = control.property('i18n_toolTip')
        self._update('stop', '再生停止', '再生停止')

    def _update(self, symbol, text, tip):
        set_symbol(self.control, symbol)
        if self.caption:
            self.control.setText(text)
        self.control.setAccessibleName(tr(text))
        self.control.setToolTip(tip)

    def _finished(self, _, error):
        self.cancel()
        if error:
            notice(self.parent(), error)

    def cancel(self):
        super().cancel()
        if self.control is not None:
            self._update('play', self.caption or self.hint, self.hint)
            self.control = None


class Waveform(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(72)
        self.levels = []

    def display(self, samples, total):
        step = max(1, (total + 111) // 112)
        self.levels = np.maximum.reduceat(np.abs(samples), np.arange(0, len(samples), step)) if len(samples) else []
        self.update()

    def paintEvent(self, event):
        colors = current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(colors['FIELD']))
        painter.setPen(QColor(colors['BORDER']))
        painter.drawRoundedRect(QRectF(.5, .5, self.width()-1, self.height()-1), 11, 11)
        for i in range(112):
            x = 14 + i * (self.width()-28) / 111
            peak = self.levels[i] if i < len(self.levels) else 0
            color = 'DANGER' if peak >= .999 else ('PRIMARY' if i < len(self.levels) else 'BORDER_2')
            half = 1 + 30 * min(1., float(peak)) ** .5
            painter.setPen(QPen(QColor(colors[color]), 2.4, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(x, 36-half), QPointF(x, 36+half))
        painter.end()


class VoiceDialog(PreparedDialog):
    def __init__(self, panel, title, *, status_below=False):
        super().__init__(panel)
        self.panel = panel
        self.library = panel.library
        self.player = Audition(self, panel.window())
        self.setWindowTitle(title)
        self.setObjectName('VoiceDialog')
        self._full_height = min(414 if status_below else 398, dialog_height_limit(self))
        self.setFixedSize(482, self._full_height)
        colors = current()
        self.setStyleSheet(f"""
            QDialog#VoiceDialog {{ background:{colors['CARD']}; border:1px solid {colors['BORDER']}; border-radius:16px; }}
            QLineEdit, QListWidget {{ border:1px solid {colors['BORDER']}; background:{colors['FIELD']}; color:{colors['TEXT']};
                                      font-size:13px; border-radius:9px; padding:0 12px; }}
            QLineEdit:focus {{ border-color:{colors['PRIMARY']}; }}
            QLineEdit:disabled {{ background:{colors['CARD']}; color:{colors['TEXT_SECONDARY']}; }}
            QListWidget {{ padding:5px; outline:0; }}
            QListWidget::item {{ padding:6px 9px; border-radius:6px; }}
            QListWidget::item:selected {{ background:{colors['PRIMARY']}; color:{colors['CARD']}; }}
            QCheckBox {{ font-size:13px; font-weight:600; color:{colors['TEXT']}; spacing:7px; }}
        """)
        self.col = QVBoxLayout(self)
        inset = 16 if self._full_height < (414 if status_below else 398) else 24
        self.col.setContentsMargins(26, inset, 26, inset)
        self.col.setSpacing(0)
        heading = label(title, 'SectionTitle')
        self.status = label('', 'SuccessText')
        if status_below:
            # Keep long device prompts and errors on a stable line of their own.
            self.col.addWidget(heading)
            self.col.addSpacing(4)
            self.col.addWidget(self.status)
            self.col.addSpacing(14)
        else:
            head = self.row()
            head.addWidget(heading)
            head.addStretch()
            head.addWidget(self.status)
            self.col.addSpacing(20)
        self.name = QLineEdit()
        self.name.setFixedHeight(36)
        self.name.setMaxLength(48)
        self.name.setPlaceholderText('プリセット名')
        self.name.setToolTip('プリセット名は48文字以内で入力してください。')
        self.name.setAccessibleName(tr('プリセット名'))

    def row(self):
        row = QHBoxLayout()
        row.setSpacing(10)
        self.col.addLayout(row)
        return row

    def footer(self, extra_action=None, *, close='キャンセル', submit='保存して使用'):
        self.col.addStretch()
        row = self.row()
        if extra_action is not None:
            row.addWidget(extra_action)
        row.addStretch()
        self.cancel_button = action(close, height=36)
        self.cancel_button.setMinimumWidth(84)
        self.cancel_button.clicked.connect(self.reject)
        self.apply_button = action(submit, height=36, kind='Primary')
        self.apply_button.setMinimumWidth(108)
        self.apply_button.clicked.connect(self.apply)
        row.addWidget(self.cancel_button)
        row.addWidget(self.apply_button)
        retranslate_tree(self)
        if extra_action is not None:
            # Allow for the recovery action and the longer save caption up front.
            self.ensurePolished()
            margins = self.col.contentsMargins()
            needed = row.sizeHint().width() + margins.left() + margins.right()
            self.setFixedWidth(max(self.width(), needed))

    def done(self, result):
        self.player.cancel()
        super().done(result)

    def storage_error(self, exc):
        notice(self, str(exc) if isinstance(exc, audio.VoiceError) else audio.STORAGE_ERROR)


class ReferenceDialog(VoiceDialog):
    def __init__(self, panel, file_path=''):
        super().__init__(panel, '音声ファイルを読み込む' if file_path else '参照音声の録音',
                         status_below=not file_path)
        self.samples = None
        self.previous_take = None
        self.restore_take = None
        self.source = file_path
        self.job = AudioJob(self)
        self.capture = None
        self.meter = QTimer(self, interval=65)
        self.meter.timeout.connect(self._meter)
        if not file_path:
            self._inputs(panel.window())
        else:
            self.name.setText(Path(file_path).stem)
            filename = label('', 'Text')
            filename.setTextFormat(Qt.PlainText)
            filename.setProperty('literalText', True)
            filename.setText(filename.fontMetrics().elidedText(Path(file_path).name, Qt.ElideMiddle, 394))
            filename.setToolTip(file_path)
            filename.setFixedHeight(34)
            self.col.addWidget(filename)
        self.col.addSpacing(20)
        self.wave = Waveform()
        self.col.addWidget(self.wave)
        self.col.addSpacing(10)
        row = self.row()
        self.preview = action('試聴' if file_path else '録音を聴く', 'play')
        self.preview.setMinimumWidth(108)
        self.preview.clicked.connect(lambda: self.player.toggle(self.preview, self.samples))
        row.addWidget(self.preview)
        if not file_path:
            self.record = action('録音開始', 'mic')
            self.record.setMinimumWidth(120)
            row.addWidget(self.record)
            self.record.clicked.connect(self._record)
            self.restore_take = action('前の録音を復元', height=36)
            self.restore_take.setMinimumWidth(158)
            self.restore_take.clicked.connect(self._restore_take)
        row.addStretch()
        self.elapsed = label('', 'SubText')
        row.addWidget(self.elapsed)
        self.col.addSpacing(21)
        self.save_preset = checkbox('プリセットとして保存')
        self.save_preset.setToolTip('オフの場合、この参照音声は一時的に使用されます。')
        self.col.addWidget(self.save_preset)
        self.col.addSpacing(9)
        self.col.addWidget(self.name)
        self.footer(self.restore_take)
        self._expanded_height = self.height()
        self._set_save_mode(self.save_preset.isChecked())
        self.save_preset.toggled.connect(self._set_save_mode)
        self.save_preset.toggled.connect(self._focus_name)
        self.name.textChanged.connect(self._update)
        if file_path:
            self.status.setText('読み込み中…')
            self.job.start(audio.load_reference, self._completed, file_path)
            self._update()
        else:
            self._time(0)
            self._input_changed()

    def _set_save_mode(self, saving):
        # Keep the draft name when toggling between temporary and saved use.
        self.name.setVisible(saving)
        self.setFixedHeight(self._expanded_height if saving else self._expanded_height - self.name.height() - 9)
        keep_dialog_visible(self)
        caption = '保存して使用' if saving else '一時使用'
        self.apply_button.setText(caption)
        self.apply_button.setToolTip(caption)
        self._update()

    def _focus_name(self, enabled):
        if enabled:
            self.name.setFocus()
            self.name.selectAll()

    def _inputs(self, window):
        row = self.row()
        row.addWidget(label('入力デバイス', 'SubText'))
        row.addSpacing(16)
        self.device = combo_box(expand=True)
        self.device.setFixedHeight(34)
        self.device.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.device.setProperty('matchPopupWidth', True)
        self.device.setAccessibleName(tr('入力デバイス'))
        row.addWidget(self.device, 1)
        selected = window._combo_device_data(window.audio_input_combo)
        hosts = {item['index']: item['name'] for item in window.audio_host_apis}
        index = -1
        for d in window.audio_devices:
            host = hosts.get(d.get('hostapi'))
            if not host or d.get('max_input_channels', 0) <= 0 or d.get('index') is None:
                continue
            data = dict(name=d['name'], index=d['index'], hostapi_name=host)
            if d['index'] == selected.get('index') and not selected.get('missing'):
                index = self.device.count()
            title = f"{d['name']}  [{host.removeprefix('Windows ')}]"
            self.device.addItem(title, data)
            self.device.setItemData(self.device.count()-1, title, Qt.ToolTipRole)
        if index < 0:
            self.device.insertItem(0, tr('未選択'), None)
        self.device.setCurrentIndex(max(0, index))
        self.device.currentIndexChanged.connect(self._input_changed)

    def _input_changed(self):
        if self.samples is None:
            if self.device.currentData():
                self.status.setText('待機中')
            elif self.device.count() > 1:  # The first row is the unselected placeholder.
                self.status.setText('入力デバイスを選択してください。')
            else:
                self.status.setText('入力デバイスが見つかりません')
        self._update()

    def _update(self):
        busy = self.job.result is not None
        ready = not busy and self.samples is not None
        self.preview.setEnabled(ready)
        self.apply_button.setEnabled(ready and (not self.save_preset.isChecked() or bool(self.name.text().strip())))
        if not self.source:
            self.restore_take.setVisible(not busy and self.previous_take is not None)
            self.device.setEnabled(not busy)
            self.record.setEnabled(bool(self.device.currentData()) and not (busy and self.job.stop.is_set()))
            self.record.setText('録音停止' if busy else '再録音' if ready else '録音開始')
            self.record.setToolTip(self.record._source_text)
            set_symbol(self.record, 'stop' if busy else 'mic')

    def _time(self, duration):
        template = '{time}秒' if self.source else '{time}秒 / 10秒'
        self.elapsed.set_formatted_text(template, time=f'{duration:.1f}')

    def _record(self):
        if self.job.result is not None:
            self.job.stop.set()
        else:
            self.player.cancel()
            # Retaining the last take is useful, but never select it silently
            # after a failed retake, an overrun or a stop before the first frame.
            if self.samples is not None:
                self.previous_take, self.samples = self.samples, None
            self.capture = audio.Recording(self.device.currentData())
            self.status.setText('録音中…')
            self._time(0)
            self.wave.display([], 1)
            self.job.start(self.capture.run, self._completed)
            self.meter.start()
        self._update()

    def _restore_take(self):
        if self.job.result is None and self.previous_take is not None:
            self._completed(self.previous_take, '')

    def _meter(self):
        data = self.capture
        if data and data.frames:
            frames = data.frames
            self.wave.display(data.samples[:frames], len(data.samples))
            self._time(frames / data.rate)
            if data.peak >= .999:
                self.status.setText('入力ピークに到達')

    def _completed(self, samples, error):
        self.meter.stop()
        clipped = self.capture is not None and self.capture.peak >= .999
        self.capture = None
        self.samples = None if error else samples
        if self.samples is not None:
            self.previous_take = None
            self.wave.display(self.samples, len(self.samples))
            self._time(len(self.samples) / audio.RATE)
            self.status.setText('入力ピークに到達' if clipped else
                                '読み込み完了' if self.source else '録音完了')
        else:
            self.wave.display([], 1)
            self._time(0)
            self.status.setText('読み込み失敗' if self.source else '録音に失敗しました')
        self._update()
        if error:
            notice(self, error)
            if self.source:
                self.reject()

    def apply(self):
        if self.samples is None or self.job.result is not None:
            return
        self.player.cancel()
        name = self.name.text() if self.save_preset.isChecked() else None
        try:
            path = self.library.save(self.samples, name)
        except (OSError, RuntimeError, audio.VoiceError) as exc:
            self.storage_error(exc)
            return
        self.panel._set_reference(path)
        self.accept()

    def done(self, result):
        self.meter.stop()
        self.job.cancel()
        self.capture = self.samples = self.previous_take = None
        super().done(result)


class PresetsDialog(VoiceDialog):
    def __init__(self, panel):
        super().__init__(panel, 'プリセット管理')
        self.items = QListWidget()
        self.items.setFixedHeight(124)
        self.items.setAccessibleName(tr('参照音声'))
        self.col.addWidget(self.items)
        self.empty_hint = label('録音またはファイルの読み込み時に「プリセットとして保存」を選んでください。',
                                'SubText', Qt.AlignCenter)
        self.empty_hint.setWordWrap(True)
        self.empty_hint.setFixedHeight(64)
        self.col.addWidget(self.empty_hint)
        self.col.addSpacing(12)
        self.col.addWidget(self.name)
        self.col.addSpacing(10)
        row = self.row()
        self.preview = action('試聴', 'play')
        self.rename_button = action('名前を変更')
        self.delete_button = action('削除')
        for b in (self.preview, self.rename_button, self.delete_button):
            row.addWidget(b, 1)
        self.preview.clicked.connect(lambda: self.player.toggle(self.preview, self._selected()))
        self.rename_button.clicked.connect(self._rename)
        self.delete_button.clicked.connect(self._delete)
        self.col.addSpacing(8)
        self.change_hint = label('', 'SubText')
        self.change_hint.setWordWrap(True)
        self.col.addWidget(self.change_hint)
        self.footer(close='閉じる', submit='選択した音声を使用')
        self.items.currentRowChanged.connect(self._changed)
        self.items.itemDoubleClicked.connect(lambda _: self.apply())
        self.name.textChanged.connect(self._update_buttons)
        self._populate(panel.reference_path)

    def _populate(self, selected):
        self.items.clear()
        row = 0
        for name, path in self.library.presets().items():
            if path == selected:
                row = self.items.count()
            item = QListWidgetItem(name, self.items)
            item.setData(Qt.UserRole, path)
            item.setToolTip(name)
        populated = bool(self.items.count())
        self.status.setText('' if populated else '保存済みの音声はありません')
        self.empty_hint.setVisible(not populated)
        for widget in (self.items, self.name, self.preview, self.rename_button, self.delete_button,
                       self.change_hint, self.apply_button):
            widget.setVisible(populated)
        self.setFixedHeight(self._full_height if populated else 222)
        keep_dialog_visible(self)
        self.items.setCurrentRow(row)
        self._changed()

    def _selected(self):
        item = self.items.currentItem()
        return item.data(Qt.UserRole) if item else ''

    def _changed(self):
        self.player.cancel()
        item = self.items.currentItem()
        self.name.setText(item.text() if item else '')
        for control in (self.preview, self.name, self.delete_button, self.apply_button):
            control.setEnabled(bool(item))
        self._update_buttons()

    def _update_buttons(self):
        item = self.items.currentItem()
        name = self.name.text().strip()
        changed = bool(item and name != item.text())
        self.rename_button.setEnabled(bool(changed and name))
        self.change_hint.setText('新しい名前を保存するには「名前を変更」を押してください。' if changed
                                 else '名前の変更と削除はすぐに反映されます。')

    def _change(self, delete):
        old = self._selected()
        if not old:
            return
        self.player.cancel()
        try:
            if delete:
                self.library.delete(old)
                new = ''
            else:
                new = self.library.rename(old, self.name.text())
        except (OSError, audio.VoiceError) as exc:
            self.storage_error(exc)
            return
        current = self.panel.reference_path
        self.panel._set_reference(new if current == old else current)
        self._populate(new)

    def _rename(self):
        self._change(False)

    def _delete(self):
        self.player.cancel()
        item = self.items.currentItem()
        if item is None:
            return
        message = tr('音声プリセット「{name}」を削除しますか？\nアプリに保存した音声だけを削除します。読み込み元のファイルは残ります。').format(
            name=item.text())
        if AppMessageDialog('プリセット管理', message, self, confirm=True, confirm_text='削除').exec():
            self._change(True)

    def apply(self):
        if self._selected():
            self.panel._set_reference(self._selected())
            self.accept()
