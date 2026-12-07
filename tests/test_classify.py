import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import paidscout
from paidscout import (classify_offline, is_big, fmt_delta, free_earners,
                       window_trend, window_trends, TREND_WINDOWS,
                       divergence_flag, probe_status, PROBE_STALE_DAYS,
                       marketing_chart, db_connect, DEFAULT_CONFIG,
                       is_noise_delta, baseline_per_day, baseline_deviation)

POS = DEFAULT_CONFIG["offline_positive"]
NEG = DEFAULT_CONFIG["offline_negative"]
BIG = DEFAULT_CONFIG["big_companies"]

class TestClassifyOffline(unittest.TestCase):
    def test_pure_offline(self):
        self.assertEqual(classify_offline(
            "Play completely offline. No wifi needed, single player, no ads.", POS, NEG), "offline")

    def test_offline_chinese(self):
        self.assertEqual(classify_offline("无需联网，单机游戏，本地存档。", POS, NEG), "offline")

    def test_online_leaning(self):
        self.assertEqual(classify_offline(
            "Online multiplayer battles. Requires internet. Live streaming events.", POS, NEG), "online-leaning")

    def test_unknown(self):
        self.assertEqual(classify_offline("A nice app for everyone.", POS, NEG), "unknown")

    def test_big_company(self):
        self.assertTrue(is_big("Mojang AB", BIG))
        self.assertTrue(is_big("Shenzhen Tencent Tianyou Technology Ltd", BIG))
        self.assertTrue(is_big("X.D. Network Inc.", BIG))
        self.assertTrue(is_big("East2west Network Tech. Co. Ltd.", BIG))
        self.assertTrue(is_big("Bandai Namco Entertainment Inc.", BIG))
        self.assertFalse(is_big("Seungyun Kim", BIG))
        self.assertFalse(is_big("", BIG))

class TestFmtDelta(unittest.TestCase):
    def test_positive(self):
        self.assertEqual(fmt_delta(123), "+123")

    def test_negative_is_annotated_not_broken(self):
        out = fmt_delta(-123)
        self.assertNotIn("+-", out)
        self.assertIn("version reset", out)

    def test_none(self):
        self.assertEqual(fmt_delta(None), "—")

class TestFreeEarners(unittest.TestCase):
    def setUp(self):
        self.meta = {
            "1": {"price": 0, "trackName": "Free Earner", "sellerName": "Indie Dev",
                  "averageUserRating": 4.5, "userRatingCount": 1200,
                  "primaryGenreName": "Utilities", "description": "offline tool"},
            "2": {"price": 2.99, "trackName": "Paid App", "sellerName": "Someone",
                  "averageUserRating": 4.0, "userRatingCount": 50,
                  "primaryGenreName": "Games", "description": ""},
            "3": {"price": 0, "trackName": "Free NoFreeChart", "sellerName": "Duo",
                  "averageUserRating": 4.2, "userRatingCount": 88,
                  "primaryGenreName": "Education", "description": ""},
        }
        self.grossing = {"1": 5, "2": 3, "3": 9, "4": 1}
        self.free = {"1": 12}

    def test_only_free_price_kept(self):
        out = free_earners(self.grossing, self.free, self.meta)
        self.assertEqual([r["app_id"] for r in out], ["1", "3"])

    def test_sorted_by_grossing_rank(self):
        out = free_earners(self.grossing, self.free, self.meta)
        self.assertEqual([r["grank"] for r in out], [5, 9])

    def test_free_chart_rank_annotated(self):
        out = free_earners(self.grossing, self.free, self.meta)
        self.assertEqual(out[0]["frank"], 12)
        self.assertIsNone(out[1]["frank"])

    def test_missing_meta_skipped(self):
        out = free_earners(self.grossing, self.free, self.meta)
        self.assertNotIn("4", [r["app_id"] for r in out])

class TestWindowTrend(unittest.TestCase):
    def test_too_thin(self):
        self.assertIsNone(window_trend([]))
        self.assertIsNone(window_trend([("2026-11-07", 100)]))
        self.assertIsNone(window_trend([("2026-11-07", 100), ("2026-11-06", 99)]))

    def test_short_history_uses_real_span(self):
        rows = [("2026-11-07", 160), ("2026-11-02", 100)]
        v, span = window_trend(rows)
        self.assertEqual(span, 5)
        self.assertAlmostEqual(v, 12.0)

    def test_30d_window_preferred_over_7d(self):
        rows = [("2026-11-07", 1000), ("2026-10-31", 940), ("2026-10-08", 400), ("2026-10-01", 380)]
        v, span = window_trend(rows)
        self.assertEqual(span, 30)
        self.assertAlmostEqual(v, 20.0)

    def test_7d_when_only_10_days(self):
        rows = [("2026-11-07", 500), ("2026-10-31", 430), ("2026-10-28", 400)]
        v, span = window_trend(rows)
        self.assertEqual(span, 7)
        self.assertAlmostEqual(v, 10.0)

    def test_fixed_windows_are_3_7_30(self):
        self.assertEqual(TREND_WINDOWS, (3, 7, 30))

    def test_window_trends_reports_all_three(self):
        # 35 days of history: all three windows supported, each with its
        # real span. 3d baseline = newest observation at/before newest-3d.
        rows = [("2026-12-07", 1000), ("2026-12-04", 940),
                ("2026-11-30", 880), ("2026-11-07", 400)]
        t = window_trends(rows)
        self.assertEqual(set(t), {3, 7, 30})
        self.assertAlmostEqual(t[3][0], (1000 - 940) / 3)
        self.assertEqual(t[3][1], 3)
        self.assertAlmostEqual(t[7][0], (1000 - 880) / 7)
        self.assertEqual(t[7][1], 7)
        self.assertAlmostEqual(t[30][0], (1000 - 400) / 30)
        self.assertEqual(t[30][1], 30)

    def test_window_trends_unsupported_windows_are_none(self):
        # 5 days of history: only the 3d window is supported.
        rows = [("2026-11-12", 200), ("2026-11-07", 100)]
        t = window_trends(rows)
        self.assertIsNotNone(t[3])
        self.assertIsNone(t[7])
        self.assertIsNone(t[30])

    def test_window_trend_longest_still_works(self):
        # window_trend keeps longest-window semantics for callers that
        # want a single number; default windows are now the fixed 3/7/30.
        rows = [("2026-12-07", 1000), ("2026-12-04", 940),
                ("2026-11-30", 880), ("2026-11-07", 400)]
        v, span = window_trend(rows)
        self.assertEqual(span, 30)
        self.assertAlmostEqual(v, 20.0)


class TestDivergenceFlag(unittest.TestCase):
    def test_super_c80_case(self):
        # Fell 22 ranks while gaining +60/day: the 2026-12-07 case.
        self.assertEqual(divergence_flag(-22, 60.0, False),
                         "DIVERGE rank down but ratings up")

    def test_rank_up_but_flat(self):
        self.assertEqual(divergence_flag(24, 0.0, False),
                         "DIVERGE rank up but ratings flat")
        self.assertEqual(divergence_flag(10, 4.9, False),
                         "DIVERGE rank up but ratings flat")

    def test_small_moves_are_not_divergence(self):
        self.assertEqual(divergence_flag(-7, 60.0, False), "")
        self.assertEqual(divergence_flag(7, 0.0, False), "")
        self.assertEqual(divergence_flag(-22, 9.9, False), "")

    def test_noise_and_none_never_flag(self):
        self.assertEqual(divergence_flag(-22, 60.0, True), "")
        self.assertEqual(divergence_flag(None, 60.0, False), "")
        self.assertEqual(divergence_flag(-22, None, False), "")

    def test_agreeing_signals_do_not_flag(self):
        self.assertEqual(divergence_flag(10, 15.0, False), "")
        self.assertEqual(divergence_flag(-10, -2.0, False), "")


class TestProbeStatus(unittest.TestCase):
    def _conn_with(self, rows):
        import tempfile
        d = tempfile.mkdtemp()
        conn = db_connect(os.path.join(d, "t.db"))
        conn.executemany("INSERT OR REPLACE INTO review_probe VALUES (?,?,?,?,?)", rows)
        conn.commit()
        return conn

    def test_stale_after_threshold(self):
        conn = self._conn_with([
            ("2026-12-07", "cn", "1", 50, "2026-11-25T10:00:00Z"),
            ("2026-12-06", "cn", "1", 50, "2026-11-25T10:00:00Z"),
        ])
        state, detail = probe_status(conn, "2026-12-07", "cn", "1")
        self.assertEqual(state, "stale")
        self.assertIn("12d", detail)

    def test_ok_within_threshold(self):
        conn = self._conn_with([
            ("2026-12-07", "cn", "1", 50, "2026-12-05T10:00:00Z"),
        ])
        state, _ = probe_status(conn, "2026-12-07", "cn", "1")
        self.assertEqual(state, "ok")

    def test_failed_streak_counts_consecutive_nulls(self):
        conn = self._conn_with([
            ("2026-12-07", "cn", "1", None, ""),
            ("2026-12-06", "cn", "1", None, ""),
            ("2026-12-05", "cn", "1", 40, "2026-12-04T10:00:00Z"),
        ])
        state, detail = probe_status(conn, "2026-12-07", "cn", "1")
        self.assertEqual(state, "failed_streak")
        self.assertIn("2 runs", detail)

    def test_single_failed_run_is_not_a_streak(self):
        conn = self._conn_with([
            ("2026-12-07", "cn", "1", None, ""),
            ("2026-12-06", "cn", "1", 40, "2026-12-05T10:00:00Z"),
        ])
        state, _ = probe_status(conn, "2026-12-07", "cn", "1")
        self.assertEqual(state, "failed")

    def test_stale_threshold_constant(self):
        self.assertEqual(PROBE_STALE_DAYS, 7)

    def test_no_history(self):
        conn = self._conn_with([])
        state, _ = probe_status(conn, "2026-12-07", "cn", "1")
        self.assertEqual(state, "no_history")


class TestMarketingFallback(unittest.TestCase):
    def test_full_fetch_used_when_it_works(self):
        orig = paidscout.fetch_json
        paidscout.fetch_json = lambda url, retries=3, timeout=25: {
            "feed": {"results": [{"id": 1}, {"id": 2}]}}
        try:
            rows, note = marketing_chart("us", "top-paid", 50)
            self.assertEqual(rows, [("1", 1), ("2", 2)])
            self.assertEqual(note, "")
        finally:
            paidscout.fetch_json = orig

    def test_degrades_to_limit_20(self):
        orig = paidscout.fetch_json
        calls = []
        def fake(url, retries=3, timeout=25):
            calls.append(url)
            if "/50/" in url:
                return None
            return {"feed": {"results": [{"id": 9}]}}
        paidscout.fetch_json = fake
        try:
            rows, note = marketing_chart("us", "top-paid", 50)
            self.assertEqual(rows, [("9", 1)])
            self.assertIn("limit=20", note)
            self.assertEqual(len(calls), 2)
        finally:
            paidscout.fetch_json = orig

    def test_total_failure_returns_empty_and_records(self):
        orig = paidscout.fetch_json
        paidscout.fetch_json = lambda url, retries=3, timeout=25: None
        before = len(paidscout.FAILURES)
        try:
            rows, note = marketing_chart("us", "top-paid", 50)
            self.assertEqual(rows, [])
            self.assertEqual(note, "failed")
            self.assertTrue(any("marketing us top-paid" in f for f in paidscout.FAILURES[before:]))
        finally:
            paidscout.fetch_json = orig
            del paidscout.FAILURES[before:]


class TestNoiseThreshold(unittest.TestCase):
    def test_small_base_small_delta_is_noise(self):
        self.assertTrue(is_noise_delta(500, 4, 1))
        self.assertTrue(is_noise_delta(999, 12, 3))  # 4/day

    def test_at_threshold_is_not_noise(self):
        self.assertFalse(is_noise_delta(500, 5, 1))   # exactly 5/day
        self.assertFalse(is_noise_delta(1000, 4, 1))  # base at 1000

    def test_none_is_not_noise(self):
        self.assertFalse(is_noise_delta(None, 4, 1))
        self.assertFalse(is_noise_delta(500, None, 1))


class TestBaseline(unittest.TestCase):
    def test_median_of_daily_deltas(self):
        rows = [("2026-12-06", 100), ("2026-12-05", 90), ("2026-12-04", 80),
                ("2026-12-03", 70), ("2026-12-02", 60)]
        v, span = baseline_per_day(rows)
        self.assertAlmostEqual(v, 10.0)
        self.assertEqual(span, 4)

    def test_median_robust_to_one_spike_day(self):
        rows = [("2026-12-06", 150), ("2026-12-05", 100), ("2026-12-04", 90),
                ("2026-12-03", 80), ("2026-12-02", 70)]
        v, _ = baseline_per_day(rows)
        self.assertAlmostEqual(v, 10.0)  # deltas 50,10,10,10 -> median 10

    def test_version_reset_negative_excluded(self):
        rows = [("2026-12-06", 50), ("2026-12-05", 1000), ("2026-12-04", 990),
                ("2026-12-03", 980), ("2026-12-02", 970)]
        v, span = baseline_per_day(rows)
        self.assertAlmostEqual(v, 10.0)  # -950 reset delta excluded
        self.assertEqual(span, 4)

    def test_thin_history_returns_none(self):
        self.assertIsNone(baseline_per_day([("2026-12-06", 100), ("2026-12-05", 90)]))
        self.assertIsNone(baseline_per_day([("2026-12-06", 100)]))
        self.assertIsNone(baseline_per_day([]))

    def test_spike_needs_2x_and_minimum(self):
        self.assertEqual(baseline_deviation(25.0, 10.0, 25), "SPIKE")
        self.assertEqual(baseline_deviation(12.0, 3.0, 12), "SPIKE")
        self.assertEqual(baseline_deviation(15.0, 10.0, 15), "")   # < 2x
        self.assertEqual(baseline_deviation(9.0, 3.0, 9), "")      # < 10/d floor

    def test_fade_needs_half_or_less(self):
        self.assertEqual(baseline_deviation(2.0, 10.0, 2), "FADE")
        self.assertEqual(baseline_deviation(0.0, 6.0, 0), "FADE")
        self.assertEqual(baseline_deviation(3.0, 5.0, 3), "")      # > half
        self.assertEqual(baseline_deviation(2.0, 4.0, 2), "")      # baseline < 5

    def test_reset_never_triggers_fade(self):
        self.assertEqual(baseline_deviation(-5.0, 10.0, -50), "")

    def test_none_inputs_return_empty(self):
        self.assertEqual(baseline_deviation(None, 10.0, 5), "")
        self.assertEqual(baseline_deviation(5.0, None, 5), "")
        self.assertEqual(baseline_deviation(5.0, 10.0, None), "")

if __name__ == "__main__":
    unittest.main()
