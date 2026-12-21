"""Device isolation, non-blocking graph retirement and replay/clear ordering."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import torch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import cuda_graph as cg


class GraphDeviceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        os.environ.pop(cg.ENV_NAME, None)
        os.environ.pop(cg.AUTO_ENV_NAME, None)
        self.enterContext(patch.object(cg, "_probe_result", None))

    def test_automatic_result_is_local_to_each_ordinal(self):
        with patch.object(cg, "detect_cuda_graph_support", side_effect=[True, False]) as probe:
            self.assertFalse(cg.configure_cuda_graph("cpu"))
            self.assertTrue(cg.configure_cuda_graph("cuda:1"))
            self.assertFalse(cg.configure_cuda_graph("cuda:0"))
            with patch.object(torch.cuda, "current_device", return_value=1):
                self.assertTrue(cg.configure_cuda_graph("cuda"))
                self.assertTrue(cg.cuda_graph_enabled("cuda"))
            self.assertFalse(cg.cuda_graph_enabled(torch.device("cuda:0")))
            self.assertEqual(probe.call_count, 2)
        self.assertNotIn(cg.ENV_NAME, os.environ)
        self.assertNotIn(cg.AUTO_ENV_NAME, os.environ)

    def test_explicit_policy_survives_incompatible_adapter_and_cpu(self):
        os.environ[cg.ENV_NAME] = "1"
        with patch.object(cg, "detect_cuda_graph_support", side_effect=[False, True]) as probe:
            self.assertFalse(cg.configure_cuda_graph("cuda:0"))
            self.assertFalse(cg.cuda_graph_enabled("cuda:0"))
            self.assertFalse(cg.configure_cuda_graph("cpu"))
            self.assertTrue(cg.cuda_graph_enabled("cuda:1"))
            self.assertEqual(os.environ[cg.ENV_NAME], "1")
            self.assertNotIn(cg.AUTO_ENV_NAME, os.environ)
            os.environ[cg.ENV_NAME] = "0"
            self.assertFalse(cg.configure_cuda_graph("cuda:1"))
            self.assertFalse(cg.cuda_graph_enabled("cuda:1"))
            self.assertEqual(probe.call_count, 2)

    def test_legacy_auto_flag_does_not_disable_a_new_device(self):
        os.environ[cg.ENV_NAME] = os.environ[cg.AUTO_ENV_NAME] = "0"
        with patch.object(cg, "detect_cuda_graph_support", return_value=True):
            self.assertTrue(cg.configure_cuda_graph("cuda:1"))
            self.assertTrue(cg.cuda_graph_enabled("cuda:1"))

    def test_capture_and_replay_select_input_device_and_restore_caller(self):
        active = [torch.device("cuda:0")]
        target = torch.device("cuda:1")

        @contextmanager
        def select(device):
            active.append(device)
            try:
                yield
            finally:
                active.pop()

        def compute(*args):
            self.assertEqual(active[-1], target)
            return "output"

        cuda = self.enterContext(patch.object(torch, "cuda"))
        cuda.device.side_effect = select
        cuda.CUDAGraph.return_value.replay.side_effect = compute
        self.enterContext(patch.object(torch, "empty_like"))
        inputs = (SimpleNamespace(device=target),)
        entry = cg._CapturedCall(compute, inputs)
        cuda.Stream.assert_called_once_with(device=target)
        cuda.graph.assert_called_once_with(entry.graph, stream=cuda.Stream.return_value)
        self.assertEqual(entry.replay(inputs), "output")
        event = entry.done_event
        self.assertEqual(entry.replay(inputs), "output")
        cuda.current_stream.return_value.wait_event.assert_called_once_with(event)
        self.assertEqual(active, [torch.device("cuda:0")])
        self.assertEqual(cuda.device.call_count, 3)
        cuda.synchronize.assert_not_called()
        event.synchronize.assert_not_called()


class GraphCacheTests(unittest.TestCase):
    def test_evict_keeps_busy_graph_alive_until_last_copy(self):
        old, current = Mock(capture_ms=1), Mock(capture_ms=1)
        old.done_event.query.return_value = False
        current.done_event.query.return_value = True
        owner = SimpleNamespace()
        with patch.dict(os.environ, {cg.MAX_CACHE_ENV: "1"}), \
                patch.object(cg, "cuda_graph_enabled", return_value=True), \
                patch.object(cg, "_CapturedCall", side_effect=[old, current]), \
                patch.object(cg, "_retire_pool") as pool:
            value = torch.zeros(1)
            cg.run_cuda_graph(owner, "a", None, value)
            cg.run_cuda_graph(owner, "b", None, value)
            self.assertEqual(cg.get_cuda_graph_stats(owner)["evictions"], 1)
            cg.clear_cuda_graph_cache(owner)
            pool.submit.assert_called_once_with(cg._wait_until_done, old)
            old.done_event.synchronize.assert_not_called()
            cg._wait_until_done(old)
            old.done_event.synchronize.assert_called_once()
            current.done_event.synchronize.assert_not_called()
            self.assertEqual(cg.get_cuda_graph_stats(owner)["entries"], 0)

    def test_clear_during_replay_cannot_retire_before_launch_finishes(self):
        started, release, clearing = threading.Event(), threading.Event(), threading.Event()
        owner = SimpleNamespace()
        entry = Mock(capture_ms=1)

        def blocked(inputs):
            started.set()
            self.assertTrue(release.wait(5))
            return "ok"

        def clear():
            clearing.set()
            cg.clear_cuda_graph_cache(owner)

        entry.replay.side_effect = blocked
        with patch.object(cg, "cuda_graph_enabled", return_value=True), \
                patch.object(cg, "_CapturedCall", return_value=entry), \
                patch.object(cg, "_retire") as retire, ThreadPoolExecutor(2) as workers:
            replay = workers.submit(cg.run_cuda_graph, owner, "x", None, torch.zeros(1))
            try:
                self.assertTrue(started.wait(5))
                cleanup = workers.submit(clear)
                self.assertTrue(clearing.wait(5))
                self.assertFalse(cleanup.done())
                retire.assert_not_called()
            finally:
                release.set()
            self.assertEqual(replay.result(5), "ok")
            cleanup.result(5)
            retire.assert_called_once_with(entry)

    @unittest.skipUnless(torch.cuda.is_available(), "CUDA is required")
    def test_cross_stream_replay_and_clear(self):
        device = torch.device("cuda", torch.cuda.current_device())
        if not cg.configure_cuda_graph(device):
            self.skipTest("CUDA Graph probe failed or disabled")
        owner = SimpleNamespace()
        source = torch.arange(128, device=device, dtype=torch.float32)
        stream = torch.cuda.Stream(device=device)
        current = torch.cuda.current_stream(device)
        stream.wait_stream(current)
        with torch.cuda.stream(stream):
            first = cg.run_cuda_graph(owner, "square", torch.square, source)
        # Reusing static buffers on a second stream must wait on the GPU only.
        with patch.object(torch.cuda, "synchronize", side_effect=AssertionError):
            second = cg.run_cuda_graph(owner, "square", torch.square, source + 1)
            self.assertEqual(cg.get_cuda_graph_stats(owner)["captures"], 1)
            self.assertEqual(cg.get_cuda_graph_stats(owner)["replays"], 2)
            cg.clear_cuda_graph_cache(owner)
        current.wait_stream(stream)
        torch.testing.assert_close(first.cpu(), source.cpu().square())
        torch.testing.assert_close(second.cpu(), (source.cpu() + 1).square())


if __name__ == "__main__":
    unittest.main()
