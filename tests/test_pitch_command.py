"""Independent WAV pitch tool and its streaming adapter."""
from io import BytesIO
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import wave

import numpy as np
from infer.lib import pitch_track as adapter


def tone():
    return np.sin(2 * np.pi * 220 * np.arange(8000) / 16000) * 0.5


def wav_bytes():
    buffer = BytesIO()
    with wave.open(buffer, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(16000)
        f.writeframes((tone() * 32767).astype("<i2").tobytes())
    return buffer.getvalue()


def measure(x):
    return adapter.pitch_track(x, 16000, 0.01, 50, 1100)


@unittest.skipUnless(importlib.util.find_spec("parselmouth"), "PM extension not installed")
class PitchCommandTests(unittest.TestCase):
    def setUp(self):
        adapter.close()
        self.addCleanup(adapter.close)
        self.tool = adapter._command(0.01, 50, 1100, 0.6)[:4]

    def test_public_file_and_stream_interfaces(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "pitch 220.wav"
            path.write_bytes(wav_bytes())
            standalone = subprocess.check_output([*self.tool, str(path)], timeout=20)
            stream = subprocess.check_output([*self.tool, "--sequence"], input=wav_bytes() * 2, timeout=20)
        self.assertEqual(stream.splitlines(), standalone.splitlines() * 2)
        self.assertAlmostEqual(np.median(json.loads(standalone)["hz"]), 220, delta=1)

    def test_reuse_noncontiguous_and_shutdown(self):
        t1, values = measure(tone())
        proc = adapter._stream.proc
        self.assertIsNone(proc.poll())
        self.assertAlmostEqual(np.median(values), 220, delta=1)
        t2, second = measure(np.repeat(tone(), 2)[::2])
        self.assertEqual(t1, t2)
        np.testing.assert_array_equal(values, second)
        self.assertIs(proc, adapter._stream.proc)
        self.assertTrue(values.flags.writeable)
        adapter.close()
        self.assertEqual(proc.poll(), 0)
        self.assertIsNone(adapter._stream)

    def test_restart_after_failure(self):
        measure(tone())
        old = adapter._stream.proc
        old.kill()
        old.wait(timeout=5)
        _, unvoiced = measure(np.zeros(4096, dtype=np.float32))
        self.assertIsNot(old, adapter._stream.proc)
        self.assertTrue((unvoiced == 0).all())

    def test_reject_truncated_wave(self):
        result = subprocess.run(self.tool, input=wav_bytes()[:-123], capture_output=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"")

    def test_invalid_input_does_not_start_worker(self):
        for item in [np.empty(0), np.zeros((1024, 2))]:
            with self.assertRaises(ValueError):
                measure(item)
        self.assertIsNone(adapter._stream)

    def test_command_exit_does_not_poison_next_call(self):
        with patch("threading.excepthook") as crash:
            with patch.object(adapter, "_command", return_value=[*self.tool, "--help"]):
                with self.assertRaises((ValueError, RuntimeError)):
                    measure(tone())
            crash.assert_not_called()
        self.assertIsNone(adapter._stream)
        self.assertTrue(measure(tone())[1].size)

    def test_switch_options_and_handle_large_stream(self):
        _, first = measure(np.tile(tone(), 40))
        self.assertGreater(len(first), 1980)
        proc = adapter._stream.proc
        t1, current = adapter.pitch_track(tone(), 16000, 0.01, 65, 1100)
        self.assertIsNot(proc, adapter._stream.proc)
        self.assertEqual(proc.poll(), 0)
        self.assertLess(t1, 0.04)
        self.assertAlmostEqual(np.median(current), 220, delta=1)

    def test_file_to_cached_realtime_switch_primes_before_audio_capture(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        import realtime_backend as backend

        # Simulate a cached model after a file used 50 Hz instead of 65 Hz.
        measure(tone())
        file_worker = adapter._stream.proc
        engine = SimpleNamespace(
            settings=SimpleNamespace(dpdfnet_enabled=False, f0method="pm"),
            rvc=SimpleNamespace(if_f0=1),
            input_enhancer=None,
            _is_asio_stream=Mock(return_value=False),
            _validate_stream_settings=Mock(return_value=None),
            _warmup_phase_vocoder=Mock(),
            _cancelled=Mock(return_value=True),  # Stop immediately before opening audio.
        )
        with patch.object(backend, "np", np):
            self.assertFalse(backend.HeadlessRealtimeEngine._start_stream_once(engine))
        self.assertEqual(file_worker.poll(), 0)
        warmed = adapter._stream.proc
        adapter.pitch_track(tone(), 16000, 0.01, 65, 1100)
        self.assertIs(warmed, adapter._stream.proc)
