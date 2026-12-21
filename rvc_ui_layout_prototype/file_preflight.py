"""Serial, cancellable media checks shared by successive edits to the file list."""
from collections import deque
from dataclasses import dataclass, replace
import logging
import threading

from PySide6.QtCore import QObject, QThread, Signal

from file_media import Inspection, MediaCancelled, fingerprint, media_error_text, preflight


def _file_stamp(path):
    try:
        return fingerprint(path)
    except OSError:
        return None  # Let the inspector report the reason the file cannot be read.


@dataclass(frozen=True)
class InspectionRequest:
    path: str
    track: object
    audio_key: str
    rate: int
    video_format: str

    def for_media(self, info):
        if self.video_format and info is not None and not info.video_codecs:
            return replace(self, video_format='')
        return self


@dataclass(frozen=True)
class CheckedFile:
    request: InspectionRequest
    stamp: object
    result: Inspection

    def matches(self, request):
        return self.request.for_media(self.result.info) == request.for_media(self.result.info)


class InspectionThread(QThread):
    inspected = Signal(str, object)

    def __init__(self, parent):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._wanted = {}
        self._pending = deque()
        self._completed = {}
        self._active = None

    def update_requests(self, requests, *, suspend=False):
        with self._lock:
            self._wanted = {job.path: job for job in requests}
            if not suspend:
                self._completed = {p: entry for p, entry in self._completed.items() if p in self._wanted}
            retained = None
            if self._active is not None:
                current, cancel = self._active
                if self._wanted.get(current.path) == current and not cancel.is_set():
                    retained = current
                else:
                    cancel.set()
            self._pending = deque(job for job in self._wanted.values() if job != retained)
            # Keep previous successful rows visible while the worker checks their stamps.
            return {p: entry.result for p, entry in self._completed.items()
                    if p in self._wanted and not entry.result.error and entry.matches(self._wanted[p])}

    def has_pending(self):
        with self._lock:
            return bool(self._pending)

    def is_current(self, path, entry):
        with self._lock:
            return (self._completed.get(path) is entry and path in self._wanted
                    and entry.matches(self._wanted[path]))

    def _check(self, job, previous, cancel):
        stamp = _file_stamp(job.path)
        if cancel.is_set():
            return None
        if previous and previous.stamp == stamp and previous.matches(job) and not previous.result.error:
            return previous
        try:
            result = self.inspector(job.path, track=job.track, audio_key=job.audio_key,
                                    rate=job.rate, video_format=job.video_format, cancel=cancel)
        except MediaCancelled:
            return None
        except Exception as exc:
            logging.getLogger(__name__).exception('Media inspector failed for %s', job.path)
            result = Inspection(None, job.track or 0, media_error_text(exc))
        if not cancel.is_set() and stamp != _file_stamp(job.path):
            result = Inspection(None, job.track, '検査中に入力ファイルが変更されました。再検査してください。')
        return CheckedFile(job, stamp, result)

    def run(self):
        while True:
            with self._lock:
                if not self._pending:
                    return
                job = self._pending.popleft()
                previous = self._completed.get(job.path)
                cancel = threading.Event()
                self._active = job, cancel
            entry = self._check(job, previous, cancel)
            with self._lock:
                self._active = None
                if cancel.is_set() or entry is None or entry is previous:
                    continue
                self._completed[job.path] = entry
            self.inspected.emit(job.path, entry)


class PreflightController(QObject):
    inspected = Signal(str, object)
    settled = Signal()

    def __init__(self, parent=None, inspector=preflight):
        super().__init__(parent)
        self.inspector = inspector
        self._thread = InspectionThread(self)
        self._thread.inspected.connect(self._accept)
        self._thread.finished.connect(self._finished)
        self._running = False
        self._closed = False

    @property
    def is_running(self):
        return self._running

    def request(self, requests, *, audio_key='wav', rate=0, video_format=''):
        if self._closed:
            return {}
        jobs = [InspectionRequest(path, track, audio_key, rate, video_format) for path, track in requests]
        ready = self._thread.update_requests(jobs)
        self._launch()
        return ready

    def _launch(self):
        if self._closed or self._running:
            return
        if not self._thread.has_pending():
            self.settled.emit()
            return
        self._running = True
        self._thread.inspector = self.inspector
        self._thread.start()

    def _accept(self, path, entry):
        if not self._closed and self._thread.is_current(path, entry):
            self.inspected.emit(path, entry.result)

    def _finished(self):
        self._thread.wait()  # finished is emitted just before the native thread exits.
        self._running = False
        self._launch()  # A list edit may have arrived just as run() returned.

    def suspend(self):
        self._thread.update_requests([], suspend=True)

    def shutdown(self):
        self._closed = True
        self.suspend()
        self._thread.wait()
        self._running = False
