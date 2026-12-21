"""Run a standalone pitch measurement command with WAV input and JSON Lines output."""
import atexit
from contextlib import suppress
import json
import math
import os
from pathlib import Path
import queue
import struct
import subprocess
import sys
import threading

import numpy as np


def _command(step, floor, ceiling, threshold):
    # The release executable hosts CPython itself. Never launch a second GUI.
    python = Path(sys.prefix) / "python.exe" if os.name == "nt" else Path(sys.executable)
    cli = Path(__file__).resolve().with_name("pitch_cli.py")
    return [str(python), "-I", "-B", str(cli), "--sequence", "--step", str(step),
            "--floor", str(floor), "--ceiling", str(ceiling), "--threshold", str(threshold)]


def _header(rate, count, width):
    """Canonical mono IEEE float WAVE, with sample count in the fact chunk."""
    size = count * width
    if not 0 < size <= 0xffffffff - 50:
        raise ValueError("Pitch input exceeds a single WAVE file or is empty")
    return (struct.pack("<4sI4s", b"RIFF", size + 50, b"WAVE")
            + struct.pack("<4sIHHIIHHH", b"fmt ", 18, 3, 1, rate, rate * width, width, width * 8, 0)
            + struct.pack("<4sII4sI", b"fact", 4, count, b"data", size))


class _Stream:
    """Reuse a child for successive complete files. No network or temporary audio files."""
    def __init__(self, command):
        self.command = command
        self.requests = queue.SimpleQueue()
        self.proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, cwd=Path(command[3]).parent,
                                     close_fds=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        # Both writes and reads can block on pipes. Keep both off the calling thread.
        self.thread = threading.Thread(target=self._run, name="pitch-pipe", daemon=True)
        try:
            self.thread.start()
        except BaseException:
            self.proc.kill()
            self.proc.wait()
            self.proc.stdin.close()
            self.proc.stdout.close()
            raise

    def _run(self):
        try:
            # A child that exits before reading can also make close() flush a broken pipe.
            # The exchange below reports I/O failures through the reply first.
            with suppress(OSError), self.proc.stdin as writer, self.proc.stdout as reader:
                while True:
                    item = self.requests.get()
                    if item is None:
                        return
                    header, data, bound, reply = item
                    try:
                        writer.write(header)
                        writer.write(data)
                        writer.flush()
                        line = reader.readline(bound)
                        if not line.endswith(b"\n"):
                            raise RuntimeError("PM pitch command stopped or returned an invalid track")
                        reply.put(line)
                    except Exception as error:
                        reply.put(error)
                        return
                    finally:
                        del item, header, data, reply
                    del line
        finally:
            if self.proc.poll() is None:
                try:
                    self.proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait()

    def request(self, samples, rate, step):
        n = samples.size
        max_frames = int(n / rate / step) + 2
        reply = queue.SimpleQueue()
        self.requests.put((_header(rate, n, samples.itemsize), memoryview(samples).cast("B"),
                           512 + 32 * max_frames, reply))
        try:
            line = reply.get(timeout=max(5.0, n / rate))
        except queue.Empty as exc:
            raise TimeoutError("PM pitch command timed out") from exc
        if isinstance(line, Exception):
            raise RuntimeError("PM pitch command failed") from line
        track = json.loads(line)
        start = float(track["start_seconds"])
        values = np.asarray(track["hz"], dtype=np.float64)
        if not (math.isfinite(start) and track["step_seconds"] == step and values.ndim == 1
                and 0 < values.size <= max_frames and np.isfinite(values).all() and (values >= 0).all()):
            raise ValueError("Invalid pitch frequency data")
        return start, values

    def close(self):
        self.requests.put(None)
        self.thread.join(timeout=0.5)
        if self.thread.is_alive():
            if self.proc.poll() is None:
                self.proc.kill()
            self.thread.join(timeout=1)


_lock = threading.Lock()
_stream = None


def close():
    global _stream
    with _lock:
        if _stream is not None:
            _stream.close()
            _stream = None


atexit.register(close)


def pitch_track(samples, rate, step, floor, ceiling, threshold=0.6):
    """Return the first sample time and a writable frequency vector."""
    global _stream
    samples = np.asarray(samples)
    if samples.ndim != 1 or not samples.size or rate <= 0 or int(rate) != rate:
        raise ValueError("Expected mono samples and an integer sample rate")
    samples = np.ascontiguousarray(samples, dtype="<f4" if samples.dtype == np.float32 else "<f8")
    if not math.isfinite(step) or step <= 0:
        raise ValueError("Expected a positive pitch time step")
    command = _command(step, floor, ceiling, threshold)
    with _lock:
        if _stream is not None and (_stream.command != command or _stream.proc.poll() is not None):
            _stream.close()
            _stream = None
        if _stream is None:
            _stream = _Stream(command)
        try:
            return _stream.request(samples, int(rate), step)
        except BaseException:
            _stream.close()
            _stream = None
            raise
