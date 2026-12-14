"""Bounded, best-effort startup traces. Never called from the audio callback."""
from __future__ import annotations

import atexit
from datetime import datetime, timezone
import itertools
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import queue
import sys
import threading
import time


_context = threading.local()
_recorder = None
_recorder_lock = threading.Lock()


def diagnostic_event(event, **fields):
    context = getattr(_context, "value", None)
    if context is not None:
        recorder, request_id = context
        recorder.event(event, request_id, **fields)


def diagnostic_request_id():
    context = getattr(_context, "value", None)
    return context[1] if context is not None else None


def get_diagnostics(log_directory):
    global _recorder
    with _recorder_lock:
        if _recorder is None or _recorder.closed:
            _recorder = StartupDiagnostics(log_directory)
        return _recorder


class _QuietRotatingHandler(RotatingFileHandler):
    def handleError(self, record):
        # A full/offline disk must never interfere with audio or spam stderr.
        pass


class StartupDiagnostics:
    MAX_BYTES = 2 * 1024 * 1024
    BACKUPS = 2
    QUEUE_SIZE = 256
    HEARTBEAT_TIMEOUT = 30.0
    DUMP_INTERVAL = 60.0
    MAX_DUMPS_PER_HOUR = 6

    def __init__(self, directory, *, start_thread=True):
        self.path = Path(directory) / "startup_diagnostics.log"
        self.session = f"{os.getpid()}-{time.time_ns():x}"
        self._sequence = itertools.count(1)
        self._queue = queue.Queue(maxsize=self.QUEUE_SIZE)
        self._stop = threading.Event()
        self._heartbeat = None
        self._heartbeat_stalled = False
        self._last_dump = float('-inf')
        self._dump_times = []
        self.dropped = 0
        self.closed = False
        self._thread = None
        if start_thread:
            try:
                self._thread = threading.Thread(target=self._run, name="RVC-diagnostics", daemon=True)
                self._thread.start()
            except Exception:
                self.closed = True
        self.event("session_started", pid=os.getpid(), executable=sys.executable)

    def new_request(self, kind, **fields):
        request_id = f"{self.session}-{next(self._sequence)}"
        self.event(kind, request_id, **fields)
        return request_id

    def event(self, event, request_id=None, **fields):
        if self.closed:
            return
        try:
            self._queue.put_nowait((time.time(), time.monotonic(), event, request_id, fields))
        except Exception:
            self.dropped += 1

    def bind(self, function, request_id):
        def run(*args, **kwargs):
            previous = getattr(_context, "value", None)
            _context.value = (self, request_id)
            try:
                return function(*args, **kwargs)
            finally:
                _context.value = previous
        return run

    def heartbeat(self, request_id, snapshot, *, watch):
        # Replace one immutable reference; never query PortAudio or take its locks.
        self._heartbeat = (time.monotonic(), request_id, snapshot, watch)

    def suspend(self):
        self._heartbeat = None

    def incident(self, reason, request_id, snapshot):
        self.event("incident", request_id, reason=reason, snapshot=snapshot, capture_stacks=True)

    @staticmethod
    def _stacks():
        result = []
        names = {thread.ident: thread.name for thread in threading.enumerate()}
        frames = sys._current_frames()
        try:
            for ident, frame in list(frames.items())[:32]:
                stack = []
                while frame is not None and len(stack) < 24:
                    stack.append({"file": frame.f_code.co_filename,
                                  "line": frame.f_lineno, "function": frame.f_code.co_name})
                    frame = frame.f_back
                result.append({"thread": ident, "name": names.get(ident, "unknown"), "stack": stack})
        finally:
            frames.clear()
        return result

    @classmethod
    def _bounded(cls, value, depth=0):
        if depth > 6:
            return "[depth limit]"
        if isinstance(value, str):
            return value[:4096]
        if value is None or isinstance(value, (bool, int, float)):
            return value
        if isinstance(value, dict):
            return {str(key)[:80]: cls._bounded(item, depth + 1)
                    for key, item in list(value.items())[:48]}
        if isinstance(value, (list, tuple)):
            return [cls._bounded(item, depth + 1) for item in value[:32]]
        return "[non-scalar omitted]"

    def _record(self, item):
        wall, monotonic, event, request_id, fields = item
        fields = dict(fields)
        if fields.pop("capture_stacks", False):
            now = time.monotonic()
            self._dump_times = [stamp for stamp in self._dump_times if now - stamp < 3600]
            if now - self._last_dump >= self.DUMP_INTERVAL and len(self._dump_times) < self.MAX_DUMPS_PER_HOUR:
                self._last_dump = now
                self._dump_times.append(now)
                fields["threads"] = self._stacks()
                fields["stack_captured_at"] = datetime.now(timezone.utc).isoformat()
            else:
                fields["stack_capture"] = "rate_limited"
        return {"time": datetime.fromtimestamp(wall, timezone.utc).isoformat(),
                "monotonic": monotonic, "session": self.session,
                "request": request_id, "event": event, "dropped_events": self.dropped,
                **self._bounded(fields)}

    def _watchdog(self, now):
        heartbeat = self._heartbeat
        delayed = bool(heartbeat and heartbeat[3] and now - heartbeat[0] >= self.HEARTBEAT_TIMEOUT)
        if delayed and not self._heartbeat_stalled:
            self.incident("gui_heartbeat_delayed", heartbeat[1], heartbeat[2])
        elif not delayed and self._heartbeat_stalled:
            self.event("gui_heartbeat_resumed", heartbeat[1] if heartbeat else None)
        self._heartbeat_stalled = delayed

    def _run(self):
        handler = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handler = _QuietRotatingHandler(self.path, maxBytes=self.MAX_BYTES,
                                           backupCount=self.BACKUPS, encoding="utf-8", delay=True)
            handler.setFormatter(logging.Formatter("%(message)s"))
            while not self._stop.is_set() or not self._queue.empty():
                self._watchdog(time.monotonic())
                try:
                    item = self._queue.get(timeout=1.0)
                except queue.Empty:
                    continue
                try:
                    payload = json.dumps(self._record(item), ensure_ascii=False, separators=(",", ":"))
                    handler.handle(logging.LogRecord("rvc.diagnostics", logging.INFO, "", 0, payload, (), None))
                except Exception:
                    self.dropped += 1
        except Exception:
            self.closed = True
        finally:
            if handler is not None:
                handler.close()

    def close(self):
        if self.closed:
            return
        self.suspend()
        self.event("session_closed")
        self.closed = True
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.5)


def _close_recorder():
    if _recorder is not None:
        _recorder.close()


atexit.register(_close_recorder)
