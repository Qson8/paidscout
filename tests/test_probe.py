import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from unittest import mock
import paidscout
from paidscout import (fetch_review_probe, fetch_json, _reviews_shell,
                       reprobe_failed_probes, REVIEW_UA_PRIMARY,
                       REVIEW_UA_FALLBACK, FAILURES, SECOND_PASS_GAP_S,
                       db_connect)


def _full_feed(n=2):
    return {"feed": {"entry": [
        {"im:rating": {"label": "5"},
         "updated": {"label": "2026-12-06T00:00:00-07:00"}}
        for _ in range(n)]}}


_EMPTY_SHELL = {"feed": {"author": {"name": {"label": "iTunes Store"}}}}


class TestReviewsShell(unittest.TestCase):
    def test_empty_dict_is_shell(self):
        self.assertTrue(_reviews_shell({}))
        self.assertTrue(_reviews_shell(None))

    def test_feed_without_entries_is_shell(self):
        self.assertTrue(_reviews_shell(_EMPTY_SHELL))

    def test_entries_without_rating_are_shell(self):
        self.assertTrue(_reviews_shell({"feed": {"entry": [{"title": {"label": "x"}}]}}))

    def test_entries_with_rating_are_not_shell(self):
        self.assertFalse(_reviews_shell(_full_feed()))


class TestFetchReviewProbeEscalation(unittest.TestCase):
    def setUp(self):
        FAILURES.clear()

    def tearDown(self):
        FAILURES.clear()

    def test_first_try_success_uses_primary_only(self):
        with mock.patch("paidscout.fetch_json", return_value=_full_feed()) as fj, \
                mock.patch("paidscout.time.sleep"):
            n, latest = fetch_review_probe("6803329435", "us", "Chromagraph Camera")
        self.assertEqual(n, 2)
        self.assertEqual(latest, "2026-12-06T00:00:00-07:00")
        self.assertEqual(fj.call_count, 1)
        self.assertEqual(fj.call_args.kwargs["headers"]["User-Agent"], REVIEW_UA_PRIMARY)
        self.assertEqual(FAILURES, [])

    def test_fallback_ua_recovers_empty_shell(self):
        def fake_fetch(url, headers=None):
            ua = (headers or {}).get("User-Agent", "")
            return _EMPTY_SHELL if ua == REVIEW_UA_PRIMARY else _full_feed()
        with mock.patch("paidscout.fetch_json", side_effect=fake_fetch) as fj, \
                mock.patch("paidscout.time.sleep"):
            n, latest = fetch_review_probe("493145008", "us", "Headspace")
        self.assertEqual(n, 2)
        uas = [c.kwargs["headers"]["User-Agent"] for c in fj.call_args_list]
        self.assertIn(REVIEW_UA_FALLBACK, uas)
        self.assertEqual(FAILURES, [])

    def test_both_uas_empty_records_failure(self):
        with mock.patch("paidscout.fetch_json", return_value=_EMPTY_SHELL), \
                mock.patch("paidscout.time.sleep"):
            n, latest = fetch_review_probe("493145008", "us", "Headspace")
        self.assertIsNone(n)
        self.assertEqual(latest, "")
        self.assertIn("review probe empty: Headspace (us) id=493145008", FAILURES)

    def test_prefer_fallback_tries_fallback_first(self):
        with mock.patch("paidscout.fetch_json", return_value=_full_feed()) as fj, \
                mock.patch("paidscout.time.sleep"):
            n, latest = fetch_review_probe("493145008", "us", "Headspace",
                                           prefer_fallback=True)
        self.assertEqual(n, 2)
        self.assertEqual(fj.call_args.kwargs["headers"]["User-Agent"], REVIEW_UA_FALLBACK)

    def test_repeated_empty_probe_lists_failure_once(self):
        # First pass + second pass both hitting an empty shell must not
        # duplicate the failure entry.
        with mock.patch("paidscout.fetch_json", return_value=_EMPTY_SHELL), \
                mock.patch("paidscout.time.sleep"):
            fetch_review_probe("493145008", "us", "Headspace")
            fetch_review_probe("493145008", "us", "Headspace", prefer_fallback=True)
        self.assertEqual(FAILURES, ["review probe empty: Headspace (us) id=493145008"])


class TestFetchJsonHeaders(unittest.TestCase):
    def test_headers_reach_the_request(self):
        resp = mock.MagicMock()
        resp.read.return_value = b'{"a": 1}'
        ctx = mock.MagicMock()
        ctx.__enter__.return_value = resp
        with mock.patch("paidscout.urllib.request.urlopen", return_value=ctx) as uo:
            out = fetch_json("https://example.com/x", headers={"User-Agent": "Test/1"})
        self.assertEqual(out, {"a": 1})
        req = uo.call_args[0][0]
        self.assertEqual(req.get_header("User-agent"), "Test/1")

    def test_default_ua_is_paidscout(self):
        resp = mock.MagicMock()
        resp.read.return_value = b'{"a": 1}'
        ctx = mock.MagicMock()
        ctx.__enter__.return_value = resp
        with mock.patch("paidscout.urllib.request.urlopen", return_value=ctx) as uo:
            fetch_json("https://example.com/x")
        req = uo.call_args[0][0]
        self.assertEqual(req.get_header("User-agent"), REVIEW_UA_PRIMARY)


class TestSecondPassProbe(unittest.TestCase):
    def setUp(self):
        FAILURES.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db_connect(os.path.join(self.tmp.name, "monitor.db"))
        self.today = "2026-12-07"

    def tearDown(self):
        FAILURES.clear()
        self.conn.close()
        self.tmp.cleanup()

    def test_second_pass_merges_and_withdraws_failure(self):
        self.conn.execute("INSERT INTO review_probe VALUES (?,?,?,?,?)",
                          (self.today, "us", "571800810", None, ""))
        self.conn.commit()
        FAILURES.append("review probe empty: Calm (us) id=571800810")
        with mock.patch("paidscout.fetch_review_probe",
                        return_value=(3, "2026-12-06T00:00:00-07:00")) as fr, \
                mock.patch("paidscout.time.sleep"):
            recovered = reprobe_failed_probes(
                self.conn, self.today, [("571800810", "us", "Calm")])
        self.assertEqual(len(recovered), 1)
        self.assertEqual(recovered[0]["n"], 3)
        row = self.conn.execute(
            "SELECT page1_reviews, latest_review_date FROM review_probe "
            "WHERE run_date=? AND country=? AND app_id=?",
            (self.today, "us", "571800810")).fetchone()
        self.assertEqual(row, (3, "2026-12-06T00:00:00-07:00"))
        self.assertNotIn("review probe empty: Calm (us) id=571800810", FAILURES)
        fr.assert_called_once_with("571800810", "us", "Calm", prefer_fallback=True)

    def test_second_pass_still_empty_keeps_failure(self):
        self.conn.execute("INSERT INTO review_probe VALUES (?,?,?,?,?)",
                          (self.today, "us", "571800810", None, ""))
        self.conn.commit()
        FAILURES.append("review probe empty: Calm (us) id=571800810")
        with mock.patch("paidscout.fetch_review_probe",
                        return_value=(None, "")) as fr, \
                mock.patch("paidscout.time.sleep"):
            recovered = reprobe_failed_probes(
                self.conn, self.today, [("571800810", "us", "Calm")])
        self.assertEqual(recovered, [])
        row = self.conn.execute(
            "SELECT page1_reviews FROM review_probe "
            "WHERE run_date=? AND country=? AND app_id=?",
            (self.today, "us", "571800810")).fetchone()
        self.assertIsNone(row[0])
        self.assertIn("review probe empty: Calm (us) id=571800810", FAILURES)
        fr.assert_called_once_with("571800810", "us", "Calm", prefer_fallback=True)

    def test_second_pass_no_failed_probes_does_nothing(self):
        with mock.patch("paidscout.fetch_review_probe") as fr, \
                mock.patch("paidscout.time.sleep") as sl:
            recovered = reprobe_failed_probes(self.conn, self.today, [])
        self.assertEqual(recovered, [])
        fr.assert_not_called()
        sl.assert_not_called()

    def test_second_pass_gap_is_45s(self):
        self.assertEqual(SECOND_PASS_GAP_S, 45)


if __name__ == "__main__":
    unittest.main()
