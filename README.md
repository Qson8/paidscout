![PaidScout — App Store Paid & Offline App Research Engine](assets/poster.png)

# PaidScout

**English** | [简体中文](README.zh-CN.md)

![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)
![Python 3.9+](https://img.shields.io/badge/python-3.9+-blue.svg)
![Dependencies: none](https://img.shields.io/badge/dependencies-none-brightgreen.svg)

**App Store paid & offline app research engine for indie developers.**

PaidScout is built to watch the App Store paid charts daily and turn them
into research an indie developer can act on: which paid, offline,
single-device apps are actually moving, which new entries are real, and
where a one-person team could still build something people pay for.

It covers the chart-monitoring layer of what Qimai / Sensor Tower do —
scheduled chart crawling, rank history, rating-velocity tracking, keyword
positions — using **only Apple's official free feeds. No API key, no
subscription, no scraped login-walled data.**

> **Honesty first:** PaidScout never prints download or revenue "estimates".
> Those numbers at big platforms are panel-calibrated models — directional at
> the top of the charts, unreliable in the long tail (in one check on
> 2026-11-07, a major platform showed $0 revenue for an app with ~280
> estimated downloads that day). PaidScout reports the verifiable signals
> themselves: rank, rank movement, rating-count delta, price, version
> cadence, keyword positions. See [docs/METHODOLOGY.md](docs/METHODOLOGY.md).

## Features

- **Dual-source charts** — Apple legacy RSS *and* MarketingTools RSS, US & CN
  storefronts, paid charts overall and per-genre (Games, Utilities,
  Productivity, Education, Graphics & Design, Photo & Video). The two
  official feeds often disagree (top-50 overlap was ~36% on 2026-11-07);
  PaidScout stores them separately and flags it instead of merging ranks.
  (Top-grossing charts are fetched and stored too, but not yet reported on.)
- **History & diffs** — everything lands in SQLite. Every run after the first
  reports rank changes, new entries, **rating-count deltas** (a comparatively
  honest download-velocity proxy), price and version changes. Trends are
  reported for fixed 3/7/30-day windows and always labelled with the real span
  the stored history supports — free feeds are snapshots, so no backfill is
  faked. The report also flags rank-vs-velocity divergence (DIVERGE) and
  per-app baseline spikes/fades (today vs the app's own median daily rate).
- **Free-but-earning watch** — the paid charts are blind to free apps that
  monetise via IAP, subscriptions or credits. PaidScout also lists free
  apps sitting on the top-grossing chart, with days-on-chart persistence
  (≤90 days), as category-demand evidence — presence proves earning, never
  amounts.
- **Watchlist tracking** — keyword search positions and recent-review velocity
  for the apps you care about (your candidates — and your own app). Review
  probes that go silent for ≥7 days are flagged SILENT (a failed probe is
  still a failure, never a zero); each watchlist app also carries a baseline
  (median daily rating delta) so spikes and fades are judged against the app
  itself.
- **First-pass filters** — offline/single-device heuristics from store copy,
  and a big-company flag, so solo-dev-replicable apps stand out from
  Mojang/Warner/Tencent-scale hits. Heuristics are labelled as such.
- **PainScout (new in v0.3.0)** — a demand-side weekly module: it mines 1–3 star
  App Store reviews for recurring pain clusters and scores them into demand
  cards that feed the same candidate pool (see the PainScout section below).
- **Zero dependencies** — one Python file, standard library only.

## Quickstart

```bash
git clone https://github.com/Qson8/paidscout.git
cd paidscout
python3 paidscout.py            # full run, ~1–2 minutes
python3 paidscout.py --quick    # overall charts only, faster
```

Output: a Markdown report in `reports/report-YYYY-MM-DD.md` and history in
`data/monitor.db`. Run it daily (cron/launchd/GitHub Actions) and the reports
start carrying day-over-day deltas from day two.

**Exit codes** — `0` clean run; `1` partial failures (the report is still
written and the data is worth keeping; failures are listed in its header);
`2` completeness gate tripped (a main chart came back too incomplete — the
run is discarded, nothing is stored); `3` crash.

### Run it daily with GitHub Actions

A ready-to-copy workflow that runs the engine daily and commits the history
back is in [examples/github-actions-daily.yml](examples/github-actions-daily.yml) —
drop it into `.github/workflows/` of your copy of this repo. Note: a fork of
a public repo is public too and cannot be made private; to keep your
accumulated history private, create a separate private repository and copy
`paidscout.py` plus the workflow into it.

## Configuration

Everything lives in code defaults; override with a JSON config:

```bash
cp config.example.json config.json   # edit countries, keywords, watchlist
python3 paidscout.py --config config.json
```

The watchlist is a list of `[app_id, country, label]` — the same app can be
tracked in several storefronts. An app's id is the number in its App Store
URL (`apps.apple.com/app/id123456789` → `123456789`). Keywords are tracked
per storefront; an app only appears in the keyword section if it ranks in
the top 50 for a tracked keyword. Config keys replace the built-in defaults
wholesale — if you override `keywords`, include every storefront you want
tracked.

## Sample output

[examples/sample-report-2026-11-07.md](examples/sample-report-2026-11-07.md)
is a real run from the first day (2026-11-07, engine v0.2): US & CN paid
top-50s, cross-source disagreement flags, keyword hits (e.g. a camera app
that hit #3 on the US paid chart yet ranks only #43 for its own core
keyword — external buzz, not store search), and watchlist review probes
(failed probes are shown as "probe failed", never as fake zeros; a probe
that hits an empty shell retries with a spaced UA escalation and a 45s-gap
second pass, same as the weekly module).

## Use it with an AI agent (Skill)

This repo ships an installable agent skill in [`skill/SKILL.md`](skill/SKILL.md).
Give it to your agent (Muse, Claude Code, or any SKILL.md-compatible
runtime) and the agent can run the whole workflow for you: execute the engine
daily, review its heuristics, score directions on the 5 axes, and maintain
your candidate pool — under the same no-fabricated-estimates rule.

## How a research workflow uses it

PaidScout is the data layer. The workflow it was built for:

1. Run daily; skim new entries and rating-delta outliers.
2. Score candidate *directions* (not clones) on indie replicability, offline
   purity, overseas fit, paid-validation strength, and fit with your stack.
3. Keep a candidate pool; drop directions that leave the charts or stall.

## PainScout — the demand side (weekly)

`paidscout.py` answers *what sells*. `painscout.py` answers *what users curse*:
it pulls 1–3 star reviews for a seed set of apps, classifies them against a
bilingual (EN/中文） pain taxonomy (opaque subscriptions, data & trust failures,
rigid plan editing, content gaps, AI aversion, credit walls, unexplained
generation failures, forced onboarding flows), weights workaround language
("I track it in a spreadsheet instead") and paid language above raw anger, and
scores each cluster on a cold-start 6-point scale (frequency / intensity /
unmet need). Clusters scoring ≥4 become **demand cards** in a cumulative pool —
each with a falsification condition — ready for the same interview/paid-test
discipline as chart candidates.

```bash
cp painscout.config.example.json painscout.config.json   # or use the built-in seed set
python3 painscout.py                  # weekly run
python3 painscout.py --dry-run        # console summary only
```

- **Automated sources are exactly two:** App Store review RSS (US/CN) and the
  official HN Algolia API. Reddit and Google Play are **never** automated —
  they are manual-reading territory only.
- An empty review feed is reported as a fetch failure, never as "zero
  complaints" — Apple's RSS intermittently returns empty shells for some apps.
- **Persistence & cross-source resonance (display-only, never scored).** Once
  4 weekly snapshots exist, each card reports how many prior snapshots it
  also appeared in (persistence) and whether HN hits the same pain class
  this week (cross-source resonance). The 6-point score and the ≥4 card
  line are untouched — resonance is evidence, not points. (Fixed 2026-12-07:
  the 2026-11-30 issue claimed "enabled" in one line and "still off" in two
  others while computing neither; header, card text and snapshot now read a
  single gate flag, and the snapshot carries a `resonance` field.)
- Review quotes are de-identified (authors are never parsed) and stripped from
  the public weekly edition: [sample weekly report](examples/sample-painscout-weekly-2026-11-08.md).

## Roadmap

- **First, validation** — four weeks of daily runs, then a published review of whether rating velocity actually separates real movers from chart noise. This gates everything below.
- Per-app detail pages (IAP list, description diffing between versions)
- Sparkline-style rank history export (CSV)
- Review probe: maintenance mode (failures are stored as NULL since 0.2.0; page-1 counts saturate at 50 for hot apps — a structural limit of the free feed)
- PainScout: persistence + cross-source resonance now report as display-only
  evidence once 4+ weekly snapshots exist (fixed 2026-12-07; never scored)

PaidScout runs daily in production for its author's own research. If it
helps you, a star helps it get found.

## License

MIT. Built by an indie developer, for indie developers.
Data is fetched from Apple's public feeds; respect their terms and rate
limits (the engine batches lookups 80 at a time and spaces its keyword and
review calls; Apple's Search API guidance is ~20 calls/minute and the
default configuration stays within it). The sample report under `examples/`
contains factual store data (app names, sellers, prices, rating counts)
shown for illustration; all rights in that data remain with its owners.
