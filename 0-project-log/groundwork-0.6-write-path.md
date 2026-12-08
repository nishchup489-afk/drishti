# Groundwork 0.6 — Write path

December 7, 2026

A successful page now costs 2 database transactions instead of 5, and 15 statements instead of 25. The decision and its trade-offs are in [ADR-0056](../docs/worker-runtime/ADR-0056-two-transactions-per-page.md).

## How it was measured

[`test_write_path_round_trips_per_page`](../tests/crawler/worker/test_postgres_pipeline.py) runs `process_job` on one page with one document and four new links against real PostgreSQL. It listens on the engine for every BEGIN, COMMIT and statement. Run it with `SHOW_ROUND_TRIPS=1` and `-s` to print the full list.

| | Before | After |
| --- | --- | --- |
| Transactions per page | 5 | 2 |
| Statements per page | 25 | 15 |
| Statements in finalize | 17 | 11 |

The test now asserts 2 transactions and at most 15 statements, so a regression fails the suite.

## Fewer transactions

Before, a page committed the attempt start, then FETCH running, FETCH success, PARSE/PROCESS and finalize, each in its own transaction.

- **FETCH running** is now written in the attempt-start transaction. It still commits before the HTTP request.
- **FETCH success, PARSE and PROCESS** are held in memory as `pending_event()` tuples, which record the time they happened. [`_finalize()`](../crawler/worker/jobs/utility.py) writes them with that time in `created_at`, so the admin timeline still shows when each stage ran.
- **Failures are unchanged.** A failed or blocked fetch checkpoints at once with its snapshot. A parse, process or storage error writes every held event plus the failure in one checkpoint.

## Fewer statements in finalize

- **Head.** The target lock, the database clock and the source's enabled switch come back in one joined `SELECT ... FOR UPDATE OF crawl_target`.
- **Locks.** All advisory locks for a page's documents are taken in one statement, in sorted key order, which keeps the deadlock fix from INC-0002.
- **Lookups.** One `VALUES` join returns, for every document, whether its URL exists, the stored hash, and a duplicate at another URL. That replaced two reads per document.
- **Documents.** New [`store_documents()`](../crawler/writer/documents.py) writes a batch in one multi-row `INSERT ... ON CONFLICT DO UPDATE`. Each row's replacement rule (feed entries, API records and fetched pages each have their own) reads that row's incoming metadata, so mixed batches share one statement. Rows whose content was kept get their provenance and sighting in one `UPDATE ... FROM (VALUES ...)`. A URL that appears twice in a batch is written in a second round, so it sees the first write, as before. `store_document()` and `upsert_document()` are thin wrappers over it.
- **Frontier.** [`enqueue_targets()`](../crawler/frontier/repository.py) reads config, page count and known URLs in one statement after the per-source lock. The lock stays its own statement: in one statement the snapshot would be taken before the lock, and the count could be stale.
- **Events.** Finalize turns autoflush off on its session, so events are inserted together at commit instead of one at a time between queries.

## COPY and executemany

The checklist named `executemany` or `COPY`. Events now go through SQLAlchemy's batched `executemany`. Documents and targets use hand-built multi-row upserts instead, because each row needs its own conflict rule and `RETURNING`, which `COPY` cannot do without a staging table. Pages here carry few documents, so `COPY` is left for when feeds with hundreds of entries make one statement too large.

## Tests

- New: the round-trip budget test above.
- Updated fakes for the new statement shapes: [`test_monitoring.py`](../tests/crawler/worker/test_monitoring.py) (FETCH running is a session event, success events reach finalize with their times, failures still checkpoint, the held events survive a storage error), [`test_availability.py`](../tests/crawler/worker/test_availability.py), [`test_ingestion_jobs.py`](../tests/crawler/ingestion/test_ingestion_jobs.py), [`test_sitemap_discovery.py`](../tests/crawler/ingestion/test_sitemap_discovery.py), [`test_scope.py`](../tests/crawler/frontier/test_scope.py) and [`test_crawl_priority.py`](../tests/crawler/frontier/test_crawl_priority.py). The scope test still checks that the page count is read after the lock.
- With `TEST_DATABASE_URL` set: 772 passed, and the 9 writer database tests in `test_database_writer.py` passed.

## Open questions

- Pages/hour on the 0.3 benchmark has not been re-run. Fewer statements does not prove more throughput; the 0.3 baseline numbers are still to be recorded.
- A crash between fetch and finalize now leaves FETCH running as the last event until lease recovery, where FETCH success used to be there too.
- `crawl_event` rows from finalize get later ids than events other workers wrote meanwhile. Anything reading the timeline should order by `created_at`.
