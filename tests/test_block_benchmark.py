"""Device-free benchmark driver around the realtime callback (model and inference mocked)."""
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

import realtime_backend as backend
import block_benchmark as bench_mod
from block_recommend import STABLE, Cancelled


class FakePool:
    def __init__(self, size=0):
        self.n_cpu = size
        self.calls = []

    def ensure_started(self, n):
        self.calls.append(("ensure", n))
        self.n_cpu = n

    def shutdown(self):
        self.calls.append(("shutdown",))
        self.n_cpu = 0


def fake_settings(**state):
    temp = tempfile.TemporaryDirectory()
    model = Path(temp.name) / "m.pth"
    model.touch()
    settings = backend.RealtimeSettings.from_state(dict(
        {"model_path": str(model), "audio_input": "Mic", "audio_output": "Main"}, **state))
    return settings, temp


class BenchmarkHarness(unittest.TestCase):
    def setUp(self):
        self.settings, temp = fake_settings(input_muted=True, input_gain_db=-30, passthrough=True,
                                            monitor_enabled=True)
        self.addCleanup(temp.cleanup)
        backend.np = np  # normally set by the lazy runtime import inside prepare()
        self.pool = FakePool(0)
        pool_patch = patch.object(backend, "_harvest_pool", self.pool)
        pool_patch.start()
        self.addCleanup(pool_patch.stop)
        self.blocks_seen = []
        self.rebuilds = []

        def prepare(engine_self, settings, warmup=True):
            engine_self.settings = settings
            engine_self.samplerate = 48000
            engine_self.channels = 2
            engine_self.rvc = SimpleNamespace(cache_pitch=MagicMock(), cache_pitchf=MagicMock())
            return True

        def start_vc(engine_self, settings, start_stream=True, warmup=False):
            self.rebuilds.append((settings.block_time, settings.n_cpu, warmup, start_stream))
            engine_self.block_frame = int(round(settings.block_time * 100)) * 480
            return not engine_self._cancelled()

        def process(engine_self, audio, settings):
            self.blocks_seen.append(audio.copy())
            return np.zeros((audio.shape[0], 2), dtype=np.float32)

        for name, fn in (("prepare", prepare), ("_start_vc", start_vc), ("_process_rvc_block", process)):
            p = patch.object(bench_mod._BenchmarkEngine, name, fn)
            p.start()
            self.addCleanup(p.stop)


class BlockBenchmarkTests(BenchmarkHarness):
    def test_synthetic_voice_is_deterministic_and_well_above_the_gate(self):
        a = bench_mod.synthetic_voice(48000, 2.0, gate_db=-50)
        self.assertTrue(np.array_equal(a, bench_mod.synthetic_voice(48000, 2.0, gate_db=-50)))
        self.assertLessEqual(np.max(np.abs(a)), 0.95 + 1e-6)
        frames = a[: len(a) // 480 * 480].reshape(-1, 480)
        rms_db = 20 * np.log10(np.sqrt(np.mean(frames ** 2, axis=1)) + 1e-12)
        self.assertGreater(np.percentile(rms_db, 5), -50 + 6)
        loud = bench_mod.synthetic_voice(48000, 2.0, gate_db=-20)
        self.assertGreater(np.sqrt(np.mean(loud ** 2)), np.sqrt(np.mean(a ** 2)))

    def test_measurement_uses_the_conversion_path_without_mutes_gains_or_outputs(self):
        s = bench_mod.measurement_settings(self.settings)
        self.assertEqual((s.passthrough, s.input_muted, s.input_gain_db, s.monitor_enabled, s.output_enabled),
                         (False, False, 0.0, False, False))
        self.assertTrue(self.settings.input_muted)  # caller's settings untouched

    def test_measure_runs_the_callback_with_signal_and_clears_pitch_history(self):
        bench = bench_mod.BlockBenchmark(self.settings)
        self.assertTrue(bench.load())
        samples = bench.measure(0.25, 30)
        self.assertEqual(len(samples), 30)
        self.assertTrue(all(v >= 0 for v in samples))
        self.assertEqual(self.rebuilds[-1][:3], (0.25, self.settings.n_cpu, True))
        self.assertFalse(self.rebuilds[-1][3])  # never opens a stream
        warm_and_measured = len(self.blocks_seen)
        self.assertGreaterEqual(warm_and_measured, bench_mod.WARMUP_BLOCKS + 30)
        self.assertTrue(all(block.shape == (12000,) for block in self.blocks_seen))
        self.assertGreater(float(np.abs(self.blocks_seen[-1]).max()), 0.01)  # not muted
        bench.engine.rvc.cache_pitch.zero_.assert_called()
        bench.engine.rvc.cache_pitchf.zero_.assert_called()
        self.assertFalse(bench.engine._running)

    def test_cancel_returns_no_samples_and_close_restores_the_harvest_pool(self):
        self.pool.n_cpu = 3
        bench = bench_mod.BlockBenchmark(self.settings)
        bench.load()
        bench.cancel()
        self.assertEqual(bench.measure(0.2, 10), [])
        bench.close()
        self.assertIsNone(bench.engine.rvc)
        self.assertEqual(self.pool.calls[-1], ("ensure", 3))

    def test_harvest_process_count_restarts_the_pool(self):
        settings, temp = fake_settings(algorithm="harvest")
        self.addCleanup(temp.cleanup)
        bench = bench_mod.BlockBenchmark(settings)
        bench.load()
        bench.measure(0.3, 5, processes=2)
        self.assertIn(("ensure", 2), self.pool.calls)
        self.assertEqual(self.rebuilds[-1][1], 2)
        bench.close()
        self.assertEqual(self.pool.calls[-1], ("shutdown",))  # pool was not running before

    def test_job_finds_a_block_and_always_cleans_up(self):
        job = bench_mod.RecommendationJob(self.settings, STABLE)
        with patch.object(bench_mod.BlockBenchmark, "measure",
                          lambda self, seconds, blocks, processes=None: [60 + 0.2 * seconds * 1000] * blocks), \
                patch.object(bench_mod.BlockBenchmark, "close", MagicMock()) as close:
            result = job.run()
        self.assertEqual(result.recommended_ticks, 12)  # 60/(0.7-0.2)=120 ms
        self.assertEqual(result.samplerate, 48000)
        close.assert_called_once()

    def test_job_cancel_from_another_thread(self):
        job = bench_mod.RecommendationJob(self.settings, STABLE)
        started = threading.Event()

        def slow(self_bench, seconds, blocks, processes=None):
            started.set()
            job.cancel()
            return []
        with patch.object(bench_mod.BlockBenchmark, "measure", slow):
            with self.assertRaises(Cancelled):
                job.run()
        self.assertTrue(started.is_set())
        self.assertIsNone(job.bench.engine.rvc)


class CommandLineTests(unittest.TestCase):
    def test_reads_screen_or_saved_state_without_writing(self):
        import json
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
        import recommend_block
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model = root / "m.pth"
            model.touch()
            presets = [{"id": "a", "name": "A", "model_path": str(model),
                        "settings": {"version": 1, "values": {"algorithm": "harvest",
                                                              "parameters": {"サンプリング長さ": 0.3}}}}]
            ui = {"preset_id": "a", "algorithm": "rmvpe", "parameters": {"サンプリング長さ": 0.5},
                  "audio_input": "Mic", "audio_output": "Main"}
            (root / "presets.json").write_text(json.dumps(presets), encoding="utf-8")
            (root / "ui_state.json").write_text(json.dumps(ui), encoding="utf-8")
            before = {p.name: p.read_bytes() for p in root.iterdir()}
            screen = recommend_block.load_state(root, "A", saved=False)
            saved = recommend_block.load_state(root, "A", saved=True)
            self.assertEqual((screen["algorithm"], screen["parameters"]["サンプリング長さ"]), ("rmvpe", 0.5))
            self.assertEqual((saved["algorithm"], saved["parameters"]["サンプリング長さ"]), ("harvest", 0.3))
            self.assertEqual(backend.RealtimeSettings.from_state(saved).block_time, 0.3)
            self.assertEqual(before, {p.name: p.read_bytes() for p in root.iterdir()})
            with self.assertRaises(SystemExit):
                recommend_block.load_state(root, "missing", saved=False)


if __name__ == "__main__":
    unittest.main()
