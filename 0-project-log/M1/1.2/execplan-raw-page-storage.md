# Execution plan: every stored page can be traced to the exact response it came from

This plan follows PLAN.md at the repository root. It is a living document. It covers the write side of checklist 1.2. Reading records back from the command line, deleting old ones and handling damaged files are a later change, called A2 below.

## Purpose / Big Picture

After this change a crawl saves the original HTTP response of every parsed page in a WARC file under `data/warc/`, and the database says where. WARC is the standard file format for web archives: a file of records, each with its own headers and an HTTP message. See it by running `poetry run pytest tests/crawler/worker/test_raw_storage.py -q`, which crawls a fake page through the real worker job and reads the exact bytes back through the stored pointer.

## Progress

- [x] (2026-12-27 04:50Z) FastWARC 2.1.0 proven on Python 3.14.4 on Windows: records read back by offset and length with FastWARC and `warcio`.
- [x] (2026-12-27) Carry the exchange (request, status line, original headers) through frozen records.
- [x] (2026-12-27) WARC writer.
- [x] (2026-12-27) Schema and migration, revision `4c1e7a9d2b60`.
- [x] (2026-12-27) Worker job, finalize and the 15-day rule.
- [x] (2026-12-27) Tests.
- [x] (2026-12-27) Measurements.
- [x] (2026-12-27) ADR-0060, overviews, checklist, project log.
- [x] (2026-12-27) Ruff, Pyright, migration cycle, `pip-audit`, full suites, review of the diff.

## Surprises & Discoveries

- Observation: `WarcRecord.write` in FastWARC returns the uncompressed size, not the bytes written to the file.
  Evidence: a prototype record returned 5440 and took 407 bytes. The length must come from the file.
- Observation: FastWARC's block digest check fails after the HTTP headers were parsed, because parsing consumes part of the block.
  Evidence: `verify_block_digest()` returned False after parsing and True with `parse_http=False`.
- Observation: `os.fsync` after each record is cheap here.
  Evidence: median 0.43 ms for 20 KB on the development laptop's SSD.
- Observation: a second foreign key between attempts and targets makes a SQLAlchemy join without a condition fail.
  Evidence: `AmbiguousForeignKeysError` in one test. No production query joins them that way.
- Observation: at full load, throughput fell by about 5%. When politeness limits the speed, it did not change.
  Evidence: the tables in ADR-0060.

## Decision Log

- Decision: store the pointer on `crawl_attempt`, the newest original and the last full download on `crawl_target`.
  Rationale: recorded in `docs/document-writer/ADR-0060-raw-responses-in-warc-files.md`.
  Date/Author: 2026-12-27.
- Decision: read the original's own WARC headers when writing a `revisit`, instead of copying its date, URI and record ID into the database.
  Rationale: three fewer columns, and it notices a missing file. A `304` whose original cannot be read ends the period of trust, so the next visit downloads the page again.
  Date/Author: 2026-12-27.
- Decision: call `fsync` before the pointer is saved.
  Rationale: PostgreSQL makes its commit durable, so the record it points to must be durable first.
  Date/Author: 2026-12-27.

## Outcomes & Retrospective

Every parsed page now leads to its exact response, and a wrong `304` can hide a change for at most 15 days. A 115 KB page takes 21 KB on disk. The planning estimate of 20 KB was close. Reading from the command line, deletion after 30 days and repair of damaged files remain for A2. ADR-0060 holds the contract they need.

## Context and Orientation

A crawl target (`db/models/crawler_frontier.py`) is one URL in the PostgreSQL queue. An attempt (`db/models/crawl_attempt.py`) is one visit to it. `process_job` in `crawler/worker/jobs/jobs.py` runs one leased target. A lease is the time during which one worker owns the target. The job uses two transactions (ADR-0056). The first locks the target, reads what the request needs and inserts the attempt. Then the job fetches, parses and processes with no transaction open. The second, `_finalize` in `crawler/worker/jobs/utility.py`, writes everything at once. PostgreSQL may cancel it with deadlock error `40P01`; `retry_deadlocked_finalization` then runs only `_finalize` again.

`crawler/fetcher/fetch.py` makes one HTTP request per hop. `crawler/policy_and_politeness/policy_coordinator.py` follows redirects and returns a `FetchRecord` from `crawler/records.py`. Before this change the original header list was turned into a dictionary, which joins repeated headers, and the request was not kept.

An original is a WARC `response` record with the full body. A `revisit` record says "same content as that original" and holds only the new response headers.

ADR-0059 says that validators (`ETag`, `Last-Modified`) are sent only when the last full download is under 15 days old and a raw copy exists.

## Plan of Work

In `crawler/records.py` add `HttpExchange` (request line, request headers, status line, response headers, all bytes) and `RawRecord` (file, offset, length, payload digest, whether it is a revisit). `FetchRecord` and `OneHopResponse` get an optional `exchange`. `fetch_once` fills it and the coordinator passes on the last hop's.

Add `crawler/writer/raw_pages.py` with `RawPageWriter`. Its one operation, `write(fetched, original)`, chooses between an original and a revisit, compresses in memory, and appends under a lock.

Add columns to `crawl_attempt` (`warc_file`, `warc_offset`, `warc_length`, `payload_digest`, `warc_refers_to_id`) and `crawl_target` (`raw_attempt_id`, `last_full_fetch_at`) with an Alembic revision after `8df47c1f3b7c`.

In `process_job`, read the original with the claim, apply the 15-day rule, and write the record after parsing in a thread. `_finalize` saves the pointer through `finish_attempt` and `complete_target`.

Constants go in `config/crawler.py`. No settings.

## Concrete Steps

Working directory: repository root. The database must be disposable and have `test` in its name.

    $env:DATABASE_URL = "postgresql+asyncpg://postgres@127.0.0.1:55434/drishti_warc_test"
    $env:TEST_DATABASE_URL = $env:DATABASE_URL
    poetry install
    poetry run alembic upgrade head
    poetry run pytest tests/crawler/worker/test_raw_storage.py tests/crawler/writer/test_raw_pages.py -q

## Validation and Acceptance

Given a page whose response repeats a header, the crawl stores a record whose body and headers equal what the server sent. A `304` and an identical `200` store a `revisit` that leads to that record. A write failure stores no document and leaves the target due for a retry. The tests named above fail before the change and pass after. `test_write_path_round_trips_per_page` still counts 2 transactions and at most 15 statements. Ruff is clean, Pyright reports at most 41 errors, and `alembic upgrade head`, `downgrade -1`, `upgrade head` and `check` pass. A skipped database test is not acceptance.

## Idempotence and Recovery

Tests write WARC files only to pytest's temporary folder. A record left behind by a failed finalize is never referenced and is harmless. `downgrade -1` drops the pointers but not the files, so run it only on the disposable database.

## Interfaces and Dependencies

`fastwarc` 2.x writes and reads the files. `warcio` is a development dependency that checks them independently.

In `crawler/writer/raw_pages.py`:

    class RawPageWriter:
        def __init__(self, directory: Path, *, max_file_bytes: int = WARC_MAX_FILE_BYTES) -> None: ...
        def write(self, fetched: FetchRecord, original: RawRecord | None) -> RawRecord | None: ...
        def close(self) -> None: ...

It belongs in `crawler/writer` because that package owns what a crawl persists. It never touches the database.
