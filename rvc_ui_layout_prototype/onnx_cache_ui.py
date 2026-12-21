"""Manage the derived AMD/Intel graphs without doing file I/O on the GUI thread."""
from concurrent.futures import CancelledError, ThreadPoolExecutor
from threading import Event
import logging

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QVBoxLayout, QWidget

from infer.modules.onnx.graph_cache_policy import DEFAULT_LIMIT
from ui_i18n import LocalLabel, tr
from widgets import AppMessageDialog, button

TITLE = 'AMD・Intel ONNXキャッシュ'
LIMIT_HINT = 'キャッシュが{limit}を超えると古い順に自動で整理します。最近使った共有HuBERTキャッシュを1つ残します。'
READING = '容量を確認中…'
CLEAR = 'キャッシュを整理'
CONFIRM = 'ONNXキャッシュを整理しますか？'
DETAIL = '現在の使用量は{size}です。音声モデル、設定、共有HuBERTキャッシュ1つは残ります。整理したキャッシュは次回の変換時に再作成します。'
CLEARING = '整理中…'
CLEARED = '{size}を解放しました。'
NOTHING = '解放できる容量はありませんでした。'
BUSY = 'キャッシュを使用中です。変換やモデルの準備が終わってから、もう一度お試しください。'
READ_ERROR = 'キャッシュの使用量を確認できませんでした。'
CLEAR_ERROR = 'キャッシュを整理できませんでした。フォルダーの権限を確認してください。'
RETRY = '再確認'

# A scan may outlive a closed dialog. Neither the job nor its result owns any Qt object.
_jobs = None


class _CacheJobs:
    def __init__(self):
        self.stop = Event()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='onnx-cache')


def shutdown_cache_jobs():
    """Called on the GUI thread. Old panels cannot submit to a new application."""
    global _jobs
    jobs, _jobs = _jobs, None
    if jobs is not None:
        jobs.stop.set()
        jobs.pool.shutdown(wait=False, cancel_futures=True)



def _size(value):
    for unit in ('B', 'KiB', 'MiB', 'GiB', 'TiB'):
        if value < 1024 or unit == 'TiB':
            return f'{value:.2f}'.rstrip('0').rstrip('.') + ' ' + unit
        value /= 1024


def _inspect(clear, cancel):
    from rvc_ui_layout_prototype import onnx_cache_control as cache
    freed = None
    try:
        if clear:
            freed = cache.clear_cache(cancel=cancel)
        return cache.cache_size(cancel=cancel), freed, ''
    except cache.CacheBusy:
        return None, freed, BUSY
    except (OSError, RuntimeError):
        logging.getLogger(__name__).exception('ONNX cache operation failed')
        return None, freed, CLEAR_ERROR if clear and freed is None else READ_ERROR


def _in_use(owner):
    controller = getattr(owner, 'backend_controller', None)
    files = getattr(owner, 'file_conversion', None)
    return (getattr(owner, 'is_converting', False) or getattr(files, 'is_running', False)
            or any(getattr(controller, flag, False)
                   for flag in ('is_running', 'is_starting', 'is_preloading')))


class OnnxCachePanel(QWidget):
    clearing_changed = Signal(bool)
    layout_changed = Signal()

    def __init__(self, owner, parent=None):
        super().__init__(parent)
        global _jobs
        if _jobs is None:
            _jobs = _CacheJobs()
        self._jobs = _jobs
        self._owner = owner
        self._job = None
        self.clearing = False
        self._used = None
        self._device_active = False
        self._timer = QTimer(self, interval=50)
        self._timer.timeout.connect(self._poll)

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        row = QHBoxLayout()
        row.setSpacing(12)
        column.addLayout(row)
        self.title = LocalLabel(TITLE)
        self.size_label = LocalLabel(READING)
        self.size_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.action = button(CLEAR, 'DialogOutlined', fixed_height=40)
        self.action.setEnabled(False)
        self.action.setAutoDefault(False)
        self.action.clicked.connect(self._clicked)
        self.title.setBuddy(self.action)
        row.addWidget(self.title)
        row.addWidget(self.size_label, 1)
        row.addWidget(self.action)
        # Keep the retention policy available without taking up a full row.
        policy = LIMIT_HINT.format(limit=_size(DEFAULT_LIMIT))
        self.title.setToolTip(policy)
        self.size_label.setToolTip(policy)
        self.notice = LocalLabel()
        self.notice.setWordWrap(True)
        self.notice.setTextFormat(Qt.PlainText)
        self.notice.hide()
        column.addWidget(self.notice)

    def set_device_active(self, active):
        self._device_active = active
        self._update_visibility()

    def _update_visibility(self):
        # A user who switched to CPU/CUDA still needs access to existing graphs,
        # scan errors, and any result of a cleanup they have just requested.
        visible = self._device_active or self._used != 0 or bool(self.notice.text())
        if visible == self.isHidden():
            self.setVisible(visible)
            self.layout_changed.emit()

    def showEvent(self, event):
        super().showEvent(event)
        if self._job is None:
            self._start(False)

    def _message(self, text):
        self.notice.setText(text)
        self.notice.setVisible(bool(text))
        self._fit_rows()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_rows()

    def _fit_rows(self):
        # The wrapping status needs its full height even when the
        # parent dialog hides its CUDA rows and shrinks to its minimum size.
        layout = self.layout()
        layout.invalidate()
        height = max(layout.minimumSize().height(), layout.totalHeightForWidth(self.width()))
        if height > 0 and height != self.minimumHeight():
            self.setMinimumHeight(height)
            self.layout_changed.emit()

    def _clicked(self):
        if self._job is not None:
            return
        if self._used is None:
            self._start(False)
            return
        if not self._used:
            return
        if _in_use(self._owner):
            self._message(BUSY)
            return
        confirm = AppMessageDialog(tr(CONFIRM), tr(DETAIL).format(size=_size(self._used)),
                                   self, confirm=True)
        accepted = confirm.exec() == QDialog.Accepted
        confirm.deleteLater()
        if accepted:
            # A conversion can start in the nested event loop. The cache API
            # additionally holds its own lock to cover other processes.
            if _in_use(self._owner):
                self._message(BUSY)
            else:
                self._start(True)

    def _start(self, clear):
        if self._jobs.stop.is_set():
            return
        self._message('')
        self.action.setEnabled(False)
        self.size_label.setText(CLEARING if clear else READING)
        self.clearing = clear
        if clear:
            self.clearing_changed.emit(True)
        self._job = self._jobs.pool.submit(_inspect, clear, self._jobs.stop.is_set)
        self._timer.start()

    def _poll(self):
        if self._job is None or not self._job.done():
            return
        self._timer.stop()
        job, self._job = self._job, None
        try:
            self._used, freed, error = job.result()
        except CancelledError:
            if self.clearing:
                self.clearing = False
                self.clearing_changed.emit(False)
            return
        except Exception:
            logging.getLogger(__name__).exception('Cannot access ONNX cache')
            self._used, freed, error = None, None, CLEAR_ERROR if self.clearing else READ_ERROR
        if self.clearing:
            self.clearing = False
            self.clearing_changed.emit(False)
        self.size_label.setText(_size(self._used) if self._used is not None else '—')
        action = RETRY if self._used is None else CLEAR
        self.action.setText(action)
        self.action.setToolTip(action)
        self.action.setEnabled(self._used != 0)
        # Keep source keys for live language changes. A failed rescan takes
        # precedence over the success message for the preceding cleanup.
        if error or freed is None:
            self._message(error)
        elif not freed:
            self._message(NOTHING)
        else:
            self.notice.set_formatted_text(CLEARED, size=_size(freed))
            self.notice.show()
            self._fit_rows()
        self._update_visibility()
