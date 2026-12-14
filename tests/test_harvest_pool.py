"""Harvest worker pool: restart after killing workers, timeout recovery (real child processes)."""
import queue
import threading
import time
import unittest
from unittest.mock import patch

import numpy as np

import realtime_backend as backend

try:
    import pyworld  # noqa: F401
except ImportError:  # pragma: no cover - the app runtime ships pyworld
    pyworld = None


def _wait_for_idle_worker(pool, seconds=20.0):
    """Until a worker sits in inp_q.get() holding the read lock (the risky moment to kill it)."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if pool.inp_q._rlock.acquire(timeout=0.05):
            pool.inp_q._rlock.release()
            time.sleep(0.05)
        else:
            return True
    return False


@unittest.skipIf(pyworld is None, "pyworld is not installed")
class HarvestPoolRestartTests(unittest.TestCase):
    def setUp(self):
        import multiprocessing
        self.manager = multiprocessing.Manager()
        self.addCleanup(self.manager.shutdown)
        self.pool = backend._HarvestPool()
        self.addCleanup(self.pool.shutdown)

    def ask(self, ts=1.0, timeout=20.0):
        values = self.manager.dict()
        self.pool.input.put((0, np.zeros(1600), values, 1, ts))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                if self.pool.output.get(timeout=0.5) == ts:
                    return len(values)
            except queue.Empty:
                pass
        return None

    def test_restart_after_shutdown_still_gets_results(self):
        self.pool.ensure_started(1)
        self.assertTrue(_wait_for_idle_worker(self.pool))
        self.pool.shutdown()
        self.pool.ensure_started(1)
        self.assertEqual(self.ask(), 1)

    def test_shrinking_the_pool_keeps_it_working(self):
        self.pool.ensure_started(2)
        self.assertTrue(_wait_for_idle_worker(self.pool))
        self.pool.ensure_started(1)
        self.assertEqual(self.pool.n_cpu, 1)
        self.assertEqual(self.ask(), 1)

    def test_a_dead_worker_rebuilds_the_pool(self):
        self.pool.ensure_started(1)
        self.assertTrue(_wait_for_idle_worker(self.pool))
        self.pool.processes[0].terminate()
        self.pool.processes[0].join(5)
        self.pool.ensure_started(1)
        self.assertEqual(self.ask(), 1)

    def test_handles_survive_queue_replacement(self):
        self.pool.ensure_started(1)
        before = self.pool.inp_q
        self.pool.shutdown()
        self.assertIsNot(self.pool.inp_q, before)
        self.pool.ensure_started(1)
        self.assertEqual(self.ask(ts=7.0), 1)


class HarvestTimeoutRecoveryTests(unittest.TestCase):
    def test_shutdown_invalidates_recovery_queued_before_it(self):
        pool = backend._HarvestPool()
        self.addCleanup(pool.shutdown)
        pool.n_cpu = 2
        with patch.object(threading, 'Thread') as worker:
            pool.restart_async()
        worker.return_value.start.assert_called_once()
        deferred = worker.call_args.kwargs
        pool.shutdown()
        with patch.object(pool, 'ensure_started') as start:
            deferred['target'](*deferred['args'])
        start.assert_not_called()

    def test_timeout_recovery_does_not_wait_for_pool_lock_on_caller(self):
        pool = backend._HarvestPool()
        self.addCleanup(pool.shutdown)
        pool.n_cpu = 2
        recovered = threading.Event()
        with patch.object(pool, 'ensure_started', side_effect=lambda count: recovered.set()):
            with pool.lock:
                caller = threading.Thread(target=pool.restart_async)
                caller.start()
                caller.join(1)
                returned_before_unlock = not caller.is_alive()
            caller.join(3)
            self.assertTrue(recovered.wait(3))
            self.assertTrue(returned_before_unlock)

    def test_timeout_path_calls_the_hook_before_raising(self):
        from pathlib import Path
        source = (Path(backend.__file__).resolve().parents[1] / "infer" / "lib" / "rtrvc.py").read_text(encoding="utf-8-sig")
        body = source[source.index("if remaining <= 0:"):]
        self.assertLess(body.index("harvest_timeout_hook"), body.index("raise RuntimeError"))
        backend_source = Path(backend.__file__).read_text(encoding="utf-8-sig")
        self.assertIn("new_rvc.harvest_timeout_hook = _harvest_pool.restart_async", backend_source)
        self.assertIn("inp_q = _harvest_pool.input", backend_source)

    def test_restart_async_drops_queued_parts_and_restarts_in_background(self):
        pool = backend._HarvestPool()
        started = []
        pool.n_cpu = 2
        old_queue = pool.inp_q
        old_queue.put("stale part")
        with patch.object(pool, "ensure_started", side_effect=started.append):
            pool.restart_async()
            deadline = time.monotonic() + 5
            while not started and time.monotonic() < deadline:
                time.sleep(0.01)
        self.assertEqual(started, [2])
        self.assertIsNot(pool.inp_q, old_queue)
        with self.assertRaises(queue.Empty):
            pool.inp_q.get(timeout=0.1)

    def test_get_f0_timeout_calls_the_pool_hook(self):
        try:
            import torch
            from infer.lib import rtrvc
        except ImportError as exc:  # needs fairseq/torchaudio (present in the app runtime)
            self.skipTest(str(exc))
        voice = rtrvc.RVC.__new__(rtrvc.RVC)
        calls = []
        voice.harvest_timeout_hook = lambda: calls.append(1)
        voice.inp_q = type("Q", (), {"put": lambda self, item: None})()
        voice.opt_q = type("Q", (), {"get": lambda self, timeout=None: (_ for _ in ()).throw(queue.Empty())})()
        voice.get_f0_post = lambda f0: f0
        with patch.object(rtrvc, "HARVEST_RESULT_TIMEOUT", 0.05), \
                patch.object(rtrvc, "manager_dict", dict, create=True), \
                self.assertRaises(RuntimeError):
            voice.get_f0(torch.zeros(16000), 0, 2, "harvest")
        self.assertEqual(calls, [1])


if __name__ == "__main__":
    unittest.main()
