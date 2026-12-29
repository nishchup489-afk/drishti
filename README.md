# Drishti

**An open-source, polite, history-aware web crawler.**

[![CI](https://github.com/nishchup489-afk/drishti/actions/workflows/ci.yml/badge.svg)](https://github.com/nishchup489-afk/drishti/actions/workflows/ci.yml) [![Secret Scanning](https://github.com/nishchup489-afk/drishti/actions/workflows/secret-scanning.yml/badge.svg)](https://github.com/nishchup489-afk/drishti/actions/workflows/secret-scanning.yml)

![drishti logo](assets/logo.png)


 Drishti fetches pages, remembers every version of them, and tells you what changed, when, and what each page said before.
Drishti is a standalone, general-purpose web crawler. [Developer's Eye](https://developers-eye.vercel.app), a developer-focused search engine, uses Drishti 1.0 to crawl coding-related content. Drishti 2.0 is in active development, building on 1.0's codebase rather than replacing it.

> **Status:** 1.0 is stable and running in production. 2.0 started on Nov 26, 2026 and is released in steps. The newest step is 0.2.0, which remembers pages. Everything marked 🛠 below is planned, not shipped.

**Documentation:** [start here](docs/README.md)

---

## Why Drishti

Most crawlers answer one question: *what does this page say right now?* Drishti is built to answer the ones that come after it:

- What changed on this page, and when?
- What did it say six months ago?
- Which pages change often, and which never change at all?
- Was a fetch blocked, rate-limited or refused, and by whom?

It is designed for one person or a small team crawling a focused slice of the web well: thousands of sites and millions of pages, not billions.

### What Drishti will not do

- **No anti-bot evasion.** No fingerprint spoofing, CAPTCHA solving or residential proxy rotation. Drishti identifies itself honestly, and when a site blocks it, Drishti records the block and backs off.
- **No logged-in, paywalled or social-platform crawling.**
- **No whole-web crawling.** Common Crawl already does that.

---

## Features

### Shipped in 1.0 ✅

| Area | What it does |
|---|---|
| **Frontier** | Persistent PostgreSQL URL frontier with leases (`lease_until`), `skip_locked` claiming, retry backoff and recovery of expired leases |
| **Politeness** | robots.txt with status-aware handling, Crawl-delay, per-host politeness, `Retry-After` parsing, 429/5xx backoff |
| **Safety** | DNS/IP policy to block private and internal addresses, redirect policy, capped response body size |
| **Identity** | Honest user agent: `DevelopersEyeBot` |
| **Discovery** | Curated source registry (docs, APIs, blogs, feeds), sitemap discovery, RSS/Atom feeds, JSON API ingestion |
| **Parsing** | HTML text, links and metadata extraction; language detection |
| **URLs** | Normalization, canonical URLs, scope and depth limits |
| **Change detection** | SHA-256 content fingerprint labels every fetch `new`, `updated` or `unchanged` |
| **Recrawl** | Fixed-interval revisits per target |
| **Indexer** | Separate worker that builds PostgreSQL full-text search, with sharding and heartbeats |
| **Operations** | Telemetry, monitoring, crawl and indexer reports, worker recovery |

**Measured:** 100,374 documents stored in about one hour with 37 workers and a 97.9% fetch success rate (local run).

### New in 0.2.0 ✅

| Area | What it does |
|---|---|
| **Conditional GET** | Asks servers if a page changed. An unchanged page costs no download, and is still downloaded in full every 15 days |
| **Raw pages** | Keeps the original response of every page in WARC files. [Show one](#show-a-stored-page), or [delete the replaced ones](#delete-replaced-originals) after 30 days |
| **Page versions** | Keeps the text of [every version](#list-the-versions-of-a-page) of a page |
| **Changes** | [Lists the pages that changed](#list-the-pages-that-changed) and [shows what changed](#show-what-changed-on-a-page). Small changes, such as a new "last updated" date, are hidden but counted |
| **Replay** | Reads saved pages again after a change of the parser, without downloading them. [Preview](#preview-a-parser-change) first, then [save](#save-the-text-of-a-new-parser) |

### Planned for 2.0 🛠

#### Page history (the core of 2.0)

1. **Conditional GET,** **page versions** and **raw page storage** are done, see above.
2. **A record of every change,** so that schedules and alerts can use it.
3. **DOM-region diffs** that separate "cookie banner changed" from "price changed".
4. **Adaptive recrawl.** Pages that change often are checked often; pages that never change are checked rarely.

#### Quality and coverage

5. **Near-duplicate detection** with SimHash, on top of exact hashing.
6. **Block detection and classification:** challenge pages, 402, 403, soft blocks. Recorded and reported, never evaded.
7. **PDF parsing** in isolated worker processes with hard memory and time limits, keeping page boundaries.
8. **Headless browser fallback,** used only when a page needs JavaScript to render.
9. **Structured data:** JSON-LD, schema.org and OpenGraph.
10. **Crawl definitions as config files** (YAML/TOML), versioned and validated.
11. **Plugin architecture** for fetchers, parsers, extractors, change classifiers and storage sinks.
12. **Extraction quality tests:** a golden set with measurable extraction quality, and alerts when extraction drifts.
13. **llms.txt / ai.txt parsing,** plus per-crawl cost and budget tracking (pages, bytes, render-seconds).

#### Infrastructure

- **Node-based crawling.** Workers on multiple machines lease work from one frontier. They run on machines we control first; public contributor nodes come later (see [Roadmap](#roadmap)).
- **Adaptive concurrency.** Each worker scales its concurrency to the device's CPU and memory.
- **Control panel.** The [read-only terminal monitor](docs/monitoring-and-telemetry/terminal-monitor.md) shows throughput, frontier counts, workers and failed or blocked attempts. Host and crawl job views and controls are planned.
- **Multiple crawl modes,** chosen per job: sitemap/feed-driven, incremental change monitor, focused (vertical), single-site deep crawl, and on-demand API fetch.
- **Pluggable storage.** One storage interface, shipped with PostgreSQL and filesystem / S3-compatible implementations.
- **URLFrontier-compatible API.** Drishti's frontier will speak the [URLFrontier](https://github.com/crawler-commons/url-frontier) API so other crawlers can use it.
- **Index improvements:** better compression, and vector search through pgvector.

---

## Architecture

```
Seed → Frontier → Fetch → Policy → Parse → Extract → Diff → Sink
         ▲                                                   │
         └──────────── recrawl schedule ◄────────────────────┘
```

| Stage | 1.0 | 2.0 |
|---|---|---|
| **Seed** | Source registry, sitemaps, feeds | + config-defined seed sources |
| **Frontier** | Postgres, leases, retries | + adaptive revisit schedule, URLFrontier API, multi-node leasing |
| **Fetch** | Async HTTPX | + conditional GET (in 0.2.0), browser fallback as a plugin, adaptive concurrency |
| **Policy** | Host, DNS, robots, politeness, redirect | + block classification, robots/ToS snapshot recorded per fetch |
| **Parse** | HTML, RSS/Atom, sitemap, JSON | + PDF (isolated), JSON-LD/schema.org, llms.txt |
| **Extract** | Text, links, metadata | + extraction contracts and drift alerts |
| **Diff** | Content hash only | + versions and text diffs (in 0.2.0), DOM diffs, change classification |
| **Sink** | PostgreSQL documents | + WARC raw storage (in 0.2.0), pluggable sinks, pgvector |

### Design rules

- **Stages pass immutable records** (`FetchRecord`, `Document`, `Version`, `Change`). Plugins never touch the frontier directly.
- **Replay without network.** With raw responses stored, Parse → Sink can be re-run from WARC alone.
- **Config controls crawl policy; code controls extraction logic.** YAML should never become a programming language.
- **HTTP first, structured data next, browser last.**
- **Build what a real workload needs.** A feature goes into Drishti when a product built on it needs it.

### Planned plugin interface (draft)

```python
class Fetcher(Protocol):
    async def fetch(self, request: FetchRequest) -> FetchRecord: ...

class Parser(Protocol):
    def accepts(self, record: FetchRecord) -> bool: ...
    def parse(self, record: FetchRecord) -> ParsedDocument: ...

class ChangeClassifier(Protocol):
    def classify(self, old: Version, new: Version) -> list[Change]: ...

class StorageSink(Protocol):
    async def write(self, item: Document | Version | Change) -> None: ...
```

Draft API: names and signatures may change.

### Planned crawl definition (draft)

```yaml
job:
  name: docs-changelog-watch
  mode: incremental

seeds:
  - sitemap: https://docs.example.com/sitemap.xml
  - feed: https://example.com/changelog.rss

scope:
  domains: [docs.example.com, example.com]
  include: ["/docs/**", "/changelog/**", "/pricing"]
  max_depth: 4
  max_pages: 50000

politeness:
  per_host_concurrency: 2
  honor_crawl_delay: true

revisit:
  strategy: adaptive
  min_interval: 6h
  max_interval: 30d

fetch:
  primary: http
  conditional_get: true
  browser_fallback: auto   # never | auto | always

versions:
  keep: true
  diff: semantic

storage:
  metadata: postgres
  raw: warc
  index: postgres_fts

budget:
  max_bytes: 20GB
```

This schema is a proposal, not an implemented API.

---

## Getting started

The standalone setup requires Python 3.14 or later in the 3.x series, Poetry, and PostgreSQL. Create an empty database named `drishti`. Install the dependencies from `poetry.lock` and copy the [database settings template](config/.env.example).

```bash
git clone https://github.com/nishchup489-afk/drishti.git
cd drishti
poetry install
cp config/.env.example config/.env
```

In PowerShell, use `Copy-Item config/.env.example config/.env` for the copy step. Set `DATABASE_URL` in `config/.env` to the new database. The migration enables PostgreSQL's `pg_trgm` extension for vocabulary search.

```bash
poetry run alembic upgrade head
```

Enable the sources you want by setting `is_enabled` to `true` in [`config/sources/`](config/sources/). Bootstrap the frontier and start a crawler worker.

```bash
poetry run python -m crawler.main bootstrap                 # register sources, queue start URLs
poetry run python -m crawler.worker.runner --balanced       # see Modes below
```

Start the indexer in a second terminal from the repository root.

```bash
poetry run python -m indexer.worker.runner --forever --batch-size 100 --concurrency 2 --poll-seconds 10
```

Commands:

| Command | What it does |
|---|---|
| `crawler.main seed` | Register sources from the registry |
| `crawler.main discover` | Find initial crawl targets (sitemaps, feeds) |
| `crawler.main bootstrap` | Both of the above |
| `crawler.worker.runner --forever` | Run a crawl worker |
| `crawler.worker.runner --balanced` | Run crawl workers with a [mode](#modes) |
| `indexer.worker.runner --forever` | Run an indexing worker. It also records which pages [really changed](#list-the-pages-that-changed) |
| `poetry run drishti monitor` | Watch the crawl from a read-only terminal dashboard |
| `poetry run drishti versions <url>` | List the [saved versions](#list-the-versions-of-a-page) of a page's text |
| `poetry run drishti changes` | List the [pages that changed](#list-the-pages-that-changed) recently |
| `poetry run drishti diff <url>` | Show [what changed](#show-what-changed-on-a-page) between two versions |
| `poetry run drishti replay` | Preview what [today's parser](#preview-a-parser-change) would change in saved pages |
| `poetry run drishti replay --apply` | [Save](#save-the-text-of-a-new-parser) the new texts, each as a new version |
| `poetry run drishti raw show <url>` | Show the [original response](#show-a-stored-page) of a crawled page |
| `poetry run drishti raw clean` | List [replaced originals](#delete-replaced-originals) that can go; `--apply` deletes them |

Exported environment variables take precedence over the database settings in `config/.env`.

### Monitor the crawl

Open a second Wave terminal block at the repository root and run `poetry run drishti monitor`. It uses the same PostgreSQL settings as the crawler. See the [terminal monitor guide](docs/monitoring-and-telemetry/terminal-monitor.md) for keyboard shortcuts, options and metric definitions.

### List the versions of a page

When the text of a page changes, the crawler keeps the old text and saves the new one as the next version. All versions are kept.

```bash
poetry run drishti versions https://example.com/docs
```

The list shows the number, date and title of each version. It also says whether the server's original response is still `stored`. If so, pass the date to `drishti raw show --at` to read it. A version with the original `unknown` was saved before Drishti kept versions, and its date means that the page had this text by then. [ADR-0061](docs/document-writer/ADR-0061-keep-every-version-of-a-pages-text.md) has the details.

### List the pages that changed

While the indexer runs, it compares each new version with the one before it and records if the page really changed. `drishti changes` lists the newest changes first. It also works without the indexer, but takes longer:

```text
> poetry run drishti changes
28 Dec 2026, 08:30 UTC  Prices
  poetry run drishti diff https://example.com/prices --from 2 --to 3
  1 change  +1 -1 lines  2 small changes hidden
  Under: Plans

Compared 2 pairs of neighbouring versions.
1 pair had only small changes: last updated date (1). Not listed. Add --all to see them.
All saved versions were checked.
```

Run the second line in the repository folder to see a change. The list stops after 20 changes. `--limit 100` lists more and looks further back. If older versions were not checked, the last line says so. `--all` also lists pages with only small changes, so you can check what was hidden. Texts from before Drishti kept versions are skipped and counted. [ADR-0066](docs/document-writer/ADR-0066-one-row-for-each-change.md) has the details of the `change` table.

### Show what changed on a page

`drishti diff` compares the newest version of a page with the one before it:

```text
> poetry run drishti diff https://example.com/prices
Prices
https://example.com/prices
From version 2, 27 Dec 2026, 08:30 UTC
To   version 3, 28 Dec 2026, 08:30 UTC
1 change  +1 -1 lines  2 small changes hidden

Table · Plans
  - Pro | $20
  + Pro | $25

2 small changes hidden: last updated date, view or comment count. Add --all to see them.
```

`-` marks a removed line, in red, and `+` an added one, in green. If a removed and an added line clearly belong together, the words that differ are marked, here `$20` and `$25`. Set `NO_COLOR=1` to turn the colors off. In a file or a pipe, the output is plain UTF-8 text with a simpler layout.

Choose other versions with `--from 1 --to 3`. The older one always comes first. Small changes without meaning are hidden, but always counted, and `--all` shows them. If a hidden change was important, or shown noise annoys you, [add the page as an example](tests/crawler/page_diff/README.md). [ADR-0062](docs/document-writer/ADR-0062-show-changes-and-hide-only-certain-noise.md) has the rules.

### Preview a parser change

`drishti replay` reads the newest saved original of every page again with today's parser. It downloads nothing and saves nothing:

```text
> poetry run drishti replay
Pages read again: 400
      399  same text
        1  would change
Could not be replayed: 0
Skipped: 0

Would change:
  https://example.com/prices

This was a preview. Nothing was saved.
```

With a URL, it shows the difference for that page. Pages that cannot be replayed are counted with the reason.

Reading all pages takes a while, so half of the processor cores work on it. `--cores 1` uses the least of the computer, and a higher number is faster. Each core needs about 0.2 GB of memory. Ctrl+C stops the command at any time.

[ADR-0063](docs/document-writer/ADR-0063-preview-what-todays-parser-would-change.md) has the details.

### Save the text of a new parser

After a change of the parser with a new `EXTRACTOR_VERSION`:

1. Run `poetry run drishti replay` and look at the result.
2. Back up the database.
3. Restart all crawlers, so that they use the new parser. One that still runs the old code brings the old texts back.
4. Run `poetry run drishti replay --apply` before the next crawl.

```text
> poetry run drishti replay --apply
Pages read again: 400
      398  same text
        1  new text saved
        1  new text not saved
Could not be replayed: 0
Skipped: 0
New text not saved, left to the next crawl: 1
        1  its canonical URL is another one now

New text saved:
  https://example.com/prices

New text not saved:
  https://example.com/team (would be saved as https://example.com/about)

Saved a new version of 1 page. The older versions are kept. Noted for 398 pages that parser version 2 reads the same text.
```

Each new text becomes a new version, and the older ones stay. The indexer then picks up the page. A text is saved only if the page is the same and a newer parser is the only reason for the difference. Everything else is counted with its reason and left to the next crawl. `drishti changes` does not list the new versions, because the pages did not change.

The command can be stopped at any time. Running it again saves the rest. [ADR-0064](docs/document-writer/ADR-0064-save-replayed-text-only-for-parser-changes.md) has the details.

### Show a stored page

The crawler keeps the original response of every parsed page in WARC files under `data/warc/`. `drishti raw show` reads one back:

```bash
poetry run drishti raw show https://example.com/docs                     # newest visit
poetry run drishti raw show https://example.com/docs --at 2026-12-27     # newest visit up to the end of that day, UTC
poetry run drishti raw show https://example.com/docs --output page.html  # save the exact bytes to a new file
```

The page body goes to stdout. The visit and the response headers go to stderr. If the page had not changed at that visit, the command says which earlier visit the body comes from. It checks the record first, and a missing or damaged one gives an error and exit code 1. In Windows PowerShell 5.1, use `--output` instead of `>`, because a redirect there changes the bytes.

Treat `data/warc/` as private, because responses can hold cookies. Back it up together with the database. [ADR-0060](docs/document-writer/ADR-0060-raw-responses-in-warc-files.md) has the details.

### Delete replaced originals

When a page changes, its new original replaces the old one. The old one can go 30 days later:

```bash
poetry run drishti raw clean          # preview: what would go, and how much space it frees
poetry run drishti raw clean --apply  # delete
```

**A deleted original cannot be shown or replayed again.** A page's newest original always stays, whatever its age. So does the original of a page that has not changed.

You can run it while crawlers run. It skips files they still use and says why. If it is interrupted, run it again with `--apply`. Before the first cleanup, restart crawlers that were started with an older version.

### Modes

A mode is a named set of crawler settings. Pass one flag instead of six:

```bash
poetry run python -m crawler.worker.runner --balanced
```

| Mode | Use it when |
|---|---|
| `--balanced` | Default for normal crawls. 4+ cores, hundreds of hosts |
| `--low-end` | 2 cores, 4 GB, a laptop or small VM |
| `--polite` | Sites return 429, 403 or challenge pages |
| `--slow-sites` | Typical responses take 1–2 s |
| `--focused` | One large site or a handful of hosts |
| `--max` | 8+ cores and 300+ busy hosts |
| `--dev` | Debugging and reading logs (today's defaults) |

A mode runs with `--forever` unless you also pass `--once`. A flag you type wins over the mode, so `--balanced --concurrency 60` keeps everything else from balanced. With no mode and no flags the runner uses its old defaults. `--workers`, `--db-pool-size` and `--db-max-overflow` set the process count and the per-worker database pool without environment variables.

When a run needs more than one worker or a different database pool, the runner becomes a supervisor. It starts one child runner per worker with `DB_POOL_SIZE` and `DB_MAX_OVERFLOW` set, passes on SIGTERM, and exits with the worst child exit code. Ctrl+C reaches every process in the console, so each worker stops cleanly. On Windows a terminated child is killed outright; its claimed URLs come back when their lease expires.

Each crawler process writes its own rotating `logs/crawler-<pid>.log` file. The worker PIDs are listed at startup and in the terminal monitor. Set `CRAWLER_LOG_TO_FILE=false` in the shell before starting the crawler to use console logging only. See the [crawler logging and restart guide](docs/worker-runtime/ADR-0057-per-process-crawler-logs.md).

At startup each process logs a `RUN CONFIG` line with the resolved values and warns about settings that run slow: batch below 5, batch above concurrency, `--source-id` with `--forever`, and a run that needs close to Postgres `max_connections` (workers × (pool + overflow) + 10). The numbers behind each mode, the sizing formulas and the benchmark evidence are in [the recommended settings](config/docs/recommended_settings.md). The presets live in `RUN_MODES` in [`config/crawler.py`](config/crawler.py).

### Upgrade from 0.1.0

1. Stop all crawlers and indexers.
2. Back up the database.
3. Get the new code, then run `poetry install` and `poetry run alembic upgrade head`.
4. Start the crawlers and indexers again. The indexer then compares all versions that exist already.

The text of every stored page becomes its version 1. Pages crawled before the upgrade have no saved original until their next full download, so `drishti raw show` and `drishti replay` cannot read them yet.

### Existing Developer's Eye databases

Drishti tracks its schema using `drishti_alembic_version`. If the existing database already has the crawler and indexer tables, compare its schema against revision `0001` on a scratch database first. Verify the owned tables, constraints, indexes and host registration trigger. Once it matches, record the baseline with `poetry run alembic stamp 0001`, then run `poetry run alembic upgrade head`. Stamping records the revision without recreating the tables or moving their data. Use a single migration owner for future changes to these tables.

When running a Developer's Eye index worker with the backend package installed, set `INDEXER_CATEGORIZER=backend.search.categories:categorize` to keep applying its result categories. Bump `INDEXER_INDEX_VERSION` when changing category rules for an already indexed corpus.

### Tests

```bash
poetry run pytest
```

For integration tests, migrate a dedicated PostgreSQL database and set `TEST_DATABASE_URL`. See the [test setup](tests/README.md#4-verify-real-postgresql-writes).

---

## Roadmap

The full task-by-task checklist, with done-when criteria for each item, is in [CHECKLIST.md](CHECKLIST.md).

### Phase 1: History 🛠 *(current)*
Conditional GET · page versions · diffs · WARC raw storage · adaptive recrawl · config files · plugin interfaces

*Inspired by:* Scrapy (plugins) · Heritrix (archival storage) · Nutch (recrawl scheduling) · changedetection.io (change tracking)

### Phase 2: Quality
SimHash near-duplicates · block classification · isolated PDF parsing · browser fallback · JSON-LD · extraction quality tests · llms.txt · cost tracking · pgvector · developer-facing API

*Inspired by:* BUbiNG (near-duplicate detection) · Crawl4AI (extraction strategies) · Firecrawl (API design)

### Phase 3: Scale
Adaptive concurrency · multi-node workers on trusted machines · control panel · URLFrontier-compatible frontier · link-based crawl scoring

*Inspired by:* Crawlee (adaptive concurrency) · URLFrontier (independent frontier) · StormCrawler (distributed processing) · Nutch (scoring)

### Phase 4: Open network
Public contributor nodes with signed submissions and verification by spot-check re-fetching · globally coordinated politeness · high-throughput frontier

*Inspired by:* Mwmbl · Plumb · BUbiNG

### Research only, not on the roadmap
**.onion crawling** is not part of any release. No code is written until it has passed a legal review. If it ever proceeds: a hand-checked allowlist only, metadata only (no page bodies stored), and never enabled by default.

---

## Crawling policy

Drishti is built to be a good citizen of the web:

- It identifies itself with a clear user agent.
- It obeys robots.txt, including per-agent rules and Crawl-delay.
- It limits requests per host and backs off on 429, 503 and `Retry-After`.
- It refuses private and internal network addresses.
- It never tries to bypass access controls, paywalls or bot protection.

If you run Drishti, you are responsible for what you crawl and how you use the data. Public pages are not automatically free to republish: copyright, terms of service, privacy law and local rules still apply. Store and show diffs and snippets with links back to the source rather than mirroring whole pages.

---

## Contributing

Drishti 2.0 is looking for contributors, especially in Phase 1 (versioning, diffs, WARC) and Phase 2 (parsers and extraction tests).

1. Open an issue describing what you want to work on.
2. Keep pull requests focused, with tests.
3. Explain design choices in the PR. This project values the "why" as much as the code.

See `CONTRIBUTING.md` in the Developer's Eye repo for setup details.

---

## Acknowledgements

Drishti learns from the crawlers that came before it: Scrapy, BUbiNG, Crawlee, Apache Nutch, Heritrix, StormCrawler, Crawl4AI, URLFrontier, changedetection.io, Firecrawl, Mwmbl and Marginalia.

## License

[MIT](LICENSE) © 2026 Nish
