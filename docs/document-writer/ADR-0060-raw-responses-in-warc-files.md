---
id: ADR-0060
title: Keep the original response of every parsed page in local WARC files
status: accepted
date: '2026-12-27'
area: crawler
feature: document-writer
code:
- crawler/writer/raw_pages.py
- crawler/records.py:HttpExchange
- crawler/fetcher/fetch.py
- crawler/worker/jobs/jobs.py
- crawler/worker/jobs/utility.py:_finalize
- db/models/crawl_attempt.py
- db/models/crawler_frontier.py
- config/crawler.py
supersedes: null
superseded_by: null
related:
- ADR-0021
- ADR-0056
- ADR-0058
- ADR-0059
---

# ADR-0060: Keep the original response of every parsed page in local WARC files

## TL;DR

The worker saves the original response of every parsed page in a WARC file under `data/warc/` before it stores the page. The attempt row says where the record is. This makes any stored page traceable to its exact response, and lets a new parser run without the network.

This replaces the sentence "Raw HTML is not retained" in [ADR-0021](ADR-0021-extracted-content-and-writer-ownership.md). The rest of that decision stands.

## Context

Drishti stored only extracted text. A parser fix needed a new crawl, and nobody could check what a server had really sent. ADR-0021 allowed raw storage only with rules for retention, size and replay. [ADR-0059](../fetcher/ADR-0059-verify-unchanged-answers-with-full-downloads.md) also needs to know whether a page has a raw copy.

WARC (ISO 28500) is the standard file format for web archives. A file is a list of records. Each has its own headers and one HTTP message.

## Decision

### What is stored

| Visit | WARC records |
| --- | --- |
| Parsed `200` with new bytes | `response` with the full body, then its `request` |
| Parsed `200` with the same bytes as the newest original | `revisit` without a body, then its `request` |
| `304` with a readable original | `revisit` without a body, then its `request` |
| `304` without a readable original | none; the next visit downloads the page in full |
| Errors, blocks, robots.txt, redirect hops, skipped file types | none |

This covers pages, sitemaps, feeds and API answers. "Same bytes" compares SHA-256 digests of the body. Different bytes with the same text are a new original.

A `revisit` names the original it refers to by record ID, URL and date. The writer reads these from the original itself, so a missing original is noticed.

`WARC-Date` is the time the answer had arrived. The duration of the fetch stays in the attempt's telemetry.

### Truthful headers

The fetcher keeps header names, order, case and repeats as received (`HttpExchange`). It asks for an uncompressed body and refuses a compressed one, so a compressed body is never stored. Chunked transfer is already undone when the body arrives.

A header that does not describe the stored body gets the prefix `X-Crawler-`: every `Transfer-Encoding`, a `Content-Length` with another length, and a `Content-Encoding` other than `identity`. The value stays readable, and no reader tries to decode the body twice. In a `revisit` for an identical `200`, `Content-Length` describes the body in the original.

### Files

- FastWARC writes them. Each record is its own gzip member, so file, offset and length are enough to read one record.
- Each process creates its own files, named `drishti-<UTC time>-<process id>-<random>.warc.gz`, and never opens an earlier one for writing. It starts a new file once the current one has reached 1 GB.
- Page jobs share one writer. Compression runs outside its lock. The append runs inside it, in a thread, so the event loop stays free.
- `fsync` runs before the writer returns, because PostgreSQL makes the pointer durable at commit.
- Only the local disk is supported.

### The pointer

`crawl_attempt` gets `warc_file` (name only), `warc_offset`, `warc_length`, `payload_digest` and `warc_refers_to_id`. The last is set only for a `revisit` and is the attempt that holds the original.

`crawl_target` gets `raw_attempt_id`, the attempt that holds the newest original, and `last_full_fetch_at`.

A full download sets `last_full_fetch_at`, even if the bytes are the same. A `304` does not. A `304` without a readable original clears it.

### Order of work

Fetch, parse, write the record, finalize. The write has no open transaction. A finalize repeated after a deadlock neither fetches nor writes again. If the write fails, the attempt fails with `error_category` `persistence`, nothing is stored, and the target is retried with the normal backoff. A record whose finalize failed stays in the file without a pointer.

### Retention

- A page's newest original is never deleted, whatever its age.
- A replaced original may be deleted 30 days after it was replaced. **Planned.**

The foreign key on `raw_attempt_id` stops anyone from deleting the attempt with the newest original.

## Options considered

| Option | Pros | Cons | Verdict |
| --- | --- | --- | --- |
| WARC files on local disk, pointer on the attempt | Standard format, one record readable alone, small rows | Files and database can disagree | chosen |
| Bodies in PostgreSQL | One transaction for everything | Large rows, larger backups, slower vacuum | rejected: cost grows with every page |
| `warcio` as the writer | Pure Python, widely used | Speed not compared here | kept as a test dependency, to check the files with a second reader |
| All pointer columns on the target | One table | Loses the pointers of earlier visits, which page versions (checklist 1.4) need | rejected |
| A separate table for raw records | Clean separation | One more insert per page for a one-to-one relation | rejected |
| Original's record ID, URL and date in the database | No file read for a `304` | Three more columns, and a missing file stays hidden | rejected |
| S3 storage or a storage interface | Off the machine | No crawl needs it yet | deferred |

## Why

Two columns on the target answer the two questions asked before every request: is there a raw copy, and how old is the last full download. They are read in the statement that locks the target, so a page still costs two transactions.

The pointer sits on the attempt because an attempt is one visit and a record is one response. A moved record then needs one row changed, and every `revisit` still finds it through the attempt.

## Consequences

- Gained: exact originals for replay, inspection and page versions.
- Accepted limitations / tech debt:
  - **The files can hold cookies that sites set, and anything else in a response.** Treat `data/warc/` as private. It is ignored by Git. Drishti sends no cookies or credentials, so the request records hold none.
  - A page marked `noindex` is still stored raw. Only its document is held back.
  - Disk use grows without a limit until deletion exists.
  - Files and database must be backed up together.
  - Every page crawled before this change is downloaded in full once.
- What now depends on this decision: the rule for sending validators (ADR-0059), and later replay (checklist 1.3) and page versions (1.4).

## Contract for reading, moving and deleting records

- Newest originals: join `crawl_target.raw_attempt_id` to `crawl_attempt.id`.
- Original of a `revisit`: follow `warc_refers_to_id` once. It never points to another `revisit`.
- A replaced original: `warc_file` is set, `warc_refers_to_id` is null, and no target points to it. It was replaced when the next original of the same target was stored.
- The `request` record directly follows its `response` or `revisit`. `warc_length` covers only the first of the two.
- To move a record, copy it with its request, call `fsync`, then change `warc_file`, `warc_offset` and `warc_length` on that one attempt.
- To delete a record, set those three columns to null. The digest may stay.
- If a record moves while its page is being fetched, the worker may not find it. That costs one more full download.
- Nothing deletes attempts today. Deleting many would need indexes on `raw_attempt_id` and `warc_refers_to_id`.

## Invariants

- No document from a fetched response is stored unless its record is on disk.
- `raw_attempt_id` never points to a `revisit`.
- A record in a file is never changed. Only a failed append is cut off.

## Failure modes

- Disk full: the partial record is cut off, the attempt fails, and the target is retried.
- Crash after the write: the record has no pointer. The page is fetched again when its lease expires.
- Crash during the write: the file ends in a partial record. Earlier records stay readable by offset. Repairing such files is **planned**.

## Evidence

Measured on Windows 11, Python 3.14, PostgreSQL 18 and an SSD:

| 95 saved documentation pages, 115 KB on average | Bytes on disk | Write time, median | 95th percentile |
| --- | --- | --- | --- |
| Original and request | 20,955 on average, 11,640 median | 1.1 ms | 2.4 ms |
| `304` revisit and request | 1,073 | 0.8 ms | 1.3 ms |

One million such pages would need about 21 GB for the first copy and about 1 GB for each later pass in which nothing changed. The headers in this test are typical ones, because the saved pages came without theirs.

| Crawl speed on a fake web, 4 workers | Before | After |
| --- | --- | --- |
| At full load (400 hosts, 4 runs each) | 208 requests/s | 197 requests/s (−5%) |
| Limited by politeness (60 hosts, 1 run each) | 91 requests/s | 92 requests/s |

Single pairs at full load differed by 2 to 11%, so the 5% is approximate. The fake pages are about 3 KB.

- Repeat with `tests/benchmarks/bench_raw_pages.py` and `tests/benchmarks/fake_web_load.py`.
- Assumed: other sites have pages of similar size.
- Not tested: a disk that is really full. The tests simulate the error.
- Tests: `tests/crawler/writer/test_raw_pages.py`, `tests/crawler/worker/test_raw_storage.py`.

## Revisit when

- `data/warc/` passes half of the free disk space.
- Workers run on more than one machine.
- Writing takes more than 5% of a page's total time in a real crawl.

## Rules for future changes

- Do not store a page whose original could not be written.
- Do not delete or overwrite a page's newest original.
- Do not write a WARC record inside a transaction or inside the replayable finalize.
- Do not append to a WARC file that another process created.
- Do not log header values or bodies, and do not publish `data/warc/`. The files can hold cookies.
- Do not store a header that claims an encoding or length the stored body does not have.
- Regression tests that must keep passing: `test_raw_pages.py`, `test_raw_storage.py`, `test_write_path_round_trips_per_page`.
