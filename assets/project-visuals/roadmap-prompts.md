# Image generation prompts

Method: built-in `image_gen.imagegen`; eight separate generated PNG posters.

Page 08 received a built-in edit after visual review: preserve the full layout and content; correct the snapshot year from 2028 to 2026; replace the SECURITY & SAFETY header badge SHIPPED with ONGOING; retain the inner shipped dependency-audit line. Only the corrected image is included in the final set.

## Shared specification

Use case: infographic-diagram.
Create one polished, information-rich roadmap poster, portrait orientation, very high resolution. Crisp editorial information design with a warm off-white background, dark navy type, restrained teal for SHIPPED, amber for CURRENT or PROVISIONAL, slate blue for PLANNED. Sharp clear sans-serif typography, thin rules, generous margins, aligned cards, small technical line icons. Prioritize text legibility over decoration. Use no decorative filler, no fake UI, no watermark. Preserve every numbered milestone, all technical facts and acceptance gates in the provided content. Text should be typeset accurately, compact but readable. This is one page in a coherent eight-page set; add page number and source footer. Do not invent dates, delivery estimates, progress percentages, shipped capabilities, or additional roadmap tasks. 'Current' refers to local repository commit ec22791, latest commit 25 Dec 2026. Planned commands are future interfaces.

Each page uses a grid of numbered cards, concise bullets, and highlighted acceptance gates. Preserve all content.

## 01-overview-and-groundwork

DRISHTI 2.0
COMPLETE ROADMAP / 01 OF 08
A polite crawler and indexer that will remember the web.
Snapshot: local checkout ec22791 · latest commit 25 Dec 2026

THE PATH
1.0 BASELINE — SHIPPED
0 GROUNDWORK — COMPLETE WITH BENCHMARK FOLLOW-UP
1 HISTORY — CURRENT · 1.1 shipped; 1.2–1.8 planned
2 QUALITY — PLANNED · 2.1–2.12
3 SCALE — PLANNED · 3.1–3.7
4 OPEN NETWORK — PLANNED · 4.1–4.4
Sequence is dependency order, not a dated schedule.
2.0 requires History + Quality. Scale and Open Network can follow in 2.x.
Scope rule: build a feature when a real crawl job needs it.

1.0 / WHAT EXISTS
• PostgreSQL URL frontier: priority, due times, leases, failure counts; SKIP LOCKED claims, retry backoff and expired-lease recovery.
• robots.txt and Crawl-delay; per-host and shared politeness; Retry-After and 429/5xx backoff.
• DNS/IP and redirect safety; honest DevelopersEyeBot identity.
• Source registry; sitemaps, RSS/Atom and JSON APIs; HTML text, links and metadata.
• URL normalization, scope/depth limits; SHA-256 labels new / updated / unchanged; 304 handling.
• Separate indexer: sharding, heartbeats, vocabulary rebuild; telemetry, reports and benchmarks.

PHASE 0 / GROUNDWORK
0.1 REPO INDEPENDENCE — DONE
Drishti-owned db/models and Alembic baseline; no backend dependency; standalone clone/install/migrate/test/crawl/index verified. Developer's Eye read-connection handoff rehearsed.
Gate: runs without a Developer's Eye checkout.
0.2 CI — DONE
Ruff, Pyright, crawler/indexer tests, PostgreSQL integration, secret scanning, dependency audit, badge and required main checks.
Gate: all five required jobs pass before merge; default suite excludes live-web smoke tests.
0.3 BENCHMARK HARNESS — PROVISIONAL
One-hour observation: 6,543 pages fetched; 6,411 documents stored; 10 sources. Projected daily rates: 157,032 fetched / 153,864 stored. These are projections, not a 24-hour measurement.
Deferred: daily-rate harness fields; separate 1h and 24h synthetic runs; published 1.0 baseline with throughput, success, workers, RAM, DB round trips and size/100k docs.
0.4 RECORD TYPES — DONE
Immutable FetchRecord, ParsedDocument, Version, Change; schema_version; tested stage contracts. Records do not mean persistent history tables exist.
0.5 CRAWL PRIORITY — DONE
Discovered URLs get priority; repeat inlinks boost queued targets; host claims use priority before depth. Offline and DB tests.
0.6 WRITE PATH — DONE
Batched document/frontier upserts and event writes. Successful-page budget: 5 → 2 transactions; 25 → 15 SQL statements. COPY deferred.
Gate: integration test enforces at most 2 transactions.

CURRENT EXTRA
Read-only terminal monitor is shipped; the control panel remains Phase 3.4.

SOURCE: CHECKLIST.md · README.md · Groundwork release log
Local roadmap snapshot; unchecked milestones are planned.

## 02-history-capture-replay-and-versions

DRISHTI 2.0 / HISTORY
CAPTURE, REPLAY & VERSIONS / 02 OF 08
Phase 1 is current. Only 1.1 is shipped; all other cards on this page are planned.
Snapshot: local checkout ec22791 · latest commit 25 Dec 2026

1.1 CONDITIONAL GET — SHIPPED
• Persist etag and last_modified_at on each crawl target.
• Save ETag / Last-Modified from parsed, non-redirected 200 responses.
• Send If-None-Match / If-Modified-Since on revisits; preserve weak ETags.
• On 304: skip parse/process, update last_fetched_at and report not_modified.
• When a server ignores validators or returns identical content with 200, compare the content fingerprint.
• Report the share of revisits returning 304.
• Tests cover 304, missing validators, changed/weak ETags and ignored headers.
MEASURED GATE: synthetic recrawl, 400 unchanged pages / 40 hosts / 2 workers: 400 returned 304; page-body bytes 1,124,680 → 0.
This is a synthetic best case. Headers excluded; real-site 304 share remains unmeasured.

1.2 RAW PAGE STORAGE / WARC — PLANNED
• Add warcio or equivalent.
• Archive fetches as WARC response records: request, headers, body and timing.
• Use WARC revisit records for 304 and unchanged content.
• Rotate by size, for example 1 GB; gzip files.
• Persist warc_file, warc_offset and warc_length on an attempt or version.
• Storage interface: local filesystem first; S3-compatible storage second.
• Configure raw retention by days or versions.
• CLI reads a record by URL + timestamp.
• Tests: write/read round-trip, rotation, corrupt and truncated files.
DONE WHEN: every stored version traces to its exact raw response.

1.3 REPLAY — PLANNED
• Proposed CLI: drishti replay --from-warc <file> --parser html-v2
• Re-run Parse → Process → Write with zero network access.
• Store extractor_version on each document and version.
• Test that replaying the same WARC twice produces identical output.
DONE WHEN: a changed extractor reprocesses stored WARCs without fetching again.

1.4 PAGE VERSIONS — PLANNED
• New document_version table: id, document_id, version_no, fetched_at, content_hash, title, body, metadata, extractor_version, raw pointer, previous_version_id.
• Keep document pointing to the latest version for fast search.
• Updated content creates a version. Unchanged content only updates fetch time.
• Unique (document_id, version_no); indexes by URL/document and time range.
• Define retention: all versions, or a bounded policy such as N + monthly history.
• Backfill current document rows as version 1.
• Test Alembic upgrade and downgrade.
• Tests: new → v1; updated → v2; unchanged → no row; concurrent writers cannot duplicate version numbers.
DONE WHEN: every URL's versions can be listed with timestamps.

DEPENDENCY FLOW
Conditional requests → raw archive → offline replay → persistent versions.
Milestone numbering and phase order follow the repository checklist.

SOURCE: CHECKLIST.md 1.1–1.4 · ADR-0058 · History 1.1 project log
Planned CLI syntax is not a shipped API.

## 03-history-diffs-scheduling-and-extension

DRISHTI 2.0 / HISTORY
DIFFS, SCHEDULING & EXTENSION / 03 OF 08
All milestones on this page are PLANNED.
Snapshot: local checkout ec22791 · latest commit 25 Dec 2026

1.5 DIFFS
• Compare consecutive versions at line or block level.
• Segment headings, paragraphs, tables and code; diff by region.
• Filter timestamps, cookie banners, last-updated footers, rotating ads and CSRF tokens.
• New change table: id, document_id, from_version, to_version, detected_at, diff stored or computed, added/removed size, region.
• Whitespace-only and noise-only updates create no change row.
• Proposed API/CLI: drishti diff <url> --from <v> --to <v>
• Golden pairs test content edits and noise-only changes.
DONE WHEN: a real docs edit yields a readable diff; a timestamp-only edit yields nothing.

1.6 ADAPTIVE RECRAWL
• Track per-target checks, changes, last_changed_at and estimated change rate.
• Shorten the interval after a change; lengthen after no change; clamp to min/max.
• Replace the fixed crawl_interval_seconds with the adaptive value.
• Per-source overrides: for example pricing minimum 6h or archives maximum 30d.
• Simulate known change rates; measure missed changes against fetches spent.
• Document the formula and trade-off in scheduler-and-leases docs.
DONE WHEN: published simulation catches at least as many changes as fixed scheduling with fewer fetches.

1.7 CRAWL DEFINITIONS
• YAML/TOML job schema: job, seeds, scope, politeness, revisit, fetch, versions, storage and budget.
• Validate with Pydantic or similar; return clear errors.
• Proposed commands: drishti validate <job.yaml> and drishti run <job.yaml>.
• Save the job-file hash with each crawl for reproducibility.
• Map config/crawler.py and config/fetcher.py constants to fields; constants become defaults.
• Ship working example job files in examples/.
• Configuration controls crawl policy; extraction logic stays in code.
DONE WHEN: a new crawl needs a config file, without Python edits.
The README job-file format is a draft today.

1.8 PLUGIN ARCHITECTURE
• typing.Protocol interfaces: Fetcher, Parser, Extractor, ChangeClassifier, StorageSink.
• Fetch middleware chain: request → middleware → fetcher → middleware → response.
• Discover plugins via Python entry points, including drishti.parsers.
• Adapt the HTTP fetcher; HTML, RSS/Atom, sitemap and JSON parsers; Postgres writer.
• Plugins never write the frontier directly.
• External example plugin in examples/plugins/ with its own test.
• Document writing, registration and testing in docs/plugins.md.
DONE WHEN: a separate package adds a parser without editing Drishti.
The README plugin protocols are drafts today.

PHASE 1 EXIT GATE — ALL REQUIRED
1. Milestones 1.1–1.8 complete with tests.
2. A real job, for example 50 documentation sites, runs 7 days and produces versions and diffs.
3. Publish before/after benchmarks against Phase 0.
4. Publish “How Drishti remembers the web”.

SOURCE: CHECKLIST.md 1.5–1.8 and Phase 1 exit criteria · AGENTS.md
Commands and interfaces shown here are future work.

## 04-quality-content-and-access

DRISHTI 2.0 / QUALITY
CONTENT & ACCESS / 04 OF 08
Phase 2 follows History. All milestones on this page are PLANNED.
Snapshot: local checkout ec22791 · latest commit 25 Dec 2026

2.1 NEAR-DUPLICATE DETECTION
• 64-bit SimHash over normalized text shingles.
• Hamming-distance lookup; band buckets for speed.
• Link near-duplicates to a canonical document; avoid double indexing.
• Tune the threshold on labelled data.
• Test identical, boilerplate-different and unrelated pages.
DONE WHEN: mirrors and print versions collapse into one result.

2.2 BLOCK DETECTION & CLASSIFICATION
• Classify: ok, not_modified, blocked_403, payment_required_402, rate_limited_429, challenge_page, captcha, soft_block, geo_blocked, legal_451.
• Detect known challenge markers and unexpectedly short changed bodies.
• Back off blocked hosts; record reasons and surface them in reports.
• Per-host block-rate metrics and alerts; saved fixtures for each class.
DONE WHEN: reports list blocked hosts and reasons; challenge pages never become content.
POLICY: record and back off. No access-control or bot-protection evasion.

2.3 PDF PARSING
• Evaluate pypdf / pdfminer.six plus one layout-aware option.
• Isolated subprocess with hard memory and wall-clock limits.
• MIME and size guards before parsing.
• Preserve page boundaries, numbers and page-level text.
• Warn on scans/no text layer, encryption and truncation.
• Optional OCR in a separate plugin; disabled by default.
• Test normal, huge, malformed, scanned and encrypted PDFs.
DONE WHEN: even a 500 MB or malformed PDF times out cleanly; crashes cannot stall other URLs.

2.4 HEADLESS BROWSER FALLBACK
• Playwright browser fetcher plugin, disabled by default.
• Detect empty main content, framework markers and noscript warnings.
• Per-job browser_fallback: never | auto | always.
• Block images, fonts and media; recycle contexts every N pages; hard memory cap.
• Track rendered share and render-seconds.
DONE WHEN: JS-only docs yield content; static pages never start a browser.
All fetchers retain DNS/IP safety and politeness.

2.5 STRUCTURED DATA
• Extend JSON-LD extraction in crawler/parser/structured.py.
• Microdata / RDFa are lower priority.
• Extract OpenGraph and Twitter-card metadata.
• Store structured fields on the version; test realistic fixtures.
DONE WHEN: product/article structured fields are searchable.

2.6 LLMS.TXT & AI.TXT
• Fetch and parse /llms.txt and /ai.txt alongside robots.txt.
• Snapshot robots.txt hash, AI directives and policy timestamp per fetch.
• Report which hosts restrict which agents.
DONE WHEN: every stored version records the access policy at fetch time.

SOURCE: CHECKLIST.md 2.1–2.6 · AGENTS.md
Existing baseline parsers and safety policies do not imply these milestones are shipped.

## 05-quality-evaluation-search-and-api

DRISHTI 2.0 / QUALITY
EVALUATION, SEARCH & API / 05 OF 08
All milestones on this page are PLANNED.
Snapshot: local checkout ec22791 · latest commit 25 Dec 2026

2.7 EXTRACTION QUALITY TESTS
• Golden set: 100+ docs, blog, changelog and marketing pages with hand-labelled main content.
• Measure main-content recall, boilerplate leakage and heading/table preservation.
• Run in CI; fail on a drop beyond the quality threshold.
• Source extraction contracts specify expected fields; alert on rising null rates and drift.
• Publish docs/benchmarks/extraction.md.
DONE WHEN: extraction quality is a measured number CI defends.

2.8 CHANGE CLASSIFICATION
• ChangeClassifier plugin labels cosmetic, content, deprecation, breaking, pricing/limits and removed_page.
• Rules first: keywords, page regions and numeric changes.
• Optional LLM classifier behind a plugin.
• Validate on a labelled test set.
DONE WHEN: “show breaking changes this week” returns sensible results.

2.9 COST & BUDGET TRACKING
• Per-crawl counters: requests, bytes, render-seconds, parse-seconds and storage bytes.
• Job caps: max_pages, max_bytes, max_render_seconds.
• Stop cleanly at a cap.
• Estimate monetary cost using configurable unit prices.
DONE WHEN: each report shows crawl cost; budget caps are never exceeded.

2.10 VECTOR SEARCH
• Review existing indexer/vector.py and tests.
• Add pgvector chunk embeddings and an HNSW index.
• Use heading-aware chunks.
• Document a local, free embedding-model choice.
• Evaluate BM25 + vector hybrid retrieval on existing relevance metrics.
DONE WHEN: hybrid beats BM25 on the evaluation set, or the README honestly reports that it did not.

2.11 DEVELOPER-FACING API
• Proposed GET /fetch?url= returns clean on-demand content and provenance.
• GET /versions?url= and GET /diff?url=&from=&to=
• GET /changes?since=&type=&host=
• Each response includes fetched_at, fetcher, status, content_hash, raw pointer and extractor_version.
• OpenAPI specification, API keys and rate limits.
DONE WHEN: a RAG pipeline retrieves fresh, versioned content with provenance in one call.

2.12 INSPECT VIEW
• Proposed /inspect?url= explains HTTP/browser tier, status, latency, block class and policy snapshot.
• Show version history and latest diff.
DONE WHEN: every search result links to an explanation of how it was crawled.

PHASE 2 EXIT GATE
All 2.1–2.12 complete with tests.
Publish extraction and dedup measurements.
Publish a blog post on extraction quality or change classification.

RELEASE BOUNDARY
History + Quality are required for 2.0; Scale and Open Network may follow in 2.x.

SOURCE: CHECKLIST.md 2.7–2.12 and Phase 2 exit criteria
API paths are roadmap proposals, not current endpoints.

## 06-scale-trusted-nodes-and-frontier

DRISHTI 2.0 / SCALE
TRUSTED NODES & FRONTIER / 06 OF 08
Phase 3 follows Quality. All milestones are PLANNED; may ship in 2.x.
Snapshot: local checkout ec22791 · latest commit 25 Dec 2026

3.1 ADAPTIVE CONCURRENCY
• Read available CPU and memory from container/cgroup limits.
• Scale concurrency within configured min/max using CPU, memory and error rate.
• Per-host limits always take precedence.
DONE WHEN: one worker command runs well on a laptop and an Oracle VM without hand-tuning.

3.2 MULTI-NODE WORKERS / TRUSTED MACHINES ONLY
• Node identity: node_id, version, browser/PDF capabilities and memory.
• Lease work through a central frontier API, without direct worker DB access.
• Match URL requirements to node capabilities.
• Node heartbeats; auto-release leases after node failure.
• Every fetch record carries node_id.
• Demonstrate on two controlled machines, such as VM + laptop.
DONE WHEN: killing a node mid-crawl loses zero URLs; the other node finishes the crawl.

3.3 GLOBAL POLITENESS ACROSS NODES
• Centrally enforce host rates; share the robots.txt cache.
• Test combined traffic from two nodes against each host limit.
DONE WHEN: extra nodes improve aggregate throughput without hitting any host harder.
Baseline shared politeness already exists; this milestone covers the multi-node architecture.

3.4 CONTROL PANEL
• Read-only first: frontier states, crawl rate, nodes/heartbeats, blocked hosts, recent changes and budgets.
• Then controls: pause/resume job, pause host, drain node and requeue failures.
• Authenticate control actions.
DONE WHEN: operate and debug a crawl from the panel without SQL.
The existing terminal monitor is shipped; this panel remains planned.

3.5 URLFRONTIER-COMPATIBLE API
• Implement URLFrontier gRPC over the Postgres frontier.
• Use URLFrontier conformance tests if available.
• Document use by external crawlers.
DONE WHEN: an external client can push and lease URLs.

3.6 LINK-BASED CRAWL SCORING
• Store edges(src, dst) in Postgres or Parquet; no graph database.
• Evaluate Nutch-style scoring, for example OPIC.
• Combine link score, change rate and source priority in crawler/scheduler/priority.py.
DONE WHEN: a fixed-budget focused crawl reaches more relevant pages than FIFO.

3.7 INDEXER COMPRESSION
• Measure current index/table bytes per 100k documents.
• Compress bodies and versions with zstd; store diffs where cheaper.
• Evaluate custom inverted indexing versus Postgres full-text search; record the decision.
DONE WHEN: storage/100k docs falls measurably with no search-quality loss.

PHASE 3 EXIT GATE
All 3.1–3.7 complete with tests.
Publish a multi-node benchmark: throughput versus node count.

SOURCE: CHECKLIST.md 3.1–3.7 and Phase 3 exit criteria
Trusted machines precede any public contributor network.

## 07-open-network-and-research-boundary

DRISHTI 2.0 / OPEN NETWORK
CONTRIBUTORS, TRUST & VERIFICATION / 07 OF 08
Phase 4 is PLANNED. Start only when Phases 1–3 are solid.
Snapshot: local checkout ec22791 · latest commit 25 Dec 2026

4.1 IDENTITY & TRUST
• Contributor accounts and node keys.
• Sign each submitted fetch result with the node key.
• Contributor terms define permitted crawling and responsibilities.

4.2 VERIFICATION
• Trusted nodes re-fetch a random sample of submitted pages and compare content hashes.
• Maintain trust scores per node.
• Lower trust means more spot-checks; verification failures cause quarantine.
• An untrusted node must never be the only source for a document.

4.3 ABUSE CONTROLS
• Central allowlist of crawl scopes; contributors cannot add arbitrary targets.
• Per-node rate caps plus global host politeness.
• Per-node and global kill switches.
• Site-owner abuse channel with contact details in the user agent string.

4.4 THROUGHPUT
• Consider BUbiNG-style frontier improvements only when measurements prove the frontier is the bottleneck.
• No speculative high-throughput rewrite before evidence.

CONCEPTUAL VERIFICATION FLOW
Approved scope → contributor fetch → signed submission → trusted spot-check → accepted result.
Verification failure → quarantine.
Global politeness applies throughout.
This diagram describes the planned workflow, not a current deployment.

PHASE 4 EXIT GATE
• A poisoned-submission test is detected.
• Site-owner opt-out is honoured network-wide within a defined time.
• Publish a public contributor guide.

RESEARCH ONLY / .ONION
OUTSIDE EVERY RELEASE
• No work starts before written legal review covering fetching, storage and indexing.
• If approved: write and approve a design document first.
• Hand-checked allowlist; metadata only; no stored page bodies.
• Disabled by default; separate deployment.
• No code merged to main before design approval.
This is a gated research topic, not a scheduled roadmap phase.

POLITENESS REMAINS A PROJECT INVARIANT
Identify as DevelopersEyeBot. Obey robots.txt and Crawl-delay.
Back off on 429/5xx and Retry-After. Refuse private/internal addresses.
Record blocks and back off; never bypass access controls.

SOURCE: CHECKLIST.md 4.1–4.4 and research section · AGENTS.md
No public-node capability is marked shipped.

## 08-cross-cutting-and-release-gates

DRISHTI 2.0 / DELIVERY
CROSS-CUTTING WORK & RELEASE GATES / 08 OF 08
Applies across every phase.
Snapshot: local checkout ec22791 · latest commit 25 Dec 2026

TESTING / ONGOING ROADMAP WORK
• Unit tests for each new module; PostgreSQL integration tests for schema changes.
• Fault cases: database down, killed worker, full disk and malformed responses.
• Report coverage in CI.
CURRENT REPO RULES: run Ruff and Pyright; allow no increase above 41 existing Pyright errors. Run touched tests. Database tests need the same disposable migrated test DB for TEST_DATABASE_URL and DATABASE_URL.
Migrations require upgrade → downgrade one → upgrade on that test DB. A skipped database test is not a pass. No live-web tests in the default suite.

OBSERVABILITY / ONGOING ROADMAP WORK
• Stage metrics: counts, durations and errors.
• Structured logs include job_id, target_id and node_id.
• Reports cover 304s, blocks, versions created and changes detected.
Existing telemetry and 304 reporting are already shipped; extend them as features land.

SECURITY & SAFETY
• DNS/IP policy applies to every fetcher plugin, including browser fetchers.
• Bound every parser by size and time.
• Secrets stay in environment variables.
SHIPPED: dependency audit in CI with pip-audit.
STANDING RULE: polite crawling; no access-control bypass.

DOCUMENTATION
• Each feature documents what, why and trade-offs.
• Update shipped/planned README markers.
• Add a repository-local CONTRIBUTING.md.
• Record decisions, incidents and experiments under docs/<area>/.
• Refresh the project-log index with its script.
POLICY DISCREPANCY: CHECKLIST.md still asks for schema changelog entries and CHANGELOG.md. AGENTS.md explicitly says no changelog. Follow the current docs/ADR policy and reconcile those older checklist tasks.

2.0 RELEASE GATE / ALL STILL OPEN
01 Complete Phases 1 and 2. Phases 3–4 may follow in 2.x.
02 All CI tests green.
03 Test migrations on a copy of production data.
04 Publish throughput, 304 rate, extraction quality, dedup rate and freshness-versus-fetch-budget benchmarks.
05 Update README and docs; shipped claims must match reality.
06 Example job files work from a clean clone.
07 Provide 1.0 → 2.0 upgrade guidance under the current documentation policy; resolve the legacy CHANGELOG.md request.
08 Tag v2.0.0 and publish release notes.
09 Run Developer's Eye on 2.0 in production.
10 Publish a launch post: portfolio, dev.to, Hashnode.

WHAT'S NEXT IN CHECKLIST ORDER
1.2 WARC → 1.3 Replay → 1.4 Versions → 1.5 Diffs → 1.6 Adaptive recrawl → 1.7 Job files → 1.8 Plugins.
Build only when a real crawl job needs it.

SOURCE: CHECKLIST.md cross-cutting and release sections · AGENTS.md
No delivery dates or effort estimates are specified in the repository.
