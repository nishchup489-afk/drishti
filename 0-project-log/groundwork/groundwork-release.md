# Groundwork 0.1 — Release closeout

December 9, 2026

Drishti runs as a standalone crawler and indexer. This release captures the six areas in the [Groundwork checklist](../../CHECKLIST.md#phase-0-groundwork) and records the verification and work that carries forward.

## Standalone repository and database

Drishti owns its crawler and indexer models, database configuration, and Alembic baseline. The [repo independence log](groundwork-0.1-repo-independence.md) records the clean-clone install and migration, the crawl and index smoke test, and the Developer’s Eye database handoff rehearsal. Production still uses its existing connections.

## CI and merge protection

GitHub Actions runs Ruff, Pyright, Alembic migrations against PostgreSQL 17, both pytest suites, `pip-audit`, Gitleaks, and the tracked environment-file check. The `main` ruleset requires an up-to-date PR and all five jobs before merge. The [CI log](groundwork-0.2-ci.md) links to the hosted runs and the ruleset.

## Benchmark evidence

The [one-hour live crawl](groundwork-0.6-write-path.md#observed-run-one-hour-against-real-documentation-sites) fetched 6,543 pages and stored 6,411 documents across ten sources. That pace projects to 157,032 pages fetched and 153,864 documents stored per day. These are projections from a one-hour crawl. The [synthetic harness](groundwork-0.3-baseline-harness.md) also passed a PostgreSQL smoke run with 15 pages fetched and 15 documents stored.

## Records, priority, and writes

| Area | What shipped |
| --- | --- |
| [Record types](groundwork-0.4-record-types.md) | Versioned, immutable records pass through fetch, parse, process, and write. |
| [Crawl priority](groundwork-0.5-crawl-priority.md) | Discovered URLs receive a priority. Repeat inlinks boost queued targets. Claims use priority before depth. |
| [Write path](groundwork-0.6-write-path.md) | Batch writes reduced the tested successful-page path from five transactions to two and from 25 SQL statements to 15. The integration test enforces the budget. |

## Remaining work

- The checklist keeps the benchmark provisional. The one-hour and 24-hour synthetic comparisons, daily-rate fields in the harness, and published 1.0 baseline remain open.
- The broader Narvis M0 roadmap also mentions the admin panel. The repository schedules the control panel under [Phase 3.4](../../CHECKLIST.md#34-control-panel).
- The history, quality, scale, open-network and Drishti 2.0 release items retain their own checklist and acceptance criteria.
