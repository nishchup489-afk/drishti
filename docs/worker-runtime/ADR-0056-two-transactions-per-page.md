---
id: ADR-0056
title: Two transactions per page: batched writes and success events written at finalize
status: accepted
date: 2026-12-07
area: crawler
feature: worker-runtime
code: [crawler/worker/jobs/jobs.py, crawler/worker/jobs/utility.py, crawler/worker/telemetry.py, crawler/writer/documents.py, crawler/frontier/repository.py]
supersedes:
superseded_by:
related: [ADR-0020, ADR-0055, INC-0002]
---

# ADR-0056: Two transactions per page

## TL;DR

A successful page now costs two database transactions: the attempt start and
finalize. Progress events on the success path are held in memory and written
by finalize, with the time each was observed. Failures still checkpoint at
once. Inside finalize, documents, advisory locks and the source-state reads
are batched, so a page with one document and four links went from 25
statements to 15.

## Context

Checklist item 0.6 asks for about 6 round trips per page to come down to 2 or
fewer. Measured on one page with one document and four new links, a page used
5 transactions:

| Transaction | Statements |
| --- | --- |
| Pre-fetch: lock target, clock, source, insert attempt | 4 |
| FETCH running checkpoint | 1 |
| FETCH success checkpoint (event and attempt snapshot) | 2 |
| PARSE/PROCESS checkpoint ([ADR-0055](../monitoring-and-telemetry/ADR-0055-batched-cpu-checkpoints-and-terminal-attempt-summaries.md)) | 1 |
| Finalize | 17 |

Finalize itself ran one statement per lookup: the target lock, then the clock,
then the source switch, two advisory locks per document, a previous-hash read
and a duplicate read per document, the document upsert, and for links an
advisory lock and three separate reads (config, page count, known URLs) before
the insert. Events autoflushed one INSERT at a time between queries.

## Decision

- **FETCH running** is written in the attempt-start transaction, so it still
  commits before any HTTP request. The separate checkpoint is gone.
- **Success-path events** (FETCH success, PARSE, PROCESS) are built with
  `pending_event()`, which records `datetime.now(timezone.utc)`, and passed to
  `_finalize(events=...)`. Finalize writes them with that time in `created_at`,
  so the timeline shows when each stage happened, not when it was saved.
- **Failures checkpoint at once**, as before. A failed or blocked fetch writes
  its own event and attempt snapshot. A parse, process or finalize error
  writes every held event plus the failure in one checkpoint, so nothing held
  is lost.
- **Finalize head** is one statement: the target row lock, `clock_timestamp()`
  and `source.is_enabled`, joined, with `FOR UPDATE OF crawl_target`.
- **Document writes** are batched. All advisory locks for the batch are taken
  in one statement, in globally sorted key order. One `VALUES` lookup returns
  each URL's stored hash and a duplicate at another URL. `store_documents()`
  writes every document with a distinct URL in one multi-row upsert, where each
  row's replacement rule reads that row's own incoming metadata, plus one
  `UPDATE ... FROM (VALUES ...)` for rows whose content was kept. A URL repeated
  in the batch is written in a later round, so it sees the earlier write.
  Per-document DEDUP decisions are replayed in input order and match the old
  one-at-a-time loop.
- **Enqueue** reads config, page count and known URLs in one statement, after
  the per-source advisory lock. The lock stays a separate statement: in a
  single statement the snapshot would be taken before the lock is granted, and
  the count could be stale.
- **Events flush once.** Finalize turns autoflush off on its own session, so
  queued events are inserted together at commit, as one `INSERT` per column
  shape (events with and without an explicit `created_at`).

## Options considered

| Option | Benefit | Cost | Verdict |
| --- | --- | --- | --- |
| Hold success events, batch finalize writes | 2 transactions per page, fewer statements, same data | Success progress is visible only after finalize | Chosen |
| `COPY` for documents and targets | Fastest bulk path | Cannot express the per-row `ON CONFLICT` rules; needs a staging table per batch | Rejected for now |
| `executemany` over a list of rows | SQLAlchemy batches it into multi-row inserts ("insertmanyvalues"), as it now does for events | For documents and targets, a hand-built multi-row upsert keeps the per-row conflict rule and `RETURNING` in one visible statement | Used for events only |
| Drop progress events | Fewest writes | Loses the admin timeline and failure localization | Rejected |

## Why

The fetch already holds no connection during the network wait
([ADR-0020](ADR-0020-worker-transactions-and-recovery.md)). The remaining
checkpoints on the success path only made progress visible a few milliseconds
earlier, and each one cost a full transaction. Holding them until finalize
keeps every event and its real time. Failure paths are unchanged in what
they record.

## Consequences

- A hard crash between fetch and finalize leaves FETCH running as the last
  event, until lease recovery. Before, FETCH success would also be there. This
  extends the trade-off ADR-0055 made for PARSE to FETCH success.
- Events in `crawl_event` are no longer inserted in `created_at` order. Readers
  that order by `id` instead of `created_at` see success events after later
  rows from other workers. Order by `created_at`.
- The success-path attempt snapshot after FETCH is no longer written; the
  terminal summary written by `finish_attempt` has all of it.
- Deadlock safety ([INC-0002](INC-0002-deadlocks-in-crawl-finalization.md)) is
  kept: all document locks of a batch are taken in one sorted order, before
  the frontier lock.

## Invariants

- At most 2 transactions per successful page: attempt start, finalize.
- FETCH running commits before the HTTP request.
- Every held event is written, by finalize or by the failure checkpoint.
- Lease fencing, noindex, tombstone, rollback, retry and recovery behaviour is
  unchanged.

## Evidence

`test_write_path_round_trips_per_page` in
`tests/crawler/worker/test_postgres_pipeline.py` counts BEGINs and statements
on a real PostgreSQL run of one page with one document and four links, and
asserts 2 transactions and at most 15 statements (16 for a page whose text is new,
since [ADR-0061](../document-writer/ADR-0061-keep-every-version-of-a-pages-text.md)). Before: 5 transactions, 25
statements. The full suite (772 tests, plus 9 writer database tests) passed
with `TEST_DATABASE_URL` set. Throughput on the 0.3 benchmark has not been
re-measured; do not infer a pages/hour gain from statement counts alone.

## Revisit when

A page carries enough documents or links that one multi-row statement gets
large (feeds with hundreds of entries), or the 0.3 benchmark shows the database
is still the bottleneck. `COPY` into a staging table is the next step then.

## Rules for future changes

- Do not add a commit on the success path between attempt start and finalize.
- New progress events on the success path use `pending_event()` and go to
  finalize; failures checkpoint immediately.
- Keep advisory locks in one sorted order across documents and before the
  frontier lock.
