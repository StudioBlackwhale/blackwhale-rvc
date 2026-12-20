"""No weights, hardware, external executables or live streams required."""
from concurrent.futures import CancelledError, ThreadPoolExecutor
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import numpy as np
import torch

from infer.modules.onnx import realtime_runtime as rt


class RealtimeSynthesisTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.session.run.return_value = [np.ones((1, 1, 15 * 400), dtype=np.float32)]
        self.source = Mock(return_value=(torch.ones(1, 13 * 400, 1), None, None))
        self.window = rt.Window(55, 30, 13, 15)
        self.net = rt.RealtimeSynth(self.session, self.source, 40000, 192, self.window, False, {})
        self.addCleanup(self.net.close)
        self.args = (torch.zeros(1, 55, 768), torch.tensor([55]), torch.zeros(1, 55, dtype=torch.long),
                     torch.arange(55, dtype=torch.float32).view(1, 55), torch.tensor([0]),
                     torch.tensor([30]), torch.tensor([13]), torch.tensor([15]))

    def test_real_window_crops_f0_before_harmonic_not_after_decoding(self):
        with patch.object(rt, "_run_export") as export:
            result, = self.net.infer(*self.args)
        export.assert_not_called()
        self.assertEqual(result.shape, (1, 1, 6000))
        self.assertEqual(self.source.call_args.args[1], 400)
        self.assertTrue(torch.equal(self.source.call_args.args[0], self.args[3][:, 30:43]))
        feed = self.session.run.call_args.args[1]
        self.assertEqual(set(feed), set(rt._INPUTS))
        self.assertEqual(feed["phone"].shape, (1, 55, 768))
        self.assertEqual(feed["harmonic"].shape, (1, 5200, 1))
        self.assertEqual(feed["noise"].shape, (1, 192, 55 - (30 - 24)))

    def test_noise_is_new_each_block_unscaled_and_reproducible(self):
        with torch.random.fork_rng(devices=[]):
            torch.manual_seed(77)
            for _ in range(2):
                self.net.infer(*self.args)
            torch.manual_seed(77)
            for call in self.session.run.call_args_list:
                np.testing.assert_array_equal(call.args[1]["noise"], torch.randn(1, 192, 49).numpy())

    def test_short_context_and_bounds(self):
        self.assertEqual(rt.Window(10, 0, 10, 11).flow_head, 0)
        self.assertEqual(rt.Window(30, 24, 6, 7).flow_head, 0)
        self.assertEqual(rt.Window(30, 25, 5, 4).flow_head, 1)
        for args in [(8, -1, 3, 3), (8, 4, 5, 5), (8, 1, 0, 1), (8, 3, 3, 0), (8, 1.5, 5, 5)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                rt.Window(*args)

    def test_reject_new_geometry_and_non_cpu_contract_before_ort(self):
        for index, value in [(0, self.args[0].half()), (0, self.args[0][:, :, :256]),
                             (1, torch.tensor([56])), (2, torch.full((1, 55), 256)),
                             (3, self.args[3].double()), (4, torch.tensor([1])), (5, 29),
                             (6, torch.tensor([0])), (7, 13), (7, torch.tensor([15.25]))]:
            args = list(self.args)
            args[index] = value
            with self.subTest(position=index), self.assertRaises(ValueError):
                self.net.infer(*args)
        self.session.run.assert_not_called()
        self.source.assert_not_called()

    def test_reject_invalid_waveforms(self):
        for output in [np.ones((1, 1, 6000)), np.ones((1, 1, 5200), dtype=np.float32),
                       np.full((1, 1, 6000), np.nan, dtype=np.float32)]:
            self.session.run.return_value = [output]
            with self.assertRaises(ValueError):
                self.net.infer(*self.args)

    def test_concurrent_callback_never_waits_or_closes_live_session(self):
        started = threading.Event()
        release = threading.Event()

        def run(*args):
            started.set()
            if not release.wait(5):
                raise AssertionError("Callback was blocked")
            return self.session.run.return_value

        self.session.run.side_effect = run
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.net.infer, *self.args)
            try:
                self.assertTrue(started.wait(3))
                with self.assertRaisesRegex(RuntimeError, "in use"):
                    self.net.infer(*self.args)
                closer = pool.submit(self.net.close)
                self.session.close.assert_not_called()
            finally:
                release.set()
            first.result(timeout=3)
            closer.result(timeout=3)
        self.net.close()
        self.session.close.assert_called_once()
        self.assertIsNone(self.net.session)
        with self.assertRaisesRegex(RuntimeError, "closed"):
            self.net.infer(*self.args)

    def test_cache_key_tracks_each_window_dimension_and_device(self):
        with patch("tools.prepare_onnx_cache.identity", side_effect=lambda p, d: {"device": d}):
            key = rt._identity(None, self.window, 0)
            for name in vars(self.window):
                other = rt.Window(**{**vars(self.window), name: getattr(self.window, name) + 1})
                self.assertNotEqual(key, rt._identity(None, other, 0))
            self.assertNotEqual(key, rt._identity(None, self.window, None))
            self.assertEqual(key["graph"], "synth-v2-f0-realtime")

    def test_external_weights_round_trip_and_small_constants(self):
        import onnx

        arrays = [np.arange(n, dtype=np.float32) for n in (320, 1, 16, 257)]
        items = [onnx.numpy_helper.from_array(a, name="x" + str(i)) for i, a in enumerate(arrays)]
        graph = onnx.helper.make_model(onnx.helper.make_graph([], "test", [], [], initializer=items))
        with tempfile.TemporaryDirectory() as folder:
            dest, weights = [Path(folder) / name for name in rt.artifact_cache.FILES]
            rt._save_graph(graph, dest, weights)
            self.assertEqual(weights.stat().st_size, arrays[0].nbytes + arrays[-1].nbytes)
            restored = onnx.load(str(dest))
            for old, new in zip(arrays, restored.graph.initializer):
                np.testing.assert_array_equal(old, onnx.numpy_helper.to_array(new))

    def test_cancel_before_loading(self):
        with patch.object(rt, "_source") as source:
            with self.assertRaises(CancelledError):
                rt.prepare_realtime("missing.pth", "unused", **vars(self.window), cancel=lambda: True)
        source.assert_not_called()

    def test_cancel_on_session_open_releases_resource(self):
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / "synth.pth"
            model.touch()
            cancelled = threading.Event()

            def open_session(*args):
                cancelled.set()
                return self.session

            with patch.object(rt, "_source", return_value=(self.source, 40000, 192)), \
                    patch.object(rt, "_identity", return_value={}), \
                    patch.object(rt.artifact_cache, "prepare", return_value=(Path(folder), True)), \
                    patch("infer.modules.onnx.winml_session.open_session", side_effect=open_session):
                with self.assertRaises(CancelledError):
                    rt.prepare_realtime(model, folder, **vars(self.window), cancel=cancelled.is_set)
        self.session.close.assert_called_once()

    def test_reject_unsupported_checkpoints_before_export(self):
        for version, f0 in (("v1", 1), ("v2", 0)):
            with patch.object(rt.torch, "load", return_value={"version": version, "f0": f0}) as load:
                with self.assertRaisesRegex(ValueError, "v2 F0"):
                    rt._checkpoint("test.pth")
                load.assert_called_once_with("test.pth", map_location="cpu", weights_only=True)
