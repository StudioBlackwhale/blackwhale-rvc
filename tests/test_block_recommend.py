"""Block recommendation search with fake timings (no engine, no devices)."""
import unittest

from block_recommend import (
    GRID_MAX, GRID_MIN, LOW_LATENCY, STABLE, Cancelled, judge, percentile,
    predict_ticks, recommend, recommend_process_count, Probe, min_ticks_for_fade,
)


def linear(intercept_ms, slope, spike=1.0):
    """p95 == max == intercept + slope*block (optionally one spike per run)."""
    calls = []

    def measure(seconds, blocks):
        calls.append((round(seconds, 2), blocks))
        base = intercept_ms + slope * seconds * 1000.0
        values = [base] * blocks
        values[-1] = base * spike
        return values
    measure.calls = calls
    return measure


def first_passing(intercept_ms, slope, criteria):
    for ticks in range(GRID_MIN, GRID_MAX + 1):
        if judge(ticks, [intercept_ms + slope * ticks * 10.0], criteria):
            return ticks
    return None


class BlockRecommendTests(unittest.TestCase):
    def test_finds_the_shortest_passing_block_on_the_grid(self):
        for intercept, slope in ((40, 0.1), (90, 0.05), (150, 0.2), (5, 0.0), (300, 0.3)):
            with self.subTest(intercept=intercept, slope=slope):
                measure = linear(intercept, slope)
                result = recommend(measure, 0.5, STABLE)
                self.assertEqual(result.recommended_ticks, first_passing(intercept, slope, STABLE))
                self.assertTrue(result.final.passed and result.final.confirm)
                # The fit keeps the number of engine rebuilds small.
                self.assertLessEqual(len(measure.calls), 12)

    def test_never_probes_or_recommends_a_block_shorter_than_the_fade(self):
        self.assertEqual([min_ticks_for_fade(f) for f in (0.01, 0.04, 0.1, 0.15)], [GRID_MIN, GRID_MIN, 10, 15])
        measure = linear(5, 0.0)  # anything passes; without the limit the search would go to 0.10 s
        result = recommend(measure, 0.12, STABLE, min_ticks=15)
        self.assertEqual(result.current_ticks, 12)
        self.assertEqual(result.recommended_ticks, 15)
        self.assertTrue(all(seconds >= 0.15 for seconds, _ in measure.calls))

    def test_low_latency_criteria_allow_a_shorter_block(self):
        stable = recommend(linear(100, 0.1), 0.5, STABLE).recommended_ticks
        fast = recommend(linear(100, 0.1), 0.5, LOW_LATENCY).recommended_ticks
        self.assertLess(fast, stable)

    def test_peak_limit_rejects_spiky_blocks(self):
        # p95 alone passes at 0.20 s, but a 1.5x spike breaks the 90% peak limit.
        measure = linear(100, 0.1, spike=1.5)
        result = recommend(measure, 0.5, STABLE)
        ticks = result.recommended_ticks
        self.assertGreater(ticks, first_passing(100, 0.1, STABLE))
        self.assertTrue(judge(ticks, measure(ticks / 100, 240), STABLE))

    def test_nothing_passes(self):
        result = recommend(linear(5000, 0.5), 0.5, STABLE)
        self.assertFalse(result.found)
        self.assertEqual(result.reason, "no_passing_block")

    def test_unstable_confirmation_walks_up_then_gives_up(self):
        state = {"n": 0}

        def flaky(seconds, blocks):
            # Short probes look fine; every long confirmation run has a spike.
            values = [0.3 * seconds * 1000.0] * blocks
            if blocks > 100:
                values[-1] = seconds * 1000.0 * 2
            state["n"] += 1
            return values
        result = recommend(flaky, 0.5, STABLE)
        self.assertFalse(result.found)
        self.assertEqual(result.reason, "unstable")

    def test_cancel_stops_between_measurements(self):
        calls = []
        measure = linear(40, 0.1)

        def counting(seconds, blocks):
            calls.append(seconds)
            return measure(seconds, blocks)
        with self.assertRaises(Cancelled):
            recommend(counting, 0.5, STABLE, cancelled=lambda: len(calls) >= 2)
        self.assertEqual(len(calls), 2)

    def test_current_block_is_clamped_to_the_ui_range(self):
        measure = linear(40, 0.1)
        recommend(measure, 9.0, STABLE)
        self.assertTrue(all(GRID_MIN / 100 <= s <= GRID_MAX / 100 for s, _ in measure.calls))

    def test_prediction_and_percentile_helpers(self):
        probes = [Probe(t, (50 + 0.2 * t * 10,), True) for t in (20, 50, 100)]
        self.assertEqual(predict_ticks(probes, STABLE), 10)  # 50/(0.7-0.2)=100 ms
        self.assertIsNone(predict_ticks(probes[:1], STABLE))
        self.assertEqual(percentile([1, 2, 3, 4], 0.5), 3)
        self.assertEqual(percentile(range(100), 0.95), 95)

    def test_harvest_process_count_prefers_fewer_processes_when_close(self):
        timings = {1: 300, 2: 170, 3: 120, 4: 104, 5: 100, 6: 101, 7: 103, 8: 110}
        chosen, results = recommend_process_count(lambda n, blocks: [timings[n]] * blocks, 8)
        self.assertEqual(chosen, 4)
        self.assertEqual(results, {n: float(v) for n, v in timings.items()})


if __name__ == "__main__":
    unittest.main()
