# Current Drishti architecture image

Generated using the built-in image generation tool. Verified against the local implementation at `ec22791`; the README architecture contains future elements and was not treated as the implementation contract.

Use case: infographic-diagram.
Generate ONE complete, detailed SYSTEM ARCHITECTURE IMAGE of the CURRENTLY IMPLEMENTED Drishti repository. This is an engineering architecture diagram showing connected components, data flow, storage boundaries and feedback loops. It is NOT a roadmap, milestone chart, phase list, or collection of feature cards.

Format: very high resolution landscape, approximately 2400 x 1600 or larger, wide enough for readable component labels. Professional technical diagram on an off-white background, dark navy text, blue crawler lane, teal database/storage lane, purple indexer lane, amber operational/retry arrows. Use crisp sans-serif text, aligned containers, small useful icons, clean orthogonal connectors with visible arrowheads and clear edge labels. Generous whitespace; prioritize accurate wiring and readable technical text. No decorative illustrations. No watermark.

TITLE: "DRISHTI — COMPLETE WORKING ARCHITECTURE"
SUBTITLE: "Implemented crawler + PostgreSQL frontier + independent full-text indexer"
FOOTER: "Code snapshot ec22791 • latest commit 25 Dec 2026 • Python 3.14 / asyncio • SQLAlchemy + asyncpg • Poetry / Alembic"

Use horizontal swimlanes and nested process containers. Keep the main crawl flow prominent. PostgreSQL is the shared persistent hub, not a separate message broker. Every connection described below must have a clear arrow. Keep labels concise; related details may be placed inside component boxes.

TOP SUPPORT STRIP / CONFIG & STARTUP
"config/" — environment overrides config/.env; RUN_MODES, crawler/fetcher/indexer settings.
"core/shutdown.py" — graceful termination.
"db/core" — async engine + session factory.
"db/migrations" — Alembic schema ownership.
Dashed configuration arrows feed crawler and indexer runtimes.
"config/sources/*.json" → "Seed + discovery CLI / crawler.main" → PostgreSQL "source" and "crawl_target".
Discovery inputs: curated page seeds, sitemap URLs, RSS/Atom feeds and JSON API endpoints. Initial discovery queues targets; source data defines allowed hosts, scope, depth, page budget and fixed revisit interval.

MAIN BLUE CONTAINER / CRAWLER WORKER — crawler/worker/runner.py
A. "Scheduler / claim committed leases"
Due hosts first; priority then depth within host. PostgreSQL FOR UPDATE SKIP LOCKED. Concurrency slots; one job per committed lease.
Read/write arrows to crawl_target and crawl_host.
Main arrow A → B.
B. "Attempt start / short transaction"
Verify lease + enabled source; create crawl_attempt; commit FETCH running.
Main arrow B → C.
C. "PolicyCoordinator + async HTTPX"
Within this component show ordered checks:
host allowlist → DNS/IP safety + pinned transport → robots.txt → host politeness → HTTP request.
HTTP request ↔ EXTERNAL PUBLIC WEB (draw external cloud outside Drishti boundary).
Identity: DevelopersEyeBot. Streamed body/MIME/time limits.
Redirect loop arrow returns to checks for every hop.
Read/write arrows to robots_cache and crawl_host. Robots retrieval also uses the same safe transport.
Read target ETag / Last-Modified; send If-None-Match / If-Modified-Since on first hop only.
NETWORK WAIT OUTSIDE DATABASE TRANSACTIONS.
Main response arrow C → D.
D. "Response routing"
200 parseable → E.
304 → G directly, labelled "skip parse/process; refresh fetch time; not_modified".
404/410 → G directly, labelled "mark existing content unavailable".
Temporary failure / 429 / 5xx → G with "Retry-After / backoff".
Policy rejection → G with "record blocked / disable or reschedule".
E. "Parse / extract"
Dispatch by target kind: HTML | sitemap XML | RSS/Atom | JSON API.
HTML extracts main text, headings, code, links and metadata.
Output: immutable ParsedDocument records + discovered links.
E → F for documents.
F. "Process"
Normalize URLs/content → reject noindex or empty → classify type/tags → SHA-256 fingerprint.
Output: accepted / skipped records.
Pure CPU stages run via asyncio.to_thread.
F → G.
G. "Lease-fenced finalize / ONE ATOMIC TRANSACTION"
Recheck lease and enabled source.
Compare stored hashes: new / updated / unchanged.
Batch document upserts; preserve acquisition ownership and reject poorer replacements.
Enqueue validated discovered URLs.
Persist validators, attempt outcome and pending events.
Reschedule target or disable it.
G writes to document, crawl_target, crawl_attempt and crawl_event.
E discovered-links branch → G, label "normalize + scope/depth/page-budget checks; priority + inlink boost".
G → A feedback loop labelled "queued targets / fixed-interval revisit / retry backoff".
Failure recovery arrow: "expired lease → requeue + close abandoned attempt" returns to A.
Deadlock retry loop at G only: "40P01 → retry whole finalize; reuse fetched result".
Small boundary note: "Successful job path: attempt-start + finalize; claiming and policy-cache transactions are separate."

CENTRAL TEAL BAND / POSTGRESQL — Drishti-owned tables in db/models
Group tables into named compartments:
"Source & queue: source • crawl_target"
"Host policy: crawl_host • robots_cache"
"Content: document — latest extracted content + metadata + hash + availability"
"Audit & health: crawl_attempt • crawl_event • crawl_worker • indexer_worker"
"Search: search_index • vocabulary_change • search_terms"
Show all crawler connections landing in the appropriate compartments. Do not draw fictitious history or raw archive tables.
Label data contracts between crawler stages: "frozen records / schema_version".
No stage other than worker/finalize directly writes the frontier.

LOWER PURPLE CONTAINER / INDEPENDENT INDEXER — indexer/worker/runner.py
1 "Poll + select candidates"
Scan document and search_index for new/stale content and unavailable-document removals.
Cursor pagination; process sharding; bounded concurrency; database-outage retry.
"NO crawler leases / NO claim table".
→ 2 "Build + index hash" (indexer/builder.py)
→ 3 "Analyze fields" (indexer/analyzer.py)
→ 4 "Build weighted text/code TSVECTOR SQL" (indexer/vector.py)
→ 5 "Transactional index writer"
SELECT FOR UPDATE document; recheck availability + source revision; skip current index; upsert search_index.
Indexer preparation happens before the write lock.
Writer → search_index.
Writer → vocabulary_change, label "same transaction: append term deltas".
"Removal candidates" → writer branch "remove obsolete index + append negative deltas; retain document".
"Batch vocabulary drain — called by indexer loop" reads vocabulary_change → updates search_terms.
"One-shot vocabulary rebuild CLI" connects to search_index and search_terms.
Clarify inside vector box: "PostgreSQL full-text vectors".
Do not suggest embeddings or pgvector.
Indexer loop emits heartbeat to indexer_worker; crawler emits to crawl_worker.

RIGHT / OPERATIONS & CONSUMERS
"Telemetry + per-process logs" receives crawler stage outcomes and indexer results.
"Read-only terminal monitor / drishti monitor"
Reads queue counts, recent attempts, stage timelines and worker heartbeats from PostgreSQL. Connect with dashed read arrows.
"External consumer: Developer's Eye"
Read-only search/suggestion integration consumes document + search_index + search_terms. Draw outside Drishti boundary; no backend/frontend/search API server inside this repo.
"Crawl + indexer reports" read PostgreSQL metrics.

Legend: solid arrows = data flow; dashed = configuration / observation; amber loops = retries / revisits / recovery.
HARD ACCURACY CONSTRAINTS:
Only implemented components. NO roadmap phases. NO WARC/S3 archive, persisted document versions, diffs, browser/PDF fetcher, plugin framework, job YAML, semantic vectors, public nodes, central leasing API, web control panel, Redis, Kafka or Celery. These must not appear as active components. Existing document storage keeps latest content; content-change labels are hashes, not a historical version store.
Keep all major component names and actual database table names spelled correctly. One coherent architecture image.
