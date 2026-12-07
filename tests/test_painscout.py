import json, os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from painscout import (classify_text, is_noise_only, score_cluster,
                       deidentify, TAXONOMY, DEFAULT_CONFIG,
                       build_cards, render_card_md, prior_card_history,
                       RESONANCE_GATE_SNAPSHOTS)

class TestClassifyText(unittest.TestCase):
    def test_subscription_opaque_en(self):
        cats, _ = classify_text(
            "I signed up for a free trial and they charged me for a full year. "
            "Customer service refused to refund it.")
        self.assertIn("sub_opaque", cats)

    def test_subscription_opaque_zh(self):
        cats, _ = classify_text("一打开就要求绑定免密支付，试用就扣了我198，退不了款。")
        self.assertIn("sub_opaque", cats)

    def test_plan_rigid_from_section0_quote(self):
        # Section-0 card D-3's de-identified quote must classify as plan rigidity.
        cats, _ = classify_text(
            "The only way you can edit payments or extra payments is by "
            "resetting your data entirely.")
        self.assertIn("plan_rigid", cats)

    def test_credits_expiry_zh(self):
        # Section-0 card C-2's core complaint.
        cats, sig = classify_text("按张买还限时，过期就清零，我真金白银买的，为什么不还给我")
        self.assertIn("credits_wall", cats)
        self.assertTrue(sig["payment"])

    def test_ai_aversion(self):
        cats, _ = classify_text("The new AI coach and AI voice narrations ruined it for me.")
        self.assertIn("ai_aversion", cats)
        cats_zh, _ = classify_text("换成AI配音之后完全没法听，像机器人念经。")
        self.assertIn("ai_aversion", cats_zh)

    def test_forced_flow_from_section0_quote(self):
        cats, _ = classify_text(
            "Logging on requires me to answer 1 million questions about my "
            "goals before I can even meditate.")
        self.assertIn("forced_flow", cats)

    def test_trust_export_lockin_zh(self):
        cats, _ = classify_text("数据就放在我自己手机上，导出还要开会员，吃相是真难看。")
        self.assertIn("trust_data", cats)

    def test_gen_fail_zh(self):
        cats, _ = classify_text("冲了10块钱，总说图片不符合范围，又不给我说原因。")
        self.assertIn("gen_fail", cats)

    def test_harvested_auto_deduct(self):
        # Real first-run phrasing (Headspace, 2026-11-08).
        cats, _ = classify_text(
            "A spam that auto-deducts your money as you download it, no "
            "matter you sign up for its membership or not.")
        self.assertIn("sub_opaque", cats)

    def test_harvested_credits_double_limit_zh(self):
        # Real first-run phrasing (PixCake, 2026-11-08).
        cats, _ = classify_text(
            "收费还要双重限制，限制时间限制张数，按张数购买还限定使用时间，霸王条款。")
        self.assertIn("credits_wall", cats)

    def test_harvested_ai_chatbot(self):
        cats, _ = classify_text(
            "They added the AI chat bot that they wanted you to use like a therapist.")
        self.assertIn("ai_aversion", cats)

    def test_harvested_cancelled_still_billed(self):
        cats, _ = classify_text("Cancelled, still billed — I cancelled and "
                                "just received a bill for the month.")
        self.assertIn("sub_opaque", cats)

    def test_harvested_gen_fail_95_zh(self):
        cats, _ = classify_text("为什么每次到进度95就失败？？？生成不了啊")
        self.assertIn("gen_fail", cats)

    def test_neutral_text_no_classes(self):
        cats, sig = classify_text("I love this app, it helps me relax every evening.")
        self.assertEqual(cats, set())
        self.assertFalse(sig["workaround"])

class TestSignals(unittest.TestCase):
    def test_workaround_en(self):
        _, sig = classify_text("Gave up and went back to my excel spreadsheet.")
        self.assertTrue(sig["workaround"])

    def test_workaround_zh(self):
        _, sig = classify_text("没办法，只能用备忘录凑合记每一笔。")
        self.assertTrue(sig["workaround"])

    def test_payment_language(self):
        _, sig = classify_text("I would pay for a one-time purchase, just not a subscription.")
        self.assertTrue(sig["payment"])

    def test_unresolved(self):
        _, sig = classify_text("Still can't export after the update, it never fixed anything.")
        self.assertTrue(sig["unresolved"])

class TestNoise(unittest.TestCase):
    def test_pure_price_rage_short_is_noise(self):
        text = "Too expensive!! greedy rip-off"
        cats, sig = classify_text(text)
        self.assertTrue(is_noise_only(text, cats, sig))

    def test_price_rage_with_workaround_not_noise(self):
        text = ("Too expensive and greedy — I keep my own excel spreadsheet "
                "to track everything instead, it works fine for me.")
        cats, sig = classify_text(text)
        self.assertFalse(is_noise_only(text, cats, sig))

    def test_detailed_complaint_not_noise(self):
        text = ("They charged me after the free trial converted and support "
                "refused to refund — the cancel flow is deliberately hidden "
                "three menus deep so nobody can find it in time.")
        cats, sig = classify_text(text)
        self.assertFalse(is_noise_only(text, cats, sig))

class TestScoreCluster(unittest.TestCase):
    def test_full_marks(self):
        sc = score_cluster(count=25, workaround_hits=3, payment_hits=2,
                           apps_hit=3, unresolved_hits=2, noise_hits=0)
        self.assertEqual(sc, {"freq": 2, "intensity": 2, "unmet": 2, "total": 6})

    def test_card_threshold(self):
        # freq 1 (6 hits) + intensity 1 (one workaround) + unmet 2
        # (cross-app resonance AND an unresolved marker) = 4 -> card.
        sc = score_cluster(count=6, workaround_hits=1, payment_hits=0,
                           apps_hit=2, unresolved_hits=1, noise_hits=1)
        self.assertEqual(sc["total"], 4)
        # Same cluster without the unresolved marker stays at 3 (observed).
        sc = score_cluster(count=6, workaround_hits=1, payment_hits=0,
                           apps_hit=2, unresolved_hits=0, noise_hits=1)
        self.assertEqual(sc["total"], 3)

    def test_small_cluster_scores_low(self):
        sc = score_cluster(count=2, workaround_hits=0, payment_hits=0,
                           apps_hit=1, unresolved_hits=0, noise_hits=3)
        self.assertEqual(sc["total"], 0)

    def test_unmet_needs_resonance_or_repetition(self):
        sc = score_cluster(count=12, workaround_hits=0, payment_hits=0,
                           apps_hit=1, unresolved_hits=1, noise_hits=0)
        self.assertEqual(sc["unmet"], 1)
        sc2 = score_cluster(count=12, workaround_hits=0, payment_hits=0,
                            apps_hit=1, unresolved_hits=0, noise_hits=0)
        self.assertEqual(sc2["unmet"], 0)

    def test_resonance_alone_lifts_unmet_to_one(self):
        sc = score_cluster(count=5, workaround_hits=0, payment_hits=0,
                           apps_hit=3, unresolved_hits=0, noise_hits=0)
        self.assertEqual(sc["unmet"], 1)

class TestDeidentify(unittest.TestCase):
    def test_strips_url_and_email(self):
        out = deidentify("broken, see https://example.com/x or mail me a@b.com please")
        self.assertNotIn("example.com", out)
        self.assertNotIn("a@b.com", out)

    def test_truncates(self):
        out = deidentify("x" * 500, limit=140)
        self.assertEqual(len(out), 140)

    def test_collapses_whitespace(self):
        self.assertEqual(deidentify("a\n\n  b\tc"), "a b c")

class TestSeedConfig(unittest.TestCase):
    def test_three_categories_with_apps(self):
        keys = [c["key"] for c in DEFAULT_CONFIG["categories"]]
        self.assertEqual(keys, ["meditation", "debt", "kidsdraw"])
        for c in DEFAULT_CONFIG["categories"]:
            self.assertGreaterEqual(len(c["apps"]), 2)
            for app_id, cc, _label in c["apps"]:
                self.assertTrue(app_id.isdigit(), app_id)
                self.assertIn(cc, ("us", "cn"))

    def test_taxonomy_has_eight_classes(self):
        self.assertEqual(len(TAXONOMY), 8)

    def test_resonance_gate_is_four_snapshots(self):
        self.assertEqual(RESONANCE_GATE_SNAPSHOTS, 4)


def _fake_cat():
    return {"key": "meditation", "name_zh": "冥想", "prefix": "M"}


def _fake_stats(hn_matched=None):
    return {"classes": {
        "ai_aversion": {"count": 12, "noise": 0, "workaround": 2, "payment": 2,
                        "unresolved": 2, "concrete": 4,
                        "apps": {"Calm", "Headspace"},
                        "quotes": [{"text": "hate the ai voice", "strong": True,
                                    "rating": 1, "app": "Calm"}]},
        "sub_opaque": {"count": 1, "noise": 0, "workaround": 0, "payment": 0,
                       "unresolved": 0, "concrete": 0, "apps": {"Calm"},
                       "quotes": []},
    }, "hn_matched": hn_matched if hn_matched is not None else {"ai_aversion": 5}}


class TestResonance(unittest.TestCase):
    def test_gate_closed_card_has_no_resonance_fields(self):
        cards, _ = build_cards(_fake_cat(), _fake_stats(), "2026-12-07",
                               resonance={"enabled": False, "prior_history": {}})
        self.assertEqual(len(cards), 1)
        self.assertFalse(cards[0]["resonance"]["enabled"])
        lines = render_card_md(cards[0])
        self.assertTrue(any("冷启动期停算" in ln for ln in lines))
        self.assertFalse(any("既往快照中出卡" in ln for ln in lines))

    def test_gate_open_counts_persistence_and_hn(self):
        hist = {("meditation", "ai_aversion"): ["2026-11-16", "2026-11-30"]}
        cards, _ = build_cards(_fake_cat(), _fake_stats(), "2026-12-07",
                               resonance={"enabled": True, "prior_history": hist})
        res = cards[0]["resonance"]
        self.assertTrue(res["enabled"])
        self.assertEqual(res["persistence_weeks"], 2)
        self.assertEqual(res["hn_matched"], 5)
        self.assertTrue(res["cross_source"])
        lines = render_card_md(cards[0])
        self.assertTrue(any("既往快照中出卡 2 次" in ln for ln in lines))
        self.assertTrue(any("双源" in ln for ln in lines))

    def test_gate_open_hn_zero_means_reviews_only(self):
        cards, _ = build_cards(_fake_cat(), _fake_stats({"ai_aversion": 0}),
                               "2026-12-07",
                               resonance={"enabled": True, "prior_history": {}})
        res = cards[0]["resonance"]
        self.assertTrue(res["enabled"])
        self.assertFalse(res["cross_source"])
        lines = render_card_md(cards[0])
        self.assertTrue(any("仅评论源" in ln for ln in lines))

    def test_resonance_never_changes_score(self):
        # Same cluster, gate open vs closed: identical 6-point score.
        stats = _fake_stats()
        c_closed, _ = build_cards(_fake_cat(), stats, "2026-12-07",
                                  resonance={"enabled": False, "prior_history": {}})
        c_open, _ = build_cards(_fake_cat(), stats, "2026-12-07",
                                resonance={"enabled": True, "prior_history":
                                           {("meditation", "ai_aversion"): ["2026-11-30"]}})
        self.assertEqual(c_closed[0]["score"], c_open[0]["score"])
        self.assertEqual(c_closed[0]["score"]["total"], 6)


class TestPriorCardHistory(unittest.TestCase):
    def test_reads_prior_cards_skips_today_and_bad_files(self):
        import tempfile
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "painscout-2026-11-30.json"), "w", encoding="utf-8") as f:
            json.dump({"date": "2026-11-30", "cards": [
                {"category": "meditation", "class": "ai_aversion"},
                {"category": "meditation", "class": "sub_opaque"}]}, f)
        with open(os.path.join(d, "painscout-2026-12-07.json"), "w", encoding="utf-8") as f:
            json.dump({"date": "2026-12-07", "cards": [
                {"category": "meditation", "class": "ai_aversion"}]}, f)
        with open(os.path.join(d, "painscout-2026-11-23.json"), "w", encoding="utf-8") as f:
            f.write("{not json")
        hist = prior_card_history(d, "2026-12-07")
        self.assertEqual(hist[("meditation", "ai_aversion")], ["2026-11-30"])
        self.assertEqual(hist[("meditation", "sub_opaque")], ["2026-11-30"])

    def test_missing_dir_returns_empty(self):
        self.assertEqual(prior_card_history("/nonexistent-dir-xyz", "2026-12-07"), {})

if __name__ == "__main__":
    unittest.main()


from unittest import mock
from painscout import (fetch_reviews, fetch_json, _reviews_shell,
                       _absorb_reviews, _new_classes, reprobe_failed_apps,
                       REVIEW_UA_PRIMARY, REVIEW_UA_FALLBACK, FAILURES,
                       SECOND_PASS_GAP_S)


def _full_feed(n=2):
    return {"feed": {"entry": [
        {"im:rating": {"label": "1"}, "title": {"label": "charged"},
         "content": {"label": "they charged me after the free trial converted and refused to refund my money"},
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


class TestFetchReviewsEscalation(unittest.TestCase):
    def setUp(self):
        FAILURES.clear()

    def tearDown(self):
        FAILURES.clear()

    def test_first_try_success_uses_primary_only(self):
        with mock.patch("painscout.fetch_json", return_value=_full_feed()) as fj, \
                mock.patch("painscout.time.sleep"):
            out = fetch_reviews("571800810", "us", pages=1)
        self.assertEqual(len(out), 2)
        self.assertEqual(fj.call_count, 1)
        self.assertEqual(fj.call_args.kwargs["headers"]["User-Agent"], REVIEW_UA_PRIMARY)
        self.assertEqual(FAILURES, [])

    def test_fallback_ua_recovers_empty_shell(self):
        def fake_fetch(url, headers=None):
            ua = (headers or {}).get("User-Agent", "")
            return _EMPTY_SHELL if ua == REVIEW_UA_PRIMARY else _full_feed()
        with mock.patch("painscout.fetch_json", side_effect=fake_fetch) as fj, \
                mock.patch("painscout.time.sleep"):
            out = fetch_reviews("493145008", "us", pages=1)
        self.assertEqual(len(out), 2)
        uas = [c.kwargs["headers"]["User-Agent"] for c in fj.call_args_list]
        self.assertIn(REVIEW_UA_FALLBACK, uas)
        self.assertEqual(FAILURES, [])

    def test_both_uas_empty_records_failure(self):
        with mock.patch("painscout.fetch_json", return_value=_EMPTY_SHELL), \
                mock.patch("painscout.time.sleep"):
            out = fetch_reviews("493145008", "us", pages=1)
        self.assertEqual(out, [])
        self.assertIn("reviews empty: us id=493145008 page1", FAILURES)

    def test_prefer_fallback_tries_fallback_first(self):
        with mock.patch("painscout.fetch_json", return_value=_full_feed()) as fj, \
                mock.patch("painscout.time.sleep"):
            out = fetch_reviews("493145008", "us", pages=1, prefer_fallback=True)
        self.assertEqual(len(out), 2)
        self.assertEqual(fj.call_args.kwargs["headers"]["User-Agent"], REVIEW_UA_FALLBACK)


class TestFetchJsonHeaders(unittest.TestCase):
    def test_headers_reach_the_request(self):
        resp = mock.MagicMock()
        resp.read.return_value = b'{"a": 1}'
        ctx = mock.MagicMock()
        ctx.__enter__.return_value = resp
        with mock.patch("painscout.urllib.request.urlopen", return_value=ctx) as uo:
            out = fetch_json("https://example.com/x", headers={"User-Agent": "Test/1"})
        self.assertEqual(out, {"a": 1})
        req = uo.call_args[0][0]
        self.assertEqual(req.get_header("User-agent"), "Test/1")


class TestAbsorbAndSecondPass(unittest.TestCase):
    def setUp(self):
        FAILURES.clear()

    def tearDown(self):
        FAILURES.clear()

    def _review(self, rating, body):
        return {"rating": rating, "title": "t", "body": body, "date": "2026-12-06"}

    def test_absorb_counts_only_low_star(self):
        classes = _new_classes()
        reviews = [self._review(1, "they charged me after the free trial converted and refused to refund"),
                   self._review(5, "they charged me after the free trial converted"),
                   self._review(2, "they charged me after the free trial converted and refused to refund")]
        n = _absorb_reviews(classes, reviews, "Calm")
        self.assertEqual(n, 2)
        self.assertEqual(classes["sub_opaque"]["count"], 2)
        self.assertEqual(classes["sub_opaque"]["apps"], {"Calm"})

    def test_second_pass_merges_and_withdraws_failure(self):
        cat = {"key": "meditation", "name_zh": "冥想"}
        classes = _new_classes()
        cat_stats = {"meditation": {
            "per_app": {"Calm": {"fetched": 0, "kept_1_3_star": 0, "id": "571800810", "cc": "us"}},
            "classes": classes, "total_fetched": 0, "total_kept": 0,
            "failed_apps": [("571800810", "us", "Calm")]}}
        FAILURES.append("reviews empty: us id=571800810 page1")
        reviews = [self._review(1, "they charged me after the free trial converted and refused to refund")]
        with mock.patch("painscout.fetch_reviews", return_value=reviews) as fr, \
                mock.patch("painscout.time.sleep"):
            recovered = reprobe_failed_apps(cat_stats, [cat], pages=1)
        self.assertEqual(len(recovered), 1)
        self.assertEqual(recovered[0]["fetched"], 1)
        self.assertEqual(recovered[0]["kept"], 1)
        self.assertEqual(cat_stats["meditation"]["total_fetched"], 1)
        self.assertEqual(cat_stats["meditation"]["failed_apps"], [])
        self.assertNotIn("reviews empty: us id=571800810 page1", FAILURES)
        fr.assert_called_once_with("571800810", "us", 1, prefer_fallback=True)

    def test_second_pass_no_failed_apps_does_nothing(self):
        cat_stats = {"meditation": {"failed_apps": []}}
        with mock.patch("painscout.fetch_reviews") as fr, \
                mock.patch("painscout.time.sleep") as sl:
            recovered = reprobe_failed_apps(cat_stats, [{"key": "meditation"}], pages=1)
        self.assertEqual(recovered, [])
        fr.assert_not_called()
        sl.assert_not_called()

    def test_second_pass_gap_is_45s(self):
        self.assertEqual(SECOND_PASS_GAP_S, 45)

    def test_repeated_empty_probe_lists_failure_once(self):
        # Pass 1 + second pass both hitting an empty shell must not
        # duplicate the failure entry (live run 2026-12-07 listed 15
        # entries for 7 apps before this guard).
        with mock.patch("painscout.fetch_json", return_value=_EMPTY_SHELL), \
                mock.patch("painscout.time.sleep"):
            fetch_reviews("493145008", "us", pages=1)
            fetch_reviews("493145008", "us", pages=1, prefer_fallback=True)
        self.assertEqual(FAILURES, ["reviews empty: us id=493145008 page1"])
