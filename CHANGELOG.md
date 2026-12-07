# Changelog

## Unreleased — 2026-12-07 (signal quality + B段; VERSION stays 0.3.0)

- **Fixed 3/7/30-day trend windows.** The trend column no longer picks the
  longest of 7/30/90 — the report now prints all three fixed windows, each
  only when the history supports it, labelled with its real span. Dailies
  quote the engine's windows verbatim instead of hand-computing their own:
  the 2026-12-07 daily's hand-computed 3-day trend for Pulsie (+7.7/d)
  disagreed with the engine's figure (+9.2/d over a 4-day fallback span),
  because the two used different windows and baselines.
- **DIVERGE flag.** A rank move of ≥8 places pointing opposite to the
  rating velocity is flagged in the rank column and in Highlights — e.g.
  Super C80 fell 22 ranks while gaining +60/day (2026-12-07). Usually a
  rating-prompt pulse after a version update, not sustained sales.
- **Review-probe silence alerts.** A probe whose newest seen review is ≥7
  days old is flagged SILENT (PixCake sat on 2026-11-25 for 12 days); a
  NULL probe is still a failed fetch, never a zero, and consecutive NULL
  runs are counted as a streak.
- **MarketingTools degraded fallback.** The discovery feed now retries at
  full limit, then at limit=20, then records a failure — the legacy chart
  is primary, so an outage (2026-12-04 US) never affects the daily report.
- **PainScout resonance gate fixed.** The 2026-11-30 issue claimed
  "enabled" in the header and "still off" in the card text while computing
  neither. Header, card text and snapshot now read a single gate flag
  (enabled once 4 weekly snapshots exist; snapshot #4 was 2026-11-23).
  Cards carry a `resonance` field — persistence (prior snapshots in which
  the cluster also became a card) and cross-source resonance (HN hits the
  same class this week, with per-class counts in the snapshot). Display-only
  evidence, never scored; the cold-start 6-point scale and the ≥4 card line
  are untouched.
- **PainScout review-feed empty shells (diagnosed 2026-12-07).** The
  2026-12-07 issue came back 9/9 empty; live probing showed the
  customerreviews RSS returns an entry-less shell (HTTP 200, valid JSON,
  no entries) per app/storefront/UA-class/time — the same URL+UA flips
  full/empty within minutes, and a browser UA sometimes returns a full
  feed where the script UA gets a shell (Headspace US: script UA 4/4
  empty, browser UA 4/4 full). Not a ban (no 403/429; Lookup and HN work
  in the same run). Page 1 now retries spaced (4s, 8s) and then with a
  browser-UA fallback; failed apps are re-probed once after a 45s gap
  before scoring and recovered reviews merge into the same counters, with
  the withdrawn failure removed from the report. The failure list in the
  report header now shows all failures instead of the first 8. An empty
  feed is still a fetch failure, never a zero.
- **Per-app baselines (B段).** Each app's baseline is the median daily
  rating delta over up to 30 days (version-reset negatives excluded);
  watchlist apps carry their baselines in a dedicated report section.
  Today ≥ max(10/d, 2x baseline) is a BASELINE SPIKE, today ≤ half a
  baseline of ≥5/d is a BASELINE FADE. Trend naming is now 3/7/30
  everywhere (README, METHODOLOGY, both Skills); the 90-day figure that
  remains is days-on-grossing persistence, a count, not a velocity window.
- **Daily watchlist probe: same empty-shell fix as PainScout.** The daily
  review probe hit the same customerreviews shell (e.g. PixCake's probe sat
  on 2026-11-25 for 12 days, electronic-pet-machine probes repeatedly
  empty) but had no escalation — a single script-UA fetch, empty means
  failed. It now uses the same mechanism verified in painscout.py: page 1
  retries spaced (4s, 8s) then a browser-UA fallback, failed probes
  re-probed once after a 45s gap with the fallback UA first, recovered
  probes written into the same review_probe row with the failure entry
  withdrawn, and the report header lists all failures instead of the first
  6. A NULL probe is still a failed fetch, never a zero; exit codes
  (0/1/2/3) unchanged.
- Tests: 112 (was 97). New: fixed-window reporting, divergence, probe
  silence/streaks, MarketingTools fallback, noise threshold, baseline
  median/reset-exclusion/spike/fade, PainScout resonance + prior-history,
  reviews-shell detection, UA-escalation fallback, second-pass merge.

## 0.3.0 — 2026-11-08

- **PainScout: demand-side weekly module (`painscout.py`).** Mines 1–3 star
  App Store reviews (RSS, US/CN) for recurring pain clusters and scores them
  into demand cards that feed the same candidate pool as chart candidates.
  Automated sources are exactly two — App Store review RSS and the official
  HN Algolia API; Reddit and Google Play are never automated.
- Bilingual (EN/中文） pain taxonomy v1 (8 classes) with a keyword grammar
  harvested from real review phrasing; workaround and paid language weighted
  above raw anger, pure price rage / feature wishes downweighted as noise.
- Cold-start 6-point scoring (frequency / intensity / unmet need), ≥4 → card;
  persistence and cross-source resonance stay off until 4 weekly snapshots
  exist. Outputs: weekly report, cumulative card pool, JSON snapshot.
- Honesty mechanics: empty review feeds are logged as fetch failures
  (NULL ≠ zero reviews), quotes are de-identified and stripped from the
  public edition (`examples/sample-painscout-weekly-2026-11-08.md`).
- First run (2026-11-08): meditation 300 fetched / 148 kept → 1 card
  (AI aversion, 4/6 — matches the manual section-0 deep-read card-for-card);
  kids drawing 100/61 → credit-wall cluster in the observation zone; the
  debt category was unmeasurable this week (all three seed apps' review
  feeds returned empty shells — reported as failures, not zeros).

## 0.2.4 — 2026-11-08

Closes the freemium blind spot and adds the time dimension:

- **Free-but-earning section.** The paid charts cannot see free-download
  apps that monetise via IAP / subscriptions / credits (the model behind
  most of the store's revenue). The engine now also fetches the top-free
  chart, includes grossing-chart apps in metadata lookup, and reports the
  free apps (price 0) sitting on the top-grossing chart — with their
  free-chart rank when present, and a **days-on-grossing** persistence
  count over the stored history (≤90 days). On 2026-11-08 the grossing
  top-50 was 50/50 free apps in both storefronts. The section is labelled
  as category-demand evidence and watchlist material, never merged into
  the paid rankings, and never a source of revenue figures: presence
  proves earning, not amounts.
- **Windowed trend.** The fixed "7d trend" column is now a windowed trend
  (7/30/90 days): it picks the longest window the stored history actually
  supports and prints the real span — a 12-day history reports (12d),
  never a dressed-up 30-day figure. Apple's free feeds are snapshots, so
  there is no historical backfill; the 90-day window fills in as daily
  runs accumulate (the author's history starts 2026-11-07).
- Big-company list extended with platform-scale sellers that dominate the
  grossing chart (OpenAI, TikTok, Snap, Roblox, Anthropic, Alipay, iQIYI,
  Bilibili, miHoYo, …) so the free-but-earning table flags them correctly.
- Tests: 16 (added `free_earners` ×4 and `window_trend` ×4). A schema slip
  in the new persistence query was caught in pre-release verification —
  by the 0.2.3 crash path doing its job (exit 3, traceback, nothing
  half-written).

## 0.2.3 — 2026-11-07

Fixes from the second-round review (six reviewers; two findings reproduced
independently by two reviewers each):

- **GitHub Actions template repaired (was broken as shipped).** The commit
  step ran `git add data reports`, but the repo's own `.gitignore` excludes
  both directories, so the step failed outright; and the step was skipped
  entirely whenever the engine exited 1 (any failed review probe), throwing
  away a good day of data in Actions' ephemeral workspace. The template now
  uses `git add -f`, runs the commit step with `if: always()`, and documents
  the exit-code semantics (0 clean / 1 partial, data kept / 2 gate, nothing
  written / 3 crash). Its "private fork" advice was also wrong — forks of a
  public repo cannot be made private — and now describes the private-copy
  route correctly (READMEs updated to match).
- **Wording sweep completed in the two files round 1 missed:** the bundled
  Skill and the engine docstring no longer carry the pre-review phrasing
  ("demonstrably wrong", a defunct third platform's name); the Skill's
  honesty rule now matches the README's case-based wording, its report
  template says "vs previous run" instead of "vs yesterday", and a starter
  prompt plus the App Store URL → app-id recipe were added.
- Engine: 429 back-off is capped at 120s (a hostile `Retry-After` can no
  longer stall an unattended run for hours); crashes exit with code 3,
  distinct from partial-failure 1; Highlights CLIMB entries are sorted by
  ranks gained (they were first-come truncated); a true rating count of 0
  no longer renders as "?"; dead `grossing_ids` bookkeeping removed.
- READMEs: exit codes documented in Quickstart; the Actions workflow gets
  its own section; Configuration notes the app-id recipe and that config
  keys replace defaults wholesale; Features no longer lists grossing as a
  reported chart (it is stored, not reported); Roadmap reordered —
  multi-week validation first, the manual cross-check importer removed,
  the review probe marked maintenance-mode; a one-line note on the daily
  production run added before the license.
- Poster copy aligned with the same wording pass (capability phrasing
  instead of absolutes).

## 0.2.2 — 2026-11-07

Open-source polish (no engine behaviour change):

- Added `examples/github-actions-daily.yml`: a ready-to-copy workflow that
  runs the engine daily in a fork and commits the history back (with a
  private-fork recommendation, since the accumulated series is the asset).
- README badges (MIT / Python 3.9+ / zero dependencies) and a License-section
  note clarifying that the sample report's store data is factual data shown
  for illustration, with rights remaining with its owners.
- Repository About metadata set to the English description plus topics, and
  the raster poster added at `assets/poster.png` (initially as social
  preview; the README headers were then switched to the raster poster the
  same day — the SVG remains in `assets/` for other uses).

## 0.2.1 — 2026-11-07

Compliance pass (four-role review of the product and its promotion copy,
mean score 6.75/10; fixes target its findings):

- **Engine pacing**: keyword Search API calls are now spaced ≥3s apart
  (Apple's published guidance is ~20 calls/minute); HTTP 429 responses honour
  `Retry-After` with a longer backoff instead of the generic retry. The
  User-Agent is now a plain `PaidScout/<version> (+repo URL)` instead of a
  Mozilla-prefixed string.
- **Docs honesty pass**: competitor claims scoped to the single documented
  case (no whole-market generalisations from n=1), time-state wording rolled
  back to what is true on day one, the sample report replaced with a genuine
  v0.2 run (failed probes shown as failures, not zeros), rating-delta
  comparability qualified (same app across days; cross-app indicative only),
  Sensor Tower panel size attributed to its own materials, and assorted
  wording alignments across README (EN/ZH), METHODOLOGY and the launch post.

## 0.2.0 — 2026-11-07

Post-review hardening (six-role review scored v0.1.0 at 5.4/10; fixes target
its P0 findings):

- **Completeness gate**: all charts are fetched into memory first; if any
  storefront's primary paid chart returns <80% of the expected rows, the run
  aborts with exit code 2 and writes nothing — a half-fetched day can no
  longer become tomorrow's baseline.
- **Failure visibility**: non-core fetch failures now exit with code 1 after
  writing the report (previously the exit code was always 0).
- **Review probe honesty**: a failed/empty probe is stored as NULL and
  rendered as "probe failed", never as a fake zero.
- **Delta discipline**: negative rating deltas are annotated
  "(version reset?)" instead of rendering as "+-123"; deltas are also shown
  per-day across multi-day intervals, with a 7-day trend column and a noise
  floor (deltas <5/day on apps with <1,000 ratings are marked as noise).
- **Report completeness**: price and version changes vs the previous run are
  now actually reported (they were claimed but missing); an auto-extracted
  Highlights section (new entries, big climbers, top rating gains) added.
  (A paid∩grossing overlap line was tried and dropped: the legacy grossing
  top-50 is entirely free/subscription apps in both storefronts, so the
  overlap is structurally ~0 and the metric misleads. Grossing rows remain
  in the database.)
- **Classifier tuning**: offline detection now reads description + chart
  summary combined and recognises more phrasings; the big-company list grew
  (X.D. Network, East2west, Bandai Namco, Rovio, Rockstar, ustwo, Ironhide,
  Ninja Kiwi, and other publishers previously mislabelled as indie).

## 0.1.0 — 2026-11-07

- First release, built for a daily research workflow.
- Dual-source chart crawling (Apple legacy RSS + MarketingTools RSS), US & CN,
  overall + 6 genre paid charts, top-grossing for coverage.
- SQLite history with per-run diff: rank movement, new entries, rating-count
  delta (download-velocity proxy), price and version fields.
- Keyword search-rank tracking and recent-review probes for a watchlist.
- Offline / big-company heuristics as a first-pass filter (manual review still
  required — the report marks them as heuristics, not facts).
- Sample report from the first production run (2026-11-07) in `examples/`.
