# Drishti 2.0 Checklist

The full build checklist for Drishti 2.0. Work goes in phase order: each phase builds on the one before it.

**How to use this file**

- `[x]` done · `[ ]` not started. Use `[~]` in a PR description for "in progress".
- Each section ends with **Done when**: the test that proves it's finished.
- Paths refer to this repo. Drishti's PostgreSQL models and Alembic migrations live in `db/`.
- One rule decides scope: **if a real crawl job needs it, build it. If not, it waits.**

---

## Contents

- [1.0 baseline (already shipped)](#10-baseline-already-shipped)
- [Phase 0: Groundwork](#phase-0-groundwork)
- [Phase 1: History](#phase-1-history)
- [Phase 2: Quality](#phase-2-quality)
- [Phase 3: Scale](#phase-3-scale)
- [Phase 4: Open network](#phase-4-open-network)
- [Research only: .onion](#research-only-onion)
- [Cross-cutting (every phase)](#cross-cutting-every-phase)
- [2.0 release checklist](#20-release-checklist)

---

## 1.0 baseline (already shipped)

- [x] PostgreSQL URL frontier with states, priority, `next_fetch_at`, `lease_until`, `failure_count` (`crawler/frontier/`, `crawler/scheduler/`)
- [x] `skip_locked` claiming, retry backoff, recovery of expired leases (`crawler/scheduler/repository.py`, `crawler/worker/recovery.py`)
- [x] robots.txt with status-aware handling and Crawl-delay (`crawler/policy_and_politeness/robots_policy.py`, `robots_rules.py`)
- [x] Per-host and shared politeness, `Retry-After` parsing, 429/5xx backoff (`politeness_policy.py`, `shared_politeness.py`, `policy_coordinator.py`)
- [x] DNS/IP safety policy and redirect policy (`dns_policy.py`, `redirect_policy.py`)
- [x] Honest user agent `DevelopersEyeBot` (`config/crawler.py`)
- [x] Source registry, sitemap discovery, RSS/Atom feeds, JSON API ingestion (`crawler/seed/`, `crawler/parser/`)
- [x] HTML text, links and metadata extraction (`crawler/parser/html/`)
- [x] URL normalization, scope and depth limits (`crawler/frontier/urls.py`, `scope.py`)
- [x] SHA-256 content fingerprint labelling each fetch new / updated / unchanged (`crawler/processing/fingerprint.py`, `crawler/worker/jobs/utility.py`)
- [x] Accepts `304 Not Modified` responses (`crawler/worker/jobs/jobs.py`)
- [x] Indexer worker with sharding, heartbeats and vocabulary rebuild (`indexer/`)
- [x] Telemetry, monitoring and reporting (`crawler/worker/telemetry.py`, `monitoring.py`, `reporting.py`)
- [x] Benchmarks (`tests/benchmarks/`)

---

## Phase 0: Groundwork

Get the repo ready so 2.0 work doesn't fight the 1.0 layout.

### 0.1 Repo independence
- [x] Put Drishti's database models in `db/models/`
- [x] Migrate crawler, indexer, vocabulary, and worker monitoring tables with Drishti's Alembic baseline
- [x] Remove the `backend` path dependency from `pyproject.toml`
- [x] Update the README "Getting started" for a standalone clone
- **Done when:** `git clone` + `poetry install` + `alembic upgrade head` + `pytest` work in this repo with no Developer's Eye checkout.

#### December 3 checklist

Drishti is a multipurpose crawler and indexer. Developer’s Eye is one integration. The first milestone is to run Drishti independently with its own PostgreSQL database.

- [x] Migrated the local test database and ran 736 tests and 37 subtests using .env.local.
- [x] Ran a live crawl on the local runtime database. The Python documentation returned HTTP 200 and the worker saved a document.
- [x] Inventory the crawler and indexer tables, migrations, and remaining backend imports, including monitoring and reporting.
- [x] Move Drishti-owned models, database settings, session setup, and Alembic migrations into Drishti. Include indexer vocabulary and monitoring tables.
- [x] Remove the backend path dependency, regenerate the lockfile, and document standalone setup.
- [x] Verify install, migration, pytest, and a live crawl plus indexing in a clean checkout without Developer’s Eye installed.
- [x] Give Developer’s Eye a separate read connection for search and dashboards. Route writes to Drishti-owned data through Drishti and rehearse the cutover on a copy before switching.

### 0.2 CI
- [x] GitHub Actions runs Ruff, Pyright, `pytest tests/crawler`, and `pytest tests/indexer` with `pytest-asyncio` ([log](0-project-log/groundwork/groundwork-0.2-ci.md))
- [x] Postgres service container for the integration tests
- [x] Secret scanning (copy `secret-scanning.yml` from Developer's Eye)
- [x] Audit locked runtime dependencies with `pip-audit`
- [x] Status badge in the README
- [x] Make the checks required on `main` ([active GitHub ruleset](https://github.com/nishchup489-afk/drishti/rules/29151411))
- **Done when:** PRs into `main` automatically run both suites and all five required jobs pass before merge. The crawler suite excludes the live-web smoke test.

### 0.3 Benchmark harness — provisionally complete
- [x] Use the one-hour live crawl as a provisional estimate. It fetched 6,543 pages and stored 6,411 documents across 10 sources. At the same rate, that projects to 157,032 pages fetched per day and 153,864 documents stored per day.
- [x] Script to re-run the baseline (`tests/benchmarks/`) against `fake_web_load.py` ([log](0-project-log/groundwork/groundwork-0.3-baseline-harness.md))
- **Deferred** — Report both daily rates in the harness, run separate one-hour and 24-hour synthetic benchmarks, and record the 1.0 baseline in `docs/benchmarks/1.0-baseline.md` with pages/hour, success rate, workers, RAM per worker, Postgres round trips per page and DB size per 100k docs.

### 0.4 Record types
- [x] Define versioned, immutable record types: `FetchRecord`, `ParsedDocument`, `Version`, `Change`
- [x] Each record carries `schema_version`
- [x] Put them in one module (`crawler/records.py`) with tests ([log](0-project-log/groundwork/groundwork-0.4-record-types.md))
- **Done when:** fetch, parse and write stages pass these records instead of ad-hoc dicts.

### 0.5 Crawl priority
- [x] Call `calculate_priority()` from `_create_discovered_targets()` so discovered URLs stop defaulting to 0
- [x] Inlink boost: `ON CONFLICT ... DO UPDATE SET priority = priority + k` in the enqueue upsert, only on queued rows
- [x] `claim_targets` claims a host's targets by priority, with depth only breaking ties
- [x] Offline and database tests for all three ([log](0-project-log/groundwork/groundwork-0.5-crawl-priority.md))
- **Done when:** a repeat-discovered or reference page is claimed ahead of a plain page at the same host.

### 0.6 Write path
- [x] Batch frontier and document writes: multi-row upserts for documents and targets, batched `executemany` for events (`COPY` deferred; see the log)
- [x] Cut Postgres round trips per page from about 6 to 2 or fewer: 5 → 2 transactions, 25 → 15 statements ([log](0-project-log/groundwork/groundwork-0.6-write-path.md), [ADR-0056](docs/worker-runtime/ADR-0056-two-transactions-per-page.md))
- **Done when:** a test fails if a successful page uses more than 2 transactions.

---

## Phase 1: History

The core of 2.0: Drishti stops overwriting pages and starts remembering them.

Done: 1.1, 1.2, 1.3, 1.4 and 1.5. Order of the rest: 1.6, 1.7, 1.8, then the exit criteria.

### 1.1 Conditional GET

[Project log on HTTP validators and content fingerprints](0-project-log/M1/1.1/etag-and-last-modified.md)

- [x] Add `etag` and `last_modified_at` columns on the crawl target ([ADR-0058](docs/fetcher/ADR-0058-conditional-get-validators-on-the-target.md))
- [x] Save `ETag` and `Last-Modified` from every parsed `200` that was not redirected
- [x] Send `If-None-Match` / `If-Modified-Since` on revisits (`crawler/fetcher/fetch.py`)
- [x] On 304: skip parse/process, update `last_fetched_at`, and record outcome `not_modified`
- [x] Handle servers that send a 200 with identical content (fall back to the content hash)
- [x] Handle weak ETags (`W/"..."`)
- [x] Metric: share of revisits that return 304, in the crawler report
- [x] Tests: 304 path, missing validators, changed ETag, weak ETag, server ignoring the headers
- [x] Download a page in full if its last full download is 15 days old or older, even if the server would answer 304 ([ADR-0059](docs/fetcher/ADR-0059-verify-unchanged-answers-with-full-downloads.md))
- [x] Check on real sites whether 304 answers are right: 56 of 56 were, but no page changed during the test ([EXP-0012](docs/fetcher/EXP-0012-trust-in-304-answers.md))
- [x] Synthetic recrawl of 400 unchanged pages: 400 returned 304, and body bytes fell from 1,124,680 on the Phase 0 code to 0
- **Done when:** on a recrawl of unchanged pages, a measurable share returns 304, and bytes downloaded drop against the Phase 0 baseline.

### 1.2 Raw page storage (WARC)

[Project log](0-project-log/M1/1.2/raw-page-storage.md) · [ADR-0060](docs/document-writer/ADR-0060-raw-responses-in-warc-files.md)

- [x] Add FastWARC as a dependency, and `warcio` for the tests
- [x] Write each fetch as a WARC `response` record with the request, headers, body and timing
- [x] Write a WARC `revisit` record for 304s and unchanged content
- [x] Rotate WARC files by size (e.g. 1 GB) and gzip them
- [x] Store a pointer on the attempt: `warc_file`, `warc_offset`, `warc_length`
- [x] Sync each record and the name of each new file to disk before the database points to it
- [x] Download a page again if its stored original is missing or damaged
- [x] Retention: delete an original 30 days after a newer one replaced it (`drishti raw clean`)
- [x] CLI to read one record back by URL + timestamp (`drishti raw show`)
- [x] Tests: write → read round-trip, rotation, corrupt or truncated file handling
- **Deferred** — Storage target behind an interface, with an S3-compatible one. Originals stay on the local disk for now.
- **Done when:** any stored version can be traced back to its exact raw response, as long as `drishti raw clean` has not deleted it.

### 1.3 Replay

[Project log](0-project-log/M1/1.3/replay-preview.md) · [ADR-0063](docs/document-writer/ADR-0063-preview-what-todays-parser-would-change.md) · [ADR-0064](docs/document-writer/ADR-0064-save-replayed-text-only-for-parser-changes.md)

- [x] Part 1: `drishti replay [url]` runs Parse → Process on the newest saved originals with no network access, and shows what would change without saving it. `--cores` sets how many processor cores it uses
- [x] Part 2: `drishti replay --apply` saves the changed text as a new version, if a newer parser is the only reason for the change
- [x] Record `extractor_version` on every new version (done in 1.4)
- [x] `extractor_version` on every document: not needed. A document's text equals its newest version, which has it
- [x] Test: replaying the same originals twice gives identical output
- [x] First parser fix that uses it: the rows of data tables stay in one line, `EXTRACTOR_VERSION` 2 ([log](0-project-log/M1/1.3/table-headers.md) · [ADR-0065](docs/parser/ADR-0065-join-only-the-rows-of-data-tables.md))
- **Done when:** changing the extractor and re-running it over stored WARCs needs zero new fetches.

### 1.4 Page versions

[Project log](0-project-log/M1/1.4/page-versions.md) · [ADR-0061](docs/document-writer/ADR-0061-keep-every-version-of-a-pages-text.md)

- [x] New table `document_version`: `id`, `document_id`, `version_no`, `fetched_at`, `content_hash`, `title`, `description`, `body`, `metadata`, `extractor_version`, `crawl_attempt_id` (the attempt says where the original is)
- [x] `document` keeps pointing to the latest version (fast search path unchanged)
- [x] When the text changed, insert a new version; otherwise insert nothing (only update the fetch time)
- [x] Unique constraint `(document_id, version_no)`
- [x] Indexes for "versions of URL X" and "versions in time range"
- [x] Retention policy: keep all versions
- [x] CLI to list the versions of a page: `drishti versions <url>`
- [x] Backfill: the current document row becomes version 1
- [x] Migration tested up and down
- [x] Tests: new → v1, updated → v2, unchanged → no new row, concurrent writers don't create duplicate version numbers
- **Done when:** for any URL you can list every version with its timestamp.

### 1.5 Diffs

[Project log](0-project-log/M1/1.5/show-page-changes.md) · [ADR-0062](docs/document-writer/ADR-0062-show-changes-and-hide-only-certain-noise.md)

- [x] Text diff between any two versions, line by line
- [x] Show for each change if it is a heading, text, a table or code, and the heading above it
- [x] Noise filters: "last updated" and publication dates, copyright years, view and comment counts, relative times such as "3 days ago", spacing. The parser already removes forms (with CSRF tokens), footers, and cookie banners and ads with common class names
- [x] CLI: `drishti changes` lists the pages that changed recently, with the same filters
- [ ] Known fault: if a table row is split and the line before is only `|`, a changed count in it is hidden as noise
- [x] Try the noise filters on real pages: 86 pairs of older copies, and 2 changes to the rules ([EXP-0014](docs/document-writer/EXP-0014-noise-rules-on-real-pages.md))
- [x] New table `change`: `document_id`, `from_version`, `to_version`, `detected_at`, `crawl_target_id`, `kind`, lines added and removed, noise rules. The diff is computed when needed. `region` is left out until something needs it ([ADR-0066](docs/document-writer/ADR-0066-one-row-for-each-change.md))
- [x] The indexer fills the table while a crawl runs
- [x] Changes that are only noise or spacing get a row of the kind `small`, which is hidden by default. Without a row, they would be compared again and again
- [x] CLI: `drishti diff <url> --from <v> --to <v>`
- [x] Tests: golden pairs of pages with expected diffs, including noise-only pairs
- **Done when:** a real docs page edit shows up as a clean, readable diff, and a timestamp-only edit shows nothing.

### 1.6 Adaptive recrawl

[Plan](universal/1.6_plan.md)

- [ ] Simulation test: synthetic pages with known change rates. Compare missed changes and visits of the fixed interval, the step rule and the estimate
- [ ] Counters for each target: `checks`, `changes`, `last_changed_at` and its own interval
- [ ] Step rule: half the interval after a real change, one and a half times after none, between 6 hours and 30 days
- [ ] Replace the fixed `crawl_interval_seconds` in `crawler/scheduler/repository.py` with the interval of the target
- [ ] Rotating ads do not shorten the interval
- [ ] Estimated change rate for targets with enough data, if the simulation is for it
- [ ] Read `lastmod` from sitemaps, and visit a page soon if its date is newer than the last visit
- [ ] Visit sitemaps with dates once a day
- [ ] Limits for a single source (e.g. pricing pages at least every 6h, archive pages at least every 30d)
- [ ] Document the formula and trade-off in `docs/scheduler-and-leases/`
- **Done when:** on the simulation, adaptive scheduling catches at least as many changes as fixed scheduling with fewer fetches, and the numbers are published.

### 1.7 Crawl definitions in config files
- [ ] YAML/TOML job file format (see README draft): `job`, `seeds`, `scope`, `politeness`, `revisit`, `fetch`, `versions`, `storage`, `budget`
- [ ] Pydantic (or similar) schema with clear error messages
- [ ] `drishti validate <job.yaml>` command
- [ ] `drishti run <job.yaml>` command
- [ ] Save the job file's hash with every crawl it produces (reproducibility)
- [ ] Map the current Python constants in `config/crawler.py` and `config/fetcher.py` onto config fields; constants become defaults
- [ ] Example job files in `examples/`
- [ ] Rule: config controls crawl **policy**; extraction **logic** stays in code
- **Done when:** a new crawl is set up by writing a file, not by editing Python.

### 1.8 Plugin architecture

[Mission](universal/1.8_mission.md) · [Plan](universal/1.8_plan.md) · [Exit gate](universal/1.8_exitgate.md)

- [ ] Implement all five `typing.Protocol` interfaces: `Fetcher`, `Parser`, `Extractor`, `ChangeClassifier` and `StorageSink`
- [ ] Adapt HTTP, HTML, RSS/Atom, sitemap, JSON, extraction, change classification and the PostgreSQL writer
- [ ] Discover pip-installed packages through Python entry points. Enable trusted plugins only, in process. Check plugin API version 1 before running
- [ ] Select by explicit TOML override, then highest matching priority. Reject unresolved ties
- [ ] Ordered fetch middleware for permitted headers, metrics, inspection, rejection and derived content. Core owns policy, frontier, leases and retries
- [ ] Record selected plugins and versions. Use the same dispatch for live parsing and offline replay. Require explicit reprocessing for upgrades
- [ ] Report failures per item and continue unrelated work. Stop on invalid required setup
- [ ] Keep PostgreSQL authoritative. Deliver optional outputs after commit with durable retries and stable delivery keys
- [ ] `drishti plugins list`, `drishti plugins info NAME` and `drishti plugins check`
- [ ] External examples in `examples/plugins/` with tests. Start with Markdown, then products, jobs, research articles and real estate
- [ ] `docs/plugins.md` explains how to write, register, trust, select, test and upgrade a plugin
- **Done when:** a separate package adds a parser without core edits, all five interfaces work, and the plugin exit gate passes.

### Release 0.2.0

[Test results](docs/worker-runtime/EXP-0013-page-history-on-real-sites-and-crawl-speed.md). The release contains 1.1 to 1.4 and the first half of 1.5. Phase 1 is not finished with it.

- [x] Fresh install, and an upgrade of a 0.1.0 database with 20,000 pages
- [x] Real crawl of six sites, killed in the middle and continued, then crawled again
- [x] Every `drishti` command on the crawled pages
- [x] Speed compared with 0.1.0
- [ ] Tag and release on GitHub

### Phase 1 exit criteria
- [ ] All 1.1–1.8 done with tests
- [ ] A real job (e.g. 50 docs sites) runs for 7 days and produces versions and diffs
- [ ] Before/after benchmark vs Phase 0 baseline published
- [ ] Engineering blog post: "How Drishti remembers the web"

---

## Phase 2: Quality

### 2.1 Near-duplicate detection
- [ ] 64-bit SimHash over normalized text (shingles)
- [ ] Hamming-distance lookup (bucketed by bands for speed)
- [ ] Mark near-duplicates and link them to a canonical document; don't index them twice
- [ ] Threshold set by testing on a labelled sample
- [ ] Tests: identical, near-identical (boilerplate change), and unrelated pages
- **Done when:** mirror and print-version pages collapse into one result.

### 2.2 Block detection and classification
- [ ] Classify outcomes: `ok`, `not_modified`, `blocked_403`, `payment_required_402`, `rate_limited_429`, `challenge_page`, `captcha`, `soft_block` (200 with an "access denied" body), `geo_blocked`, `legal_451`
- [ ] Challenge-page detector (known markers plus a too-short body that differs from previous versions)
- [ ] On a block: back off the host, record the reason, surface it in reports. **No evasion.**
- [ ] Per-host block-rate metric and alert
- [ ] Tests with saved fixtures of each block type
- **Done when:** a reports page lists blocked hosts with their reason, and a challenge page is never stored as content.

### 2.3 PDF parsing
- [ ] PDF parser plugin (e.g. pypdf / pdfminer.six; evaluate one layout-aware option)
- [ ] Run in an isolated subprocess with hard memory and wall-clock limits
- [ ] MIME and size guards before parsing
- [ ] Keep page boundaries and page numbers; store page-level text
- [ ] Extraction warnings (scanned/no text layer, encrypted, truncated)
- [ ] OCR as an optional, separate plugin (not default)
- [ ] Tests: normal, huge, malformed, scanned, encrypted PDFs; a parser crash must not stall the worker
- **Done when:** a 500 MB or malformed PDF times out cleanly without blocking other URLs.

### 2.4 Headless browser fallback
- [ ] Browser fetcher plugin (Playwright), disabled by default
- [ ] Render-on-detect rules: empty main content, framework markers, `<noscript>` warnings
- [ ] Per-job `browser_fallback: never | auto | always`
- [ ] Block images, fonts and media in the browser
- [ ] Recycle browser contexts every N pages; hard memory cap per browser
- [ ] Metric: share of fetches rendered, render-seconds
- **Done when:** a JS-only docs site gets real content while static sites never start a browser.

### 2.5 Structured data
- [ ] JSON-LD extractor (extend `crawler/parser/structured.py`)
- [ ] Microdata / RDFa (lower priority)
- [ ] OpenGraph and Twitter card metadata
- [ ] Store as structured metadata on the version
- [ ] Tests with real-world fixtures
- **Done when:** a product or article page's structured fields are searchable.

### 2.6 llms.txt and ai.txt
- [ ] Fetch and parse `/llms.txt` and `/ai.txt` alongside robots.txt
- [ ] Store a policy snapshot per fetch: robots.txt hash, AI directives, timestamp
- [ ] Report: which hosts restrict which agents
- **Done when:** every stored version records the access policy that applied when it was fetched.

### 2.7 Extraction quality tests
- [ ] Golden set: 100+ pages (docs, blogs, changelogs, marketing pages) with hand-labelled main content
- [ ] Metrics: main-content recall, boilerplate leakage, heading/table preservation
- [ ] Runs in CI; a drop beyond a threshold fails the build
- [ ] Extraction contracts per source: expected fields, alert when null rates jump (drift)
- [ ] Publish results in `docs/benchmarks/extraction.md`
- [ ] Fix the known faults of the HTML parser, together if possible, because each new text needs a new `EXTRACTOR_VERSION`:
  - [ ] `<br>` inside `<pre>` is lost, so lines of code are joined
  - [ ] All text inside a `<form>` is lost, also if the whole page is one form
  - [ ] Text in `<aside>` is lost, for example a note
  - [ ] Without `<main>`, only the first `<article>` is read
  - [ ] `figcaption`, `summary` and `details` are joined with the text after them
  - [ ] Headings with code in them get a wrong space in the list of headings, and the `¶` of a permalink stays
- **Done when:** extraction quality is a number that CI defends.

### 2.8 Change classification
- [ ] `ChangeClassifier` plugin: `cosmetic`, `content`, `deprecation`, `breaking`, `pricing/limits`, `removed_page`
- [ ] Rule-based first (keywords, regions, numeric changes); optional LLM classifier behind a plugin
- [ ] Labelled test set
- **Done when:** "show breaking changes this week" returns sensible results.

### 2.9 Cost and budget tracking
- [ ] Per-crawl counters: requests, bytes, render-seconds, parse-seconds, storage bytes
- [ ] Budget caps in job config (`max_pages`, `max_bytes`, `max_render_seconds`); crawl stops cleanly at the cap
- [ ] Estimated $ cost (configurable unit prices)
- **Done when:** every crawl report shows what it cost, and a budget cap is never exceeded.

### 2.10 Vector search
- [ ] Review the existing `indexer/vector.py` and its tests
- [ ] pgvector column and index (HNSW) for chunk embeddings
- [ ] Heading-aware chunking
- [ ] Embedding model choice documented (local, free)
- [ ] Hybrid retrieval: BM25 + vector, evaluated on the existing relevance metrics
- **Done when:** hybrid search beats BM25 alone on the evaluation set, or the README says it didn't.

### 2.11 Developer-facing API
- [ ] `GET /fetch?url=` → clean content + provenance (on demand)
- [ ] `GET /versions?url=` and `GET /diff?url=&from=&to=`
- [ ] `GET /changes?since=&type=&host=`
- [ ] Every response includes provenance: `fetched_at`, `fetcher`, `status`, `content_hash`, raw pointer, `extractor_version`
- [ ] OpenAPI spec, API keys, rate limits
- **Done when:** a RAG pipeline can pull fresh, versioned content with provenance in one call.

### 2.12 Inspect view
- [ ] `/inspect?url=` page: fetch tier (HTTP or browser), status, latency, block class, policy snapshot, version list, latest diff
- **Done when:** every search result links to a page explaining exactly how it was crawled.

### Phase 2 exit criteria
- [ ] All 2.1–2.12 done with tests
- [ ] Extraction and dedup numbers published
- [ ] Blog post on extraction quality or change classification

---

## Phase 3: Scale

### 3.1 Adaptive concurrency
- [ ] Worker reads available CPU and memory (container-aware: cgroup limits, not host totals)
- [ ] Scale concurrency up/down within `[min, max]` based on CPU, memory and error rate
- [ ] Per-host limits always win over worker concurrency
- **Done when:** the same worker command runs well on a laptop and on an Oracle VM without hand-tuning.

### 3.2 Multi-node workers (trusted machines only)
- [ ] Worker identity: `node_id`, version, capabilities (browser yes/no, PDF yes/no, memory)
- [ ] Workers lease from a central frontier over an API (not direct DB access)
- [ ] Capability-aware leasing (browser-needing URLs go only to browser-capable nodes)
- [ ] Node heartbeat, auto-release of leases from dead nodes
- [ ] Every fetch record carries `node_id`
- [ ] Run on two machines you control (e.g. Oracle VM + laptop)
- **Done when:** killing a node mid-crawl loses zero URLs and the crawl finishes on the other node.

### 3.3 Global politeness across nodes
- [ ] Per-host rate limits enforced centrally, not per node
- [ ] Shared robots.txt cache
- [ ] Test: two nodes never exceed the per-host limit together
- **Done when:** adding nodes makes the crawl faster overall but never hits any single host harder.

### 3.4 Control panel
- [ ] Read-only first: frontier size by state, crawl rate, nodes and heartbeats, blocked hosts, recent changes, budget usage
- [ ] Then controls: pause/resume a job, pause a host, drain a node, re-queue failures
- [ ] Auth for controls
- **Done when:** you can run and debug a crawl from the panel without SQL.

### 3.5 URLFrontier-compatible API
- [ ] Implement the URLFrontier gRPC API on top of Drishti's Postgres frontier
- [ ] Conformance tests against the URLFrontier test suite (if available)
- [ ] Docs: using Drishti's frontier from another crawler
- **Done when:** an external URLFrontier client can push and lease URLs from Drishti.

### 3.6 Link-based crawl scoring
- [ ] Store a link graph (`edges(src, dst)` in Postgres or Parquet; no graph database)
- [ ] Nutch-style scoring (e.g. OPIC) to prioritize which URLs to fetch next
- [ ] Combine with change rate and source priority in `crawler/scheduler/priority.py`
- **Done when:** a focused crawl with a fixed budget reaches more relevant pages than FIFO.

### 3.7 Indexer compression
- [ ] Measure current index and table size per 100k documents
- [ ] Compress stored bodies and versions (zstd), and store diffs instead of full copies where cheaper
- [ ] Evaluate whether a custom inverted index is worth it vs Postgres full-text search (write up the decision)
- **Done when:** storage per 100k docs drops measurably with no search-quality loss.

### 3.8 Visit budget
- [ ] A maximum number of visits for each day, for the whole crawl
- [ ] Give the visits to the pages where they find the most changes, from the estimated change rates of 1.6
- [ ] Every page keeps a longest interval, so that none is forgotten
- [ ] Test in the simulation of 1.6 with more due pages than visits
- **Done when:** with the same number of visits, more changes are found than with 1.6 alone.

### 3.9 Sandboxed plugins
- [ ] Isolate untrusted code from the host, credentials, network, other jobs and the frontier. Keep mandatory policies in core
- [ ] Enforce time, memory and output limits and report failures without stopping other jobs
- **Done when:** isolation and recovery tests pass before accepting untrusted plugins.

### 3.10 Replaceable document storage
- [ ] Allow another primary document store while core retains ownership of leases, scheduling and the frontier
- [ ] Define consistency, version identity, migration, rollback, replay and recovery across stores
- **Done when:** the same history and recovery suite passes with PostgreSQL and a second document store.

### 3.11 Free local crawling and paid cloud crawling
- [ ] Keep local crawling free and independent of a cloud account, subscription or billing service
- [ ] Make hosted execution an explicit choice under a paid plan. Show where a job runs and what data leaves the device
- [ ] Use 2.9 accounting for hosted usage and plan limits. Isolate customer jobs and storage. Decide pricing and quotas separately
- **Done when:** a local job runs without cloud access, hosted jobs enforce plan limits, and a billing failure cannot interrupt local crawling.

### 3.12 Desktop compatibility and updates
- [ ] Show the required app and plugin API versions. Offer an automatic update or require an update by a published deadline. Set the grace period and offline policy before rollout
- [ ] Preserve local job files, originals and history. Apply updates between runs and provide recovery for failed updates
- **Done when:** an outdated install gets a clear deadline and tested update path. A failed update preserves data and local access without requiring payment.

### Phase 3 exit criteria
- [ ] All 3.1–3.12 done with tests
- [ ] Multi-node benchmark published (throughput vs nodes)

---

## Phase 4: Open network

Public contributor nodes. Only start once Phases 1–3 are solid.

### 4.1 Identity and trust
- [ ] Contributor accounts and node keys
- [ ] Signed submissions (each fetch result signed by its node key)
- [ ] Contributor terms: what they agree to crawl, and their responsibilities

### 4.2 Verification
- [ ] Spot-check verification: re-fetch a random sample of submitted pages from a trusted node and compare hashes
- [ ] Trust score per node; lower trust → more spot-checks; failures → quarantine
- [ ] Never let one untrusted node be the only source for a document

### 4.3 Abuse controls
- [ ] Central allowlist of crawl scopes; nodes can't add arbitrary targets
- [ ] Per-node rate caps; global politeness still applies
- [ ] Kill switch per node and globally
- [ ] Abuse report channel for site owners (contact in the user agent string)

### 4.4 Throughput
- [ ] BUbiNG-style high-throughput frontier work, only if measurements show the frontier is the bottleneck

### Phase 4 exit criteria
- [ ] A poisoned-submission test is caught by verification
- [ ] Site-owner opt-out honoured network-wide within a set time
- [ ] Public contributor guide

---

## Research only: .onion

**Not part of any release.** Nothing in this section starts until the legal gate is passed.

- [ ] **Gate:** written legal review covering fetching, storing and indexing hidden-service content
- [ ] If approved, write a design doc first: hand-checked allowlist only, metadata only (no page bodies stored), off by default, separate deployment
- [ ] No code merged into `main` before the design doc is approved

---

## Cross-cutting (every phase)

### Testing
- [ ] Unit tests for every new module
- [ ] Postgres integration tests for every schema change
- [ ] Fault tests: DB down, worker killed, disk full, malformed responses
- [ ] Coverage reported in CI

### Observability
- [ ] New stages emit metrics (counts, durations, errors)
- [ ] Structured logs with `job_id`, `target_id`, `node_id`
- [ ] Crawl report includes new outcome types (304s, blocks, versions created, changes detected)

### Security and safety
- [ ] DNS/IP safety policy applies to every fetcher plugin, including the browser
- [ ] Size and time limits on every parser
- [ ] No secrets in config files; use env vars
- [x] Dependency audit in CI (`pip-audit`)

### Documentation
- [ ] Each feature gets a page in `docs/` (what, why, trade-offs)
- [ ] Every schema change gets an entry in a changelog
- [ ] README status markers (✅ / 🛠) updated when features ship
- [ ] `CONTRIBUTING.md` in this repo

---

## 2.0 release checklist

- [ ] Phases 1 and 2 complete (Phases 3–4 can follow in 2.x releases)
- [ ] All tests green in CI
- [ ] Migrations tested on a copy of production data
- [ ] Benchmarks published: throughput, 304 rate, extraction quality, dedup rate, freshness vs fetch budget
- [ ] README and docs updated; nothing listed as shipped that isn't
- [ ] Example job files work from a clean clone
- [ ] `CHANGELOG.md` with upgrade notes from 1.0
- [ ] Tagged release `v2.0.0` with release notes
- [ ] Developer's Eye running on 2.0 in production
- [ ] Launch post (portfolio, dev.to, Hashnode)
