"""Exercise Chatterbox model lifecycle with real pipes, no model or device."""
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import tts_bridge as bridge
import tts_runner as runner


def request(**overrides):
    options = dict(engine='chatterbox', model='test', language='ko', text='가',
                   reference='', keep_warm=True, compute={'backend': 'cpu'})
    return {**options, **overrides}


class SessionTests(unittest.TestCase):
    def test_voice_default_reference_switching_and_cfg(self):
        def voice(name):
            return SimpleNamespace(t3=SimpleNamespace(name=name), gen={})
        default = voice('default')
        model = SimpleNamespace(device='cpu', conds=default)
        calls = []

        def generate(text, language_id, exaggeration, cfg_weight):
            calls.append((model.conds.t3.name, exaggeration, cfg_weight))
            model.conds.t3.name = 'mutated'
            model.conds.gen['mutated'] = True
            return Mock()
        model.sr = 24000
        model.generate = generate
        model.prepare_conditionals = lambda name, exaggeration: setattr(model, 'conds', voice(name))
        session = runner._ChatterboxSession()
        with patch.dict(sys.modules, {'torch': Mock()}), \
                patch.object(runner, '_load_chatterbox', return_value=model) as loader:
            for opts in ({}, {'reference': 'a', 'expression': 2., 'cfg': 0.},
                         {'reference': 'b', 'cfg': 1.}, {}):
                runner.load(request(**opts), session)('가', 'ko')
                self.assertTrue(session.reset())
                self.assertIs(model.conds, default)
            loader.assert_called_once_with('test', 'cpu')
            self.assertEqual(calls, [('default', .5, .5), ('a', 2., 0.), ('b', .5, 1.), ('default', .5, .5)])
            self.assertEqual(default.gen, {})
            self.assertEqual(default.t3.name, 'default')
            with self.assertRaises(runner.DeviceSelectionError):
                session.get('other', 'cpu')
            for opt in ({'cfg': -1}, {'cfg': float('nan')}, {'expression': 2.1}):
                with self.assertRaises(ValueError):
                    runner.load(request(**opt), session)

    def test_vram_headroom_or_failed_query(self):
        torch = Mock()
        session = runner._ChatterboxSession()
        session.model = SimpleNamespace(device='cuda:1')
        session.default = None
        with patch.dict(sys.modules, {'torch': torch}):
            torch.cuda.mem_get_info.side_effect = [(5 * 1024**3, 0), (2 * 1024**3, 0), RuntimeError()]
            self.assertTrue(session.reset())
            self.assertFalse(session.reset())
            self.assertFalse(session.reset())


# Keep the actual entry point, parent watcher, error mapping and session loop.
# Replace only model synthesis and memory accounting in a temporary child.
_CHILD = """
import os, runpy, sys, time
from pathlib import Path
runner = runpy.run_path(%r)
def render(request, path, session=None):
    text = request['text']
    if text == 'oom':
        raise RuntimeError('CUDA out of memory')
    if text == 'slow':
        Path(path).with_name('progress').write_bytes(bytes([31]))
        time.sleep(10)
    if session is not None:
        session.reset = lambda: text != 'cold'
    Path(path).write_bytes(b'x' * 64)
runner['run_worker'].__globals__['synthesize'] = render
if sys.argv[1] == '--session':
    runner['threading'].Thread(target=runner['parent_watch'], args=(True,), daemon=True).start()
    sys.exit(runner['_run_session']())
sys.exit(runner['run_worker'](runner['json'].loads(sys.stdin.buffer.readline()), sys.argv[1]))
"""


class WarmWorkerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        entry = self.base / 'tts_runner.py'
        entry.write_text(_CHILD % runner.__file__, encoding='utf-8')
        self.compute = {'backend': 'cpu'}
        for guard in (patch.object(bridge, '__file__', str(self.base / 'tts_bridge.py')),
                      patch.object(bridge, 'synthesis_device', side_effect=lambda: self.compute),
                      patch.object(bridge, 'runtime_paths', return_value=(self.base, Path(sys.executable), self.base))):
            guard.start()
            self.addCleanup(guard.stop)
        self.addCleanup(bridge.release_warm)

    def send(self, text='가', warm=True, abort=None, progress=None):
        with tempfile.TemporaryDirectory(dir=self.base) as job:
            source = bridge.synthesize(request(text=text, keep_warm=warm), Path(job),
                                       abort or threading.Event(), progress)
            self.assertEqual(source.read_bytes(), b'x' * 64)
            return bridge._worker

    def test_reuse_dispose_and_switch(self):
        first = self.send()
        self.assertIsNotNone(first)
        self.assertIs(self.send('나'), first)
        self.compute = {'backend': 'cuda', 'gpu': {'ordinal': 1}}
        other = self.send()
        self.assertIsNot(other, first)
        self.assertFalse(first.folder.exists())
        self.assertIsNone(self.send(warm=False))
        self.assertIsNotNone(other.proc.poll())
        self.assertFalse(other.folder.exists())

    def test_cancel_discard_and_recover(self):
        first = self.send()
        abort = threading.Event()
        with self.assertRaises(bridge.FileConversionAborted):
            self.send('slow', abort=abort, progress=lambda _: abort.set())
        self.assertIsNotNone(first.proc.poll())
        self.assertIsNone(bridge._worker)
        self.assertIsNotNone(self.send())

    def test_busy_release_finishes_job(self):
        original = bridge._render

        def release(*args, **kwargs):
            bridge.release_warm()
            return original(*args, **kwargs)
        with patch.object(bridge, '_render', release):
            self.assertIsNone(self.send())

    def test_dead_worker_oom_and_low_memory(self):
        first = self.send()
        first.proc.kill()
        first.proc.wait(timeout=5)
        self.assertIsNot(self.send(), first)
        with self.assertRaises(bridge.SynthesisError) as raised:
            self.send('oom')
        self.assertEqual(str(raised.exception), bridge.GPU_OUT_OF_MEMORY)
        self.assertIsNone(bridge._worker)
        self.assertIsNone(self.send('cold'))

    def test_parent_pipe_closed_during_synthesis(self):
        child = self.send()
        stop = threading.Event()
        # Closing stdin simulates the app disappearing during a long request.
        def close_parent(_):
            child.proc.stdin.close()
            child.proc.wait(timeout=4)
        with self.assertRaises(bridge.SynthesisError):
            self.send('slow', abort=stop, progress=close_parent)
        self.assertEqual(child.proc.returncode, 2)
        self.assertIsNone(bridge._worker)

    def test_pipe_failure_preserves_status_and_never_resubmits(self):
        for warm in (False, True):
            for method, error, code, message in (
                ('write', BrokenPipeError(), runner.DEVICE_ERROR, bridge.DEVICE_UNAVAILABLE),
                ('flush', OSError(), runner.BUNDLE_ERROR, 'repair'),
                ('flush', BrokenPipeError(), runner.GPU_MEMORY_ERROR, bridge.GPU_OUT_OF_MEMORY),
                ('write', ValueError(), 1, bridge.FAILED),
                ('write', OSError(), 0, bridge.FAILED),
            ):
                with self.subTest(warm=warm, method=method, code=code), \
                        patch.object(bridge, '_launch') as launch, \
                        patch.object(bridge, 'repair_message', return_value='repair'):
                    proc = launch.return_value
                    if not warm:
                        proc = proc.__enter__.return_value
                    getattr(proc.stdin, method).side_effect = error
                    proc.stdin.close.side_effect = OSError()
                    proc.poll.side_effect = [None, code]
                    proc.wait.return_value = proc.returncode = code
                    with self.assertRaises(bridge.SynthesisError) as caught:
                        self.send(warm=warm)
                    self.assertEqual(str(caught.exception), message)
                    self.assertIsNone(bridge._worker)
                    launch.assert_called_once()

    def test_cancellation_during_write_takes_priority(self):
        stop = threading.Event()

        def cancel(_):
            stop.set()
            raise BrokenPipeError()

        with patch.object(bridge, '_launch') as launch:
            proc = launch.return_value
            proc.stdin.write.side_effect = cancel
            proc.poll.return_value = runner.DEVICE_ERROR
            with self.assertRaises(bridge.FileConversionAborted):
                self.send(abort=stop)
            launch.assert_called_once()
            self.assertIsNone(bridge._worker)

    def test_cancel_while_real_worker_pipe_is_full(self):
        # A stalled child never drains stdin. Give it a bounded lifetime so a
        # regression fails the test instead of hanging the whole suite.
        entry = self.base / 'tts_runner.py'
        entry.write_text("import time; time.sleep(8)", encoding="utf-8")
        for warm in (False, True):
            with self.subTest(warm=warm):
                abort = threading.Event()
                sent = threading.Event()
                original = bridge._send_request

                def notify(proc, payload, stop):
                    sent.set()
                    return original(proc, payload, stop)

                def cancel():
                    if sent.wait(3):
                        abort.wait(.25)
                    abort.set()

                stopper = threading.Thread(target=cancel, daemon=True)
                stopper.start()
                import time
                started = time.monotonic()
                with patch.object(bridge, '_send_request', notify), self.assertRaises(bridge.FileConversionAborted):
                    self.send(text='가' * 65536, warm=warm, abort=abort)
                stopper.join(1)
                self.assertTrue(sent.is_set())
                self.assertLess(time.monotonic() - started, 5)
                self.assertIsNone(bridge._worker)

    def test_reference_decode_cancel_is_not_a_bad_recording(self):
        from file_media import check_cancel
        stop = threading.Event()

        def cancelled_read(_path, _rate, cancel):
            cancel.set()
            check_cancel(cancel)

        with patch.object(bridge, 'decode_audio', side_effect=cancelled_read):
            with self.assertRaises(bridge.FileConversionAborted):
                bridge.synthesize(request(reference='temporary.wav'), self.base, stop)
        with patch.object(bridge, 'decode_audio', side_effect=ValueError('unreadable')):
            with self.assertRaises(bridge.SynthesisError) as caught:
                bridge.synthesize(request(reference='broken.wav'), self.base, threading.Event())
            self.assertEqual(str(caught.exception), bridge.BAD_REFERENCE)

    def test_unresponsive_worker_after_failed_delivery_is_reaped(self):
        with patch.object(bridge, '_launch') as launch:
            proc = launch.return_value
            proc.stdin.flush.side_effect = OSError()
            proc.poll.side_effect = [None, 1]
            proc.wait.side_effect = [subprocess.TimeoutExpired('tts', 1), 1, 1]
            with self.assertRaises(bridge.SynthesisError) as caught:
                self.send()
            self.assertEqual(str(caught.exception), bridge.FAILED)
            proc.kill.assert_called_once()
            launch.assert_called_once()
            self.assertIsNone(bridge._worker)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows pipe API')
    def test_redirected_input_file_does_not_trigger_parent_death(self):
        script = "import runpy; runpy.run_path(%r)['parent_watch']()" % runner.__file__
        with tempfile.TemporaryFile(dir=self.base) as source:
            result = subprocess.run([sys.executable, '-I', '-B', '-c', script],
                                    stdin=source, timeout=5,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(result.returncode, 0)

    def test_short_idle_releases_child(self):
        with patch.object(bridge, 'WARM_IDLE_SECONDS', .15):
            child = self.send()
            child.timer.join(timeout=5)
            self.assertIsNone(bridge._worker)
            self.assertIsNotNone(child.proc.poll())
            self.assertFalse(child.folder.exists())
