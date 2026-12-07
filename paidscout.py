#!/usr/bin/env python3
"""
PaidScout — App Store paid & offline app research engine for indie developers.

What it does (the chart-monitoring layer of what Qimai / Sensor Tower do,
using only Apple's official free feeds):
  - crawls App Store charts on a schedule (country x chart x genre), from TWO
    official Apple feeds that frequently disagree — and never merges their ranks
  - batch-looks-up metadata (price / rating / rating count / version / dates)
  - stores everything in SQLite, so every run diffs against history:
    rank movement, new entries, rating-count delta (= download-velocity proxy),
    price changes, version updates
  - tracks keyword search positions for a watchlist (ASO signal)
  - probes the recent-reviews feed of watchlist apps (review velocity),
    flagging probes that go silent for >= 7 days
  - reports fixed 3/7/30-day velocity windows (never a hand-computed window)
    and flags rank-vs-velocity divergence (e.g. rank down 22 but +60/day)
  - applies offline / big-company heuristics as a first-pass filter

What it deliberately does NOT do: fabricate download or revenue estimates.
Those numbers at the big platforms are panel-calibrated models — directional
at the top of the charts, unreliable in the long tail. PaidScout reports the
verifiable signals themselves.

Stdlib only, no API key. Usage:
  python3 paidscout.py [--quick] [--date YYYY-MM-DD] [--config config.json]
Data lands in ./data/monitor.db, reports in ./reports/ (both relative to the
current working directory).
"""
import argparse, json, os, sqlite3, sys, time, traceback, urllib.parse, urllib.request
from datetime import date as date_cls

VERSION = "0.3.0"

# Review-feed empty shells (diagnosed 2026-12-07, first fixed in
# painscout.py, now applied to the daily watchlist probe — same feed,
# same failure): Apple's customerreviews RSS returns an entry-less shell
# (HTTP 200, valid JSON, no entries) per (app, storefront, UA class,
# time) — the same URL+UA flips full/empty within ~10 minutes, and a
# browser UA sometimes returns a full feed where the script UA gets a
# shell. Not a ban (no 403/429). The fallback UA is the one a real
# browser sends; it is only tried after the honest PaidScout identifier
# gets an empty shell. Primary stays the honest identifier on every
# first attempt.
REVIEW_UA_PRIMARY = "PaidScout/" + VERSION + " (+https://github.com/Qson8/paidscout)"
REVIEW_UA_FALLBACK = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/120.0 Safari/537.36")

DEFAULT_CONFIG = {
    "countries": ["us", "cn"],
    "genres": {"6014": "Games", "6002": "Utilities", "6007": "Productivity",
               "6017": "Education", "6027": "Graphics&Design", "6008": "Photo&Video"},
    "chart_limit": 50,
    "big_companies": ["mojang", "warner", "tencent", "netease", "microsoft",
                      "google", "apple", "meta", "bytedance", "alibaba", "baidu",
                      "electronic arts", "ubisoft", "gameloft", "king", "supercell",
                      "disney", "nickelodeon", "zhejiang royalflush", "travelsky",
                      "samsung", "amazon", "spotify", "x.d. network", "east2west",
                      "bandai namco", "rovio", "rockstar", "sega", "nintendo",
                      "capcom", "square enix", "konami", "505 games", "ustwo",
                      "ironhide", "ninja kiwi", "shanghai hode", "playdigious",
                      "devolver", "annapurna", "raw fury", "xinghan", "xd inc",
                      "openai", "anthropic", "tiktok", "snap", "roblox", "scopely",
                      "dream games", "microfun", "linkedin", "alipay", "iqiyi",
                      "bilibili", "kugou", "peacock", "cbs", "warnermedia",
                      "crunchyroll", "life360", "douyin", "lianmeng", "mihoyo",
                      "perfect world", "netease games", "ant group"],
    "offline_positive": ["offline", "no wifi", "no internet", "no wi-fi",
                         "single player", "single-player", "no ads", "no account",
                         "no sign-up", "no signup", "works without internet",
                         "airplane mode", "play anywhere", "pass and play",
                         "无需联网", "离线", "单机", "单人", "本地对战",
                         "无广告", "无需网络", "本地"],
    "offline_negative": ["online multiplayer", "multiplayer online",
                         "requires internet", "internet connection required",
                         "live streaming", "social network", "联网对战", "在线对战",
                         "直播", "服务器", "账号登录", "实时行情"],
    # watchlist entries: [app_id, country, label] — same app may appear per country
    "watchlist": [
        ["6803329435", "us", "Chromagraph Camera"],
        ["373493387", "us", "AnkiMobile Flashcards"],
        ["916366645", "us", "Procreate Pocket"],
        ["625334537", "us", "Geometry Dash"],
        ["479516143", "us", "Minecraft"],
        ["6741474933", "cn", "Berry胶片相机"],
        ["1439723850", "cn", "时间规划局"],
        ["1164801111", "cn", "AutoSleep"],
        ["1578203914", "cn", "电子宠物机"],
        ["6743614900", "cn", "像素蛋糕 PixCake"],
    ],
    "keywords": {
        "us": ["film camera", "meditation", "sleep tracker", "flashcards",
               "countdown timer", "photo editor", "white noise"],
        "cn": ["胶片相机", "冥想", "背单词", "倒计时", "睡眠监测", "白噪音"],
    },
}

FAILURES = []

def fetch_json(url, retries=3, timeout=25, headers=None):
    hdrs = dict(headers) if headers else {"User-Agent": REVIEW_UA_PRIMARY}
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            if attempt == retries - 1:
                FAILURES.append(f"{url[:110]} -> {e}")
                return None
            if e.code == 429:
                # Rate-limited: honour Retry-After, back off much longer.
                wait = e.headers.get("Retry-After") if e.headers else None
                wait_s = min(float(wait), 120) if wait and str(wait).isdigit() else 20 * (attempt + 1)
                time.sleep(wait_s)
            else:
                time.sleep(2 * (attempt + 1) + 1)
        except Exception as e:
            if attempt == retries - 1:
                FAILURES.append(f"{url[:110]} -> {e}")
                return None
            time.sleep(2 * (attempt + 1) + 1)
    return None


def _reviews_shell(data):
    """True when a reviews-RSS payload carries no review entries at all
    (entry-less shell: HTTP 200, valid JSON, feed without entries)."""
    if not data:
        return True
    entries = (data.get("feed") or {}).get("entry") or []
    return not any("im:rating" in e for e in entries)


def _fetch_probe_page(app_id, cc, headers):
    url = (f"https://itunes.apple.com/{cc}/rss/customerreviews/id={app_id}"
           "/sortBy=mostRecent/json")
    return fetch_json(url, headers=headers)


def fetch_review_probe(app_id, cc, label, prefer_fallback=False):
    """Page-1 recent-review probe for one watchlist app.
    Returns (count, latest_review_date) or (None, "") on failure — NULL
    is a failed fetch, never a zero.

    Escalation (same diagnosis as painscout.py, 2026-12-07): page 1
    retries spaced (4s, 8s) and then with the fallback UA class before
    the probe is recorded as failed. prefer_fallback=True (second pass)
    tries the fallback UA first with no long waits — the gap already
    happened between passes. A still-empty feed lists its failure once.
    """
    ua_order = ([{"User-Agent": REVIEW_UA_FALLBACK}, {"User-Agent": REVIEW_UA_PRIMARY}]
                if prefer_fallback else
                [{"User-Agent": REVIEW_UA_PRIMARY}, {"User-Agent": REVIEW_UA_FALLBACK}])
    attempts = ([(0, ua_order[0]), (0, ua_order[1])] if prefer_fallback else
                [(0, ua_order[0]), (4, ua_order[0]), (8, ua_order[1])])
    data = None
    for wait, headers in attempts:
        if wait:
            time.sleep(wait)
        data = _fetch_probe_page(app_id, cc, headers) or data
        if not _reviews_shell(data):
            break
    n, latest = None, ""
    if data and data.get("feed", {}).get("entry"):
        entries = [e for e in data["feed"]["entry"] if "im:rating" in e]
        if entries:
            n = len(entries)
            dates = [e.get("updated", {}).get("label", "") for e in entries]
            latest = max(dates) if dates else ""
    if n is None:
        entry = f"review probe empty: {label} ({cc}) id={app_id}"
        if entry not in FAILURES:
            FAILURES.append(entry)
    time.sleep(0.4)
    return n, latest


# Gap before the second pass (2026-12-07 diagnosis): the reviews feed
# flips full/empty on a minutes timescale, so a re-probe a minute later
# can recover apps the first pass lost. 45s keeps the daily run short.
SECOND_PASS_GAP_S = 45


def reprobe_failed_probes(conn, today, failed):
    """Second pass over watchlist apps whose first probe came back empty:
    after a gap, re-fetch each once with the fallback UA first and write
    any recovered probe into the same review_probe row. Returns recovery
    records {app, cc, n, latest}; a matching failure entry is withdrawn
    on recovery, so the report never claims a failure for an app that
    delivered."""
    recovered = []
    if not failed:
        return recovered
    time.sleep(SECOND_PASS_GAP_S)
    for app_id, cc, label in failed:
        n, latest = fetch_review_probe(app_id, cc, label, prefer_fallback=True)
        if n is None:
            continue
        conn.execute("INSERT OR REPLACE INTO review_probe VALUES (?,?,?,?,?)",
                     (today, cc, app_id, n, latest))
        entry = f"review probe empty: {label} ({cc}) id={app_id}"
        if entry in FAILURES:
            FAILURES.remove(entry)
        recovered.append({"app": label, "cc": cc, "n": n, "latest": latest})
    return recovered


def db_connect(db_path):
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS chart_rank(
      run_date TEXT, source TEXT, country TEXT, chart TEXT, genre INTEGER,
      app_id TEXT, rank INTEGER, PRIMARY KEY(run_date,source,country,chart,genre,app_id));
    CREATE TABLE IF NOT EXISTS app_meta(
      run_date TEXT, country TEXT, app_id TEXT, name TEXT, seller TEXT,
      price REAL, currency TEXT, rating REAL, rating_count INTEGER,
      version TEXT, release_date TEXT, version_date TEXT, genre TEXT,
      offline_class TEXT, PRIMARY KEY(run_date,country,app_id));
    CREATE TABLE IF NOT EXISTS keyword_rank(
      run_date TEXT, country TEXT, keyword TEXT, app_id TEXT, rank INTEGER,
      PRIMARY KEY(run_date,country,keyword,app_id));
    CREATE TABLE IF NOT EXISTS review_probe(
      run_date TEXT, country TEXT, app_id TEXT, page1_reviews INTEGER, latest_review_date TEXT,
      PRIMARY KEY(run_date,country,app_id));
    """)
    return conn

def legacy_chart(cc, collection, limit, genre=None):
    g = f"/genre={genre}" if genre else ""
    url = f"https://itunes.apple.com/{cc}/rss/{collection}/limit={limit}{g}/json"
    data = fetch_json(url)
    out = []
    if data and data.get("feed", {}).get("entry"):
        for i, e in enumerate(data["feed"]["entry"], 1):
            try:
                out.append((e["id"]["attributes"]["im:id"], i,
                            float(e["im:price"]["attributes"]["amount"]),
                            e["im:name"]["label"],
                            e["category"]["attributes"]["label"],
                            e.get("summary", {}).get("label", "")))
            except Exception:
                continue
    return out

def marketing_chart(cc, chart, limit):
    """MarketingTools discovery feed with degraded fallback (2026-12-07):
    full limit first, then a smaller limit (20). Returns (rows, note)
    where note describes the fallback taken ('' when the full fetch
    worked). A total failure returns ([], 'failed') and is recorded in
    FAILURES — the legacy chart is the primary source, so a MarketingTools
    outage never affects the daily report."""
    for attempt_limit in (limit, 20):
        url = f"https://rss.marketingtools.apple.com/api/v2/{cc}/apps/{chart}/{attempt_limit}/apps.json"
        data = fetch_json(url, retries=2)
        if data and data.get("feed", {}).get("results"):
            out = []
            for i, r in enumerate(data["feed"]["results"], 1):
                out.append((str(r["id"]), i))
            note = "" if attempt_limit == limit else f"degraded to limit={attempt_limit}"
            return out, note
    FAILURES.append(f"marketing {cc} {chart}: feed failed at limit={limit} and limit=20 (legacy chart unaffected)")
    return [], "failed"

def lookup_batch(cc, ids):
    out = {}
    ids = list(ids)
    for k in range(0, len(ids), 80):
        chunk = ids[k:k + 80]
        url = "https://itunes.apple.com/lookup?id=" + ",".join(chunk) + f"&country={cc}"
        data = fetch_json(url)
        if data:
            for r in data.get("results", []):
                out[str(r["trackId"])] = r
        time.sleep(0.5)
    return out

def classify_offline(text, pos_words, neg_words):
    t = (text or "").lower()
    pos = sum(1 for w in pos_words if w in t)
    neg = sum(1 for w in neg_words if w in t)
    if neg >= 2 and pos == 0:
        return "online-leaning"
    if pos >= 2 and neg == 0:
        return "offline"
    if pos >= 1:
        return "offline-leaning"
    return "unknown"

def is_big(seller, big_list):
    s = (seller or "").lower()
    return any(b in s for b in big_list)

def fmt_delta(delta):
    """Format a rating-count delta. Negative deltas normally mean the count
    reset when a new version shipped — never render them as '+-123'."""
    if delta is None:
        return "—"
    if delta < 0:
        return f"{delta} (version reset?)"
    return f"+{delta}"

def free_earners(grossing, free, meta_cc):
    """Apps that are free to download (price 0) yet sit on the top-grossing
    chart — they monetise via IAP / subscriptions / credits, a model the
    paid-download charts cannot see at all. `grossing` and `free` map
    app_id -> rank; `meta_cc` maps app_id -> lookup record. Returns rows
    sorted by grossing rank. Presence on the grossing chart proves earning;
    it says nothing about amounts, and these rows are never merged into
    the paid rankings."""
    out = []
    for app_id, grank in grossing.items():
        m = meta_cc.get(app_id)
        if not m or m.get("price") != 0:
            continue
        out.append({
            "app_id": app_id, "grank": grank, "frank": free.get(app_id),
            "name": m.get("trackName") or app_id, "seller": m.get("sellerName") or "?",
            "rating": m.get("averageUserRating"), "rcount": m.get("userRatingCount"),
            "genre": m.get("primaryGenreName") or "?",
            "desc": (m.get("description") or "")})
    out.sort(key=lambda r: r["grank"])
    return out

# Fixed trend windows (2026-12-07): the engine reports exactly these three
# per-day velocities, each labelled with its real span; the daily report
# quotes them verbatim instead of hand-computing its own window — a 3-day
# hand trend once disagreed with the engine's figure for Pulsie
# (2026-12-07 daily: 3d +7.7/d vs engine +9.2/d). A window is reported
# only when the history actually supports it.
TREND_WINDOWS = (3, 7, 30)


def _window_velocity(rows, window):
    """Per-day rating velocity over one fixed window, or None when the
    history does not support it. rows: [(date, rating_count)], newest
    first. The baseline is the newest observation at or before
    (newest - window); the real span is reported alongside, so a sparse
    history never yields a fake '3d' figure."""
    from datetime import date as _d, timedelta as _td
    if len(rows) < 2:
        return None
    d_new, rc_new = rows[0]
    d_new_dt = _d.fromisoformat(d_new)
    span_total = (d_new_dt - _d.fromisoformat(rows[-1][0])).days
    if span_total < window:
        return None
    target = d_new_dt - _td(days=window)
    for d, rc in rows:
        if _d.fromisoformat(d) <= target:
            span = (d_new_dt - _d.fromisoformat(d)).days
            if span >= 2:
                return ((rc_new - rc) / span, span)
            return None
    return None


def window_trends(rows, windows=TREND_WINDOWS):
    """{window: (per_day, span) or None} for every fixed window."""
    return {w: _window_velocity(rows, w) for w in windows}


def window_trend(rows, windows=TREND_WINDOWS):
    """Windowed rating velocity from observations [(date, rating_count)],
    newest first, all strictly before today. Picks the longest window the
    history actually supports and reports the real span alongside — a 12-day
    history yields a (12d) figure, never a fake '30d' one. Falls back to
    the full available span when no fixed window is supported. No backfill
    exists: Apple's free feeds are snapshots, so windows fill in only as
    daily runs accumulate."""
    from datetime import date as _d, timedelta as _td
    if len(rows) < 2:
        return None
    d_new, rc_new = rows[0]
    d_new_dt = _d.fromisoformat(d_new)
    span_total = (d_new_dt - _d.fromisoformat(rows[-1][0])).days
    if span_total < 2:
        return None
    for w in sorted(windows, reverse=True):
        r = _window_velocity(rows, w)
        if r is not None:
            return r
    d_old, rc_old = rows[-1]
    return ((rc_new - rc_old) / span_total, span_total)


def divergence_flag(drank, per_day, noise):
    """Rank-vs-velocity divergence (2026-12-07): the chart rank and the
    rating-count velocity point in opposite directions with material size
    — e.g. Super C80 fell 22 ranks while gaining +60/day. Usually a
    rating-prompt pulse after a version update, not sustained sales.
    Fires only on moves >= 8 ranks; small moves are chart noise.
    drank: previous rank minus current rank (+ = climbed)."""
    if drank is None or noise or per_day is None:
        return ""
    if drank <= -8 and per_day >= 10:
        return "DIVERGE rank down but ratings up"
    if drank >= 8 and per_day < 5:
        return "DIVERGE rank up but ratings flat"
    return ""


# Review-probe silence threshold (2026-12-07): a probe whose newest seen
# review is this many days old is flagged SILENT in the report — e.g.
# PixCake's probe sat on 2026-11-25 for 12 days without anyone noticing.
PROBE_STALE_DAYS = 7


def is_noise_delta(rcount, delta, interval_days):
    """Small-base apps: tiny deltas are rating-prompt noise, not signal."""
    return (rcount is not None and delta is not None
            and rcount < 1000 and abs(delta) / (interval_days or 1) < 5)


def baseline_per_day(rows, min_deltas=3, max_days=30):
    """Per-app baseline velocity: the median daily rating-count delta
    over recent history (up to max_days), robust to single-day spikes.
    Negative deltas are version resets, not velocity — excluded. Returns
    (per_day, span_days) or None when fewer than min_deltas daily deltas
    exist. No backfill: only stored runs count."""
    from datetime import date as _d
    if len(rows) < 2:
        return None
    deltas = []
    last_idx = 0
    for i, ((d1, rc1), (d2, rc2)) in enumerate(zip(rows, rows[1:])):
        span = (_d.fromisoformat(d1) - _d.fromisoformat(d2)).days
        if span < 1 or rc1 is None or rc2 is None:
            continue
        dv = (rc1 - rc2) / span
        if dv < 0:
            continue  # version reset, not velocity
        deltas.append(dv)
        last_idx = i + 1
        if len(deltas) >= max_days:
            break
    if len(deltas) < min_deltas:
        return None
    deltas.sort()
    n = len(deltas)
    med = deltas[n // 2] if n % 2 == 1 else (deltas[n // 2 - 1] + deltas[n // 2]) / 2
    span_days = (_d.fromisoformat(rows[0][0]) - _d.fromisoformat(rows[last_idx][0])).days
    return (med, span_days)


def baseline_deviation(per_day, baseline, delta):
    """Today's velocity vs the app's own baseline (median daily delta).
    SPIKE: today >= max(10/d, 2x baseline) with baseline >= 3/d.
    FADE: baseline >= 5/d and today <= half the baseline.
    Negative deltas (version resets) never trigger FADE — the reset
    annotation covers them."""
    if per_day is None or baseline is None or delta is None or delta < 0:
        return ""
    if baseline >= 3 and per_day >= max(10.0, 2 * baseline):
        return "SPIKE"
    if baseline >= 5 and per_day <= 0.5 * baseline:
        return "FADE"
    return ""


def probe_status(conn, today, cc, app_id, stale_days=PROBE_STALE_DAYS):
    """Review-probe silence state for one watchlist app.
    Returns (state, detail) with state in {'ok', 'stale', 'failed',
    'failed_streak', 'no_history'}. NULL is always a failed probe, never
    a zero — a streak of NULLs is reported as such. 'stale' fires when
    the newest review the probe has ever seen is >= stale_days old."""
    from datetime import date as _d
    rows = conn.execute(
        "SELECT run_date, page1_reviews, latest_review_date FROM review_probe "
        "WHERE country=? AND app_id=? AND run_date<=? ORDER BY run_date DESC LIMIT 30",
        (cc, app_id, today)).fetchall()
    if not rows:
        return ("no_history", "no probe history")
    today_row = rows[0] if rows[0][0] == today else None
    if today_row is not None and today_row[1] is None:
        streak = 0
        for r in rows:
            if r[1] is None:
                streak += 1
            else:
                break
        if streak > 1:
            return ("failed_streak", f"probe failed {streak} runs in a row (feed returned nothing — not a zero)")
        return ("failed", "probe failed this run (feed returned nothing — not a zero)")
    latest = None
    for r in rows:
        if r[2]:
            latest = r[2][:10]
            break
    if not latest:
        return ("failed", "probe returned reviews but no dated review seen")
    days = (_d.fromisoformat(today) - _d.fromisoformat(latest)).days
    if days >= stale_days:
        return ("stale", f"no new review for {days}d (latest {latest})")
    return ("ok", f"newest review {days}d ago ({latest})")

def previous_run_date(conn, today):
    row = conn.execute("SELECT MAX(run_date) FROM chart_rank WHERE run_date < ?", (today,)).fetchone()
    return row[0] if row else None

def main():
    ap = argparse.ArgumentParser(description="PaidScout — App Store paid/offline research engine")
    ap.add_argument("--quick", action="store_true", help="overall charts only; skip genres, keywords, reviews")
    ap.add_argument("--date", default=date_cls.today().isoformat())
    ap.add_argument("--config", default=None, help="path to config JSON (defaults: built-in)")
    ap.add_argument("--data-dir", default="data")
    ap.add_argument("--report-dir", default="reports")
    ap.add_argument("--version", action="version", version=f"PaidScout {VERSION}")
    args = ap.parse_args()

    cfg = dict(DEFAULT_CONFIG)
    if args.config:
        with open(args.config, encoding="utf-8") as f:
            cfg.update(json.load(f))
    countries = cfg["countries"]
    genres = {int(k): v for k, v in cfg["genres"].items()}
    limit = int(cfg["chart_limit"])
    watchlist = [tuple(w) for w in cfg["watchlist"]]
    keywords = cfg["keywords"]
    today = args.date

    conn = db_connect(os.path.join(args.data_dir, "monitor.db"))
    prev = previous_run_date(conn, today)
    all_ids = {cc: set() for cc in countries}
    legacy_paid, disagreements = {}, {}
    marketing_notes = {}
    grossing_maps, free_maps = {}, {}
    chart_rows = []

    # Phase 1: fetch everything into memory first. Nothing is written to the
    # database until the completeness gate below passes — a half-fetched day
    # must never become tomorrow's baseline.
    for cc in countries:
        lp = legacy_chart(cc, "toppaidapplications", limit)
        legacy_paid[cc] = lp
        for app_id, rank, *_rest in lp:
            chart_rows.append((today, "legacy", cc, "toppaid", 0, app_id, rank))
            all_ids[cc].add(app_id)
        grossing_maps[cc] = {}
        for app_id, rank, *_rest in legacy_chart(cc, "topgrossingapplications", limit):
            chart_rows.append((today, "legacy", cc, "topgrossing", 0, app_id, rank))
            grossing_maps[cc][app_id] = rank
            all_ids[cc].add(app_id)
        free_maps[cc] = {}
        for app_id, rank, *_rest in legacy_chart(cc, "topfreeapplications", limit):
            chart_rows.append((today, "legacy", cc, "topfree", 0, app_id, rank))
            free_maps[cc][app_id] = rank
        mp_rows, mp_note = marketing_chart(cc, "top-paid", limit)
        if mp_note:
            marketing_notes[cc] = mp_note
        mp = dict(mp_rows)
        for app_id, rank in mp.items():
            chart_rows.append((today, "marketing", cc, "toppaid", 0, app_id, rank))
            all_ids[cc].add(app_id)
        if lp and mp:
            legacy_ids = {a for a, *_ in lp}
            disagreements[cc] = (
                f"{cc}: marketing-only in top{limit}: {len(set(mp) - legacy_ids)} apps; "
                f"legacy-only: {len(legacy_ids - set(mp))} apps (two official feeds disagree — ranks never merged)")
        if not args.quick:
            for gid in genres:
                for app_id, rank, *_rest in legacy_chart(cc, "toppaidapplications", limit, gid):
                    chart_rows.append((today, "legacy", cc, "toppaid", gid, app_id, rank))
                    all_ids[cc].add(app_id)

    # Completeness gate: each storefront's primary paid chart must be
    # substantially complete, otherwise abort the whole run (exit 2) and
    # write nothing.
    gate_min = max(20, int(limit * 0.8))
    bad = [f"{cc}: legacy top-paid returned {len(legacy_paid[cc])} rows (< {gate_min})"
           for cc in countries if len(legacy_paid[cc]) < gate_min]
    if bad:
        print(json.dumps({"date": today, "error": "completeness gate failed", "detail": bad,
                          "failures": FAILURES}, ensure_ascii=False, indent=1))
        sys.exit(2)
    conn.executemany("INSERT OR REPLACE INTO chart_rank VALUES (?,?,?,?,?,?,?)", chart_rows)
    conn.commit()

    meta = {}
    for cc in countries:
        summaries = {a: s for a, r, p, n, g, s in legacy_paid[cc]}
        got = lookup_batch(cc, all_ids[cc])
        meta[cc] = got
        for app_id, r in got.items():
            off = classify_offline((r.get("description", "") or "") + " " + summaries.get(app_id, ""),
                                   cfg["offline_positive"], cfg["offline_negative"])
            conn.execute("INSERT OR REPLACE INTO app_meta VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (today, cc, app_id, r.get("trackName"), r.get("sellerName"),
                          r.get("price"), r.get("currency"), r.get("averageUserRating"),
                          r.get("userRatingCount"), r.get("version"), r.get("releaseDate"),
                          r.get("currentVersionReleaseDate"), r.get("primaryGenreName"), off))
        conn.commit()

    kw_hits = []
    probe_recovered = []
    if not args.quick:
        watch_pairs = {(a, c) for a, c, _l in watchlist}
        for cc, kws in keywords.items():
            if cc not in countries:
                continue
            for kw in kws:
                url = "https://itunes.apple.com/search?term=" + urllib.parse.quote(kw) + \
                      f"&country={cc}&entity=software&limit=50"
                data = fetch_json(url)
                if not data:
                    continue
                for i, r in enumerate(data.get("results", []), 1):
                    aid = str(r["trackId"])
                    if (aid, cc) in watch_pairs or i <= 3:
                        conn.execute("INSERT OR REPLACE INTO keyword_rank VALUES (?,?,?,?,?)",
                                     (today, cc, kw, aid, i))
                        if (aid, cc) in watch_pairs:
                            kw_hits.append(f"{cc} '{kw}': {r.get('trackName')} at #{i}")
                # Apple's published guidance for the Search API is ~20
                # calls/minute — stay safely under it.
                time.sleep(3.2)
        failed_probes = []
        for app_id, cc, label in watchlist:
            # NULL means "probe failed / feed returned nothing" — it must stay
            # distinguishable from a true zero, or the time series is poisoned.
            n, latest = fetch_review_probe(app_id, cc, label)
            if n is None:
                failed_probes.append((app_id, cc, label))
            conn.execute("INSERT OR REPLACE INTO review_probe VALUES (?,?,?,?,?)",
                         (today, cc, app_id, n, latest))
        probe_recovered = reprobe_failed_probes(conn, today, failed_probes)
        conn.commit()

    def prev_meta(cc, app_id):
        if not prev:
            return None
        return conn.execute("SELECT rating_count, price, version FROM app_meta WHERE run_date=? AND country=? AND app_id=?",
                            (prev, cc, app_id)).fetchone()

    def prev_rank(cc, app_id):
        if not prev:
            return None
        row = conn.execute("SELECT rank FROM chart_rank WHERE run_date=? AND source='legacy' AND country=? AND chart='toppaid' AND genre=0 AND app_id=?",
                           (prev, cc, app_id)).fetchone()
        return row[0] if row else None

    from datetime import datetime as _dt
    interval_days = None
    if prev:
        interval_days = max(1, (_dt.fromisoformat(today) - _dt.fromisoformat(prev)).days)

    def per_day(delta):
        if delta is None or not interval_days:
            return "—"
        v = delta / interval_days
        s = f"{v:+.1f}/d"
        return s

    def is_noise(rcount, delta):
        return is_noise_delta(rcount, delta, interval_days)

    _hist_cache = {}
    def history_rows(cc, app_id):
        key = (cc, app_id)
        if key not in _hist_cache:
            _hist_cache[key] = conn.execute(
                "SELECT run_date, rating_count FROM app_meta WHERE country=? AND app_id=? AND run_date<? "
                "AND rating_count IS NOT NULL ORDER BY run_date DESC LIMIT 100", (cc, app_id, today)).fetchall()
        return _hist_cache[key]

    def trend(cc, app_id):
        t = window_trends(history_rows(cc, app_id))
        parts = []
        for w in TREND_WINDOWS:
            v = t[w]
            if v is None:
                parts.append(f"{w}d —")
            elif v[1] != w:
                parts.append(f"{w}d {v[0]:+.1f} ({v[1]}d)")
            else:
                parts.append(f"{w}d {v[0]:+.1f}")
        return " · ".join(parts)

    def grossing_days(cc, app_id):
        row = conn.execute(
            "SELECT COUNT(DISTINCT run_date) FROM chart_rank WHERE source='legacy' AND chart='topgrossing' "
            "AND genre=0 AND country=? AND app_id=? AND run_date<=? AND run_date>=date(?, '-90 days')",
            (cc, app_id, today, today)).fetchone()
        return row[0] if row else 0

    os.makedirs(args.report_dir, exist_ok=True)
    lines = [f"# PaidScout Report — {today}",
             f"Previous run baseline: {prev or 'none (first run)'}"
             + (f" (interval: {interval_days} day(s); deltas also shown per-day)" if interval_days and interval_days > 1 else ""),
             "Sources: Apple legacy RSS charts + MarketingTools RSS + Lookup + Search + Reviews feeds (all official, free).",
             ""]
    for note in disagreements.values():
        lines.append(f"- CROSS-SOURCE: {note}")
    for cc, note in marketing_notes.items():
        lines.append(f"- MARKETING: {cc} top-paid {note} (legacy chart unaffected)")
    if FAILURES:
        lines.append(f"- FETCH FAILURES ({len(FAILURES)}): " + " | ".join(FAILURES))
    lines.append("")
    counts = {}
    highlights = {"new": [], "climb": [], "gain": [], "divergent": [], "spike": [], "fade": []}
    for cc in countries:
        lines.append(f"## {cc.upper()} — Top Paid (legacy chart)")
        lines.append("| # | App | Seller | Price | Rating (count) | Δratings | Δ/day | Trend 3d / 7d / 30d | Rank Δ | Price/Ver Δ | Offline | Indie? |")
        lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
        counts[cc] = len(legacy_paid[cc])
        for app_id, rank, price, name, genre_name, summary in legacy_paid[cc][:limit]:
            m = meta[cc].get(app_id, {})
            off = classify_offline((m.get("description", "") or "") + " " + summary,
                                   cfg["offline_positive"], cfg["offline_negative"])
            seller = m.get("sellerName", "")
            rcount = m.get("userRatingCount")
            app_name = m.get("trackName", name)
            pm = prev_meta(cc, app_id)
            delta = (rcount - pm[0]) if pm and rcount is not None and pm[0] is not None else None
            dr = fmt_delta(delta)
            pd = per_day(delta)
            if is_noise(rcount, delta):
                pd += " (noise)"
            pr = prev_rank(cc, app_id)
            drank_int = (pr - rank) if pr else None
            drank = f"{drank_int:+d}" if drank_int is not None else ("NEW" if prev else "—")
            pd_val = (delta / interval_days) if delta is not None and interval_days else None
            div = divergence_flag(drank_int, pd_val, is_noise(rcount, delta))
            if div:
                drank += f" ({div})"
                highlights["divergent"].append(f"{cc.upper()} {app_name}: rank {pr}→{rank} but {pd}")
            pv = "—"
            if pm:
                bits = []
                if pm[1] is not None and m.get("price") is not None and pm[1] != m.get("price"):
                    bits.append(f"price {pm[1]}→{m.get('price')}")
                if pm[2] and m.get("version") and pm[2] != m.get("version"):
                    bits.append(f"v{pm[2]}→{m.get('version')}")
                pv = "; ".join(bits) if bits else "—"
            if prev:
                if not pr:
                    highlights["new"].append(f"{cc.upper()} #{rank} {app_name}")
                elif pr - rank >= 8:
                    highlights["climb"].append((pr - rank, f"{cc.upper()} {app_name}: #{pr}→#{rank}"))
                if delta is not None and delta > 0 and not is_noise(rcount, delta):
                    highlights["gain"].append((delta / (interval_days or 1), f"{cc.upper()} {app_name}: {fmt_delta(delta)} ratings ({pd})"))
                base = baseline_per_day(history_rows(cc, app_id))
                dev = baseline_deviation(pd_val, base[0] if base else None, delta)
                if dev == "SPIKE":
                    highlights["spike"].append(f"{cc.upper()} {app_name}: {pd} vs baseline {base[0]:+.1f}/d")
                elif dev == "FADE":
                    highlights["fade"].append(f"{cc.upper()} {app_name}: {pd} vs baseline {base[0]:+.1f}/d")
            lines.append(f"| {rank} | {app_name} | {seller or '?'} | {m.get('price', price)} | "
                         f"{m.get('averageUserRating') or '?'} ({rcount if rcount is not None else '?'}) | {dr} | {pd} | {trend(cc, app_id)} | {drank} | {pv} | {off} | "
                         f"{'big-co' if is_big(seller, cfg['big_companies']) else 'indie?'} |")
        lines.append("")
    lines.append("## Free-but-earning (free download, on the grossing chart)")
    lines.append("Free apps that still rank on the top-grossing chart: they charge nothing "
                 "upfront and monetise via in-app purchases, subscriptions or credits — a "
                 "model the paid charts above cannot see. Grossing presence proves earning, "
                 "never amounts. Read this section as category-demand evidence and watchlist "
                 "material, not as paid-download candidates; ranks are never merged with the "
                 "paid tables. 'Days on grossing' counts distinct days in the stored history "
                 "(capped at 90) — it grows as daily runs accumulate. Note that on most days "
                 "this is nearly the whole grossing chart: upfront-paid apps have essentially "
                 "exited the grossing top-50, so the indie-relevant reading is in the non-big-co "
                 "rows and in persistence over time, not in any single day's rank.")
    for cc in countries:
        earners = free_earners(grossing_maps.get(cc, {}), free_maps.get(cc, {}), meta.get(cc, {}))
        lines.append(f"### {cc.upper()} — {len(earners)} free apps on the grossing top-{limit}")
        if earners:
            lines.append("| Grossing # | App | Seller | Rating (count) | Free chart # | Days on grossing (≤90d) | Genre | Offline | Indie? |")
            lines.append("|---|---|---|---|---|---|---|---|---|")
            for e in earners[:20]:
                off = classify_offline(e["desc"], cfg["offline_positive"], cfg["offline_negative"])
                lines.append(f"| {e['grank']} | {e['name']} | {e['seller']} | "
                             f"{e['rating'] or '?'} ({e['rcount'] if e['rcount'] is not None else '?'}) | "
                             f"{e['frank'] or '—'} | {grossing_days(cc, e['app_id'])} | {e['genre']} | {off} | "
                             f"{'big-co' if is_big(e['seller'], cfg['big_companies']) else 'indie?'} |")
        lines.append("")
    # Watchlist baselines (computed before Highlights renders, displayed
    # after the probe section): each watchlist app's own median daily
    # rating delta, so a spike/fade is judged against the app itself.
    watch_baselines = []
    if prev:
        for app_id, cc, label in watchlist:
            base = baseline_per_day(history_rows(cc, app_id))
            trow = conn.execute("SELECT rating_count FROM app_meta WHERE run_date=? AND country=? AND app_id=?",
                                (today, cc, app_id)).fetchone()
            prow = conn.execute("SELECT rating_count FROM app_meta WHERE run_date=? AND country=? AND app_id=?",
                                (prev, cc, app_id)).fetchone()
            pdv, delta_w = None, None
            if trow and prow and trow[0] is not None and prow[0] is not None:
                delta_w = trow[0] - prow[0]
                pdv = delta_w / (interval_days or 1)
            dev = baseline_deviation(pdv, base[0] if base else None, delta_w)
            if dev == "SPIKE":
                highlights["spike"].append(f"{cc.upper()} {label} (watchlist): {pdv:+.1f}/d vs baseline {base[0]:+.1f}/d")
            elif dev == "FADE":
                highlights["fade"].append(f"{cc.upper()} {label} (watchlist): {pdv:+.1f}/d vs baseline {base[0]:+.1f}/d")
            watch_baselines.append((label, cc, base, pdv))
    if prev and (highlights["new"] or highlights["climb"] or highlights["gain"] or highlights["divergent"] or highlights["spike"] or highlights["fade"]):
        lines.append("## Highlights (auto-extracted)")
        for h in highlights["new"][:8]:
            lines.append(f"- NEW: {h}")
        for _v, h in sorted(highlights["climb"], reverse=True)[:5]:
            lines.append(f"- CLIMB: {h}")
        for _v, h in sorted(highlights["gain"], reverse=True)[:5]:
            lines.append(f"- RATING GAIN: {h}")
        for h in highlights["divergent"][:5]:
            lines.append(f"- DIVERGENT: {h} — rank and rating velocity disagree; usually a rating-prompt pulse after a version update, not sustained sales. Watch the next day.")
        for h in highlights["spike"][:5]:
            lines.append(f"- BASELINE SPIKE: {h} — today >= 2x the app's own median daily rate.")
        for h in highlights["fade"][:5]:
            lines.append(f"- BASELINE FADE: {h} — today <= half the app's own median daily rate.")
        lines.append("")
    if kw_hits:
        lines.append("## Watchlist keyword ranks (iTunes Search API, approximate)")
        lines += [f"- {h}" for h in kw_hits]
        lines.append("")
    lines.append("## Watchlist review probe (page-1 recent reviews)")
    lines.append(f"Stale threshold: no new review for >= {PROBE_STALE_DAYS} days is flagged SILENT; "
                 "a NULL probe is a failed fetch, never a zero.")
    if probe_recovered:
        lines.append("Second-pass probe recovery (45s gap, fallback UA first): " +
                     ", ".join(f"{r['app']} ({r['cc']}): {r['n']} reviews" for r in probe_recovered) + ".")
    for app_id, cc, label in watchlist:
        row = conn.execute("SELECT page1_reviews, latest_review_date FROM review_probe WHERE run_date=? AND country=? AND app_id=?",
                           (today, cc, app_id)).fetchone()
        state, detail = probe_status(conn, today, cc, app_id)
        if not row:
            lines.append(f"- {label} ({cc}): no probe this run")
        elif row[0] is None:
            lines.append(f"- {label} ({cc}): {detail}")
        else:
            flag = " — SILENT" if state == "stale" else ""
            lines.append(f"- {label} ({cc}): {row[0]} reviews on page 1, latest {row[1][:10] if row[1] else 'n/a'}"
                         f" ({detail}){flag}")
    lines.append("")
    if watch_baselines:
        lines.append("## Watchlist baselines (median daily rating delta, before today)")
        lines.append("Baseline = median daily rating-count delta over recent history (up to 30d, "
                     "version-reset negatives excluded). A spike/fade flag fires only when today deviates "
                     ">= 2x from baseline (spike: today >= max(10/d, 2x)) or falls to <= half "
                     "(fade: baseline >= 5/d). Apps with no stored history show '—'.")
        for label, cc, base, pdv in watch_baselines:
            today_s = f"{pdv:+.1f}/d" if pdv is not None else "—"
            if base:
                lines.append(f"- {label} ({cc}): baseline {base[0]:+.1f}/d over {base[1]}d; today {today_s}")
            else:
                lines.append(f"- {label} ({cc}): baseline — (history too thin); today {today_s}")
        lines.append("")
    lines.append("Notes: rating-count delta and rank movement are velocity proxies, not download/revenue numbers. "
                 "Negative delta usually means the rating count reset with a new version, not negative sales. "
                 "Deltas under ~5/day on apps with <1,000 ratings are marked (noise) — do not read into them. "
                 "Trend columns are the fixed 3d / 7d / 30d windows, each labelled with its real span "
                 "(— when the history does not support that window); quote them verbatim, do not hand-compute "
                 "a different window. DIVERGE flags rank-vs-velocity disagreement (>= 8 ranks against "
                 ">= +10/d, or rank up >= 8 with flat ratings). "
                 "Cross-app delta comparison is indicative only (rating-prompt intensity differs by category). "
                 "No panel data = no fabricated estimates.")
    report_path = os.path.join(args.report_dir, f"report-{today}.md")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(json.dumps({"date": today, "prev": prev, "counts": counts,
                      "failures": FAILURES, "report": report_path}, ensure_ascii=False, indent=1))
    if FAILURES:
        sys.exit(1)

if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        # Crash path gets its own exit code (3), distinct from 1 (partial
        # failures, report still written) and 2 (integrity gate).
        traceback.print_exc()
        sys.exit(3)
