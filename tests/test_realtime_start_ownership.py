"""The native stream belongs to the starter while PortAudio is starting."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch
import realtime_backend as rb


class StreamOwnershipTests(TestCase):
    def test_stop_during_start(self):
        for fail, stop in ((False, "stop"), (True, "stop"), (False, "event"), (True, None), (False, None)):
            with self.subTest(fail=fail, stop=stop):
                engine = rb.HeadlessRealtimeEngine()
                engine.settings = SimpleNamespace(dpdfnet_enabled=False, audio_host="MME")
                engine.block_frame, engine.samplerate, engine.channels = 480, 48000, 1
                engine.input_device_index = engine.output_device_index = None
                engine._is_asio_stream = MagicMock(return_value=False)
                engine._validate_stream_settings = MagicMock()
                engine._reset_audio_history = MagicMock()
                engine._warmup_phase_vocoder = MagicMock()
                stream = MagicMock()

                engine.sync_monitor = MagicMock()
                engine._emit_metrics = MagicMock()

                def start():
                    if stop == "stop":
                        engine.stop()
                    elif stop == "event":
                        engine._cancel_event.set()
                    stream.abort.assert_not_called()
                    stream.close.assert_not_called()
                    if fail:
                        raise RuntimeError("native start failed")

                stream.start.side_effect = start
                with patch.object(rb, "sd") as sd:
                    sd.Stream.return_value = stream
                    if fail:
                        with self.assertRaisesRegex(RuntimeError, "native start failed"):
                            engine._start_stream_once()
                    elif stop:
                        self.assertFalse(engine._start_stream_once())
                    else:
                        self.assertTrue(engine._start_stream_once())
                        stream.close.assert_not_called()
                        engine.stop()
                stream.start.assert_called_once()
                stream.abort.assert_called_once()
                stream.close.assert_called_once()
                self.assertIsNone(engine.stream)
                self.assertFalse(engine._stream_started)
                self.assertFalse(engine._running)
