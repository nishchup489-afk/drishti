# Execution plan: every stored page can be traced to the exact response it came from

This plan follows PLAN.md at the repository root. It is a living document. It covers checklist 1.2 except a storage interface and S3. The write side came first (A1). Reading from the command line and damaged files followed as part 1 of A2. Deleting replaced originals is part 2 of A2.

## Purpose / Big Picture

After this change a crawl saves the original HTTP response of every parsed page in a WARC file under `data/warc/`, and the database says where. WARC is the standard file format for web archives: a file of records, each with its own headers and an HTTP message. See it by running `poetry run pytest tests/crawler/worker/test_raw_storage.py -q`, which crawls a fake page through the real worker job and reads the exact bytes back through the stored pointer.

After A2 part 1, `poetry run drishti raw show <url>` prints the stored body of a crawled page, and a page whose stored original is missing or damaged is downloaded in full at its next visit.

After A2 part 2, `poetry run drishti raw clean` lists the originals that were replaced at least 30 days ago and the disk space they take. With `--apply` it deletes them.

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
- [x] (2026-12-27 05:10Z) A2 part 1: reader with full checks, `read_raw_record`.
- [x] (2026-12-27 05:20Z) A2 part 1: `drishti raw show`.
- [x] (2026-12-27 05:25Z) A2 part 1: check of the original before validators are sent.
- [x] (2026-12-27) A2 part 1: tests, measurements, documents, full suites, review of the diff.
- [x] (2026-12-28) A2 part 2: measured lookups by file on 1,000,000 attempts and chose an index.
- [x] (2026-12-28) A2 part 2: file lock, `drishti raw clean`, migration `b7d2c9e41f06`.
- [x] (2026-12-28) A2 part 2: tests, measurements, documents, full suites, review of the diff.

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

- Observation: FastWARC reads a gzip member whose last bytes are missing without an error.
  Evidence: a prototype cut 10 bytes from a member. FastWARC returned the page; `zlib.decompressobj` never reported the end of the member.
- Observation: the write side checked only the headers of an original, so a `304` could be recorded against a damaged body.
  Evidence: `test_identical_page_is_stored_again_when_the_body_of_its_original_is_damaged` covers the corrected behavior.
- Observation: checking a whole original is cheap.
  Evidence: median 0.26 ms for pages of 92 KB on average. The table is in ADR-0060.
- Observation: Windows PowerShell 5.1 decodes and re-encodes the output of a program that is redirected with `>`.
  Evidence: a 173-byte body became 352 bytes of UTF-16 on the development machine.
- Observation: asyncpg 0.32.0 loses rows without an error when a large `executemany` runs on Windows' `SelectorEventLoop` with Python 3.14.4.
  Evidence: 4,000 rows sent, 3,733 stored; a run with larger rows hung. The proactor loop, and one statement with arrays, stored all of them. The cleanup uses arrays and compares the row count.

## Decision Log

- Decision: check the whole original before each conditional request, instead of a cheaper check or a column that marks damage.
  Rationale: the check costs well under 1 ms, finds every kind of damage at once and needs no schema change.
  Date/Author: 2026-12-27.
- Decision: a visit without a stored copy, such as a failed one, is an error in `raw show`. The error names the newest earlier visit that has a copy.
  Rationale: silently showing an older visit would answer another question than the one asked.
  Date/Author: 2026-12-27.
- Decision: add `--output`.
  Rationale: without it, the exact bytes cannot be saved from Windows PowerShell 5.1.
  Date/Author: 2026-12-27.

- Decision: a live process holds a system lock on the WARC file it writes to.
  Rationale: the system drops the lock however the process ends. A process ID in the file name can be reused, and an age limit breaks when a process or the clock stops.
  Date/Author: 2026-12-28.
- Decision: a small note file beside the old WARC file records a cleanup in progress.
  Rationale: a file without pointers could also mean the wrong database or a restored backup. The note names one deleted attempt, which proves whether this database made the change. A table would do the same with a larger change.
  Date/Author: 2026-12-28.
- Decision: keep `revisit` records whose original was deleted.
  Rationale: the 30-day rule covers originals only. A revisit takes about 1 KB and still shows when the page was seen unchanged, and with which headers.
  Date/Author: 2026-12-28.
- Decision: rewrite a file only when at least 20% of its stored bytes can go.
  Rationale: at most four bytes are then copied for each byte freed, and at most a fifth of a file waits. A file with nothing to keep is always deleted.
  Date/Author: 2026-12-28.
- Decision: index `crawl_attempt.warc_file`.
  Rationale: finding the records of one file took 129 ms by scanning 1,000,000 attempts and 4 ms with the index. A cleanup does this several times for each file.
  Date/Author: 2026-12-28.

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

Every parsed page now leads to its exact response, and a wrong `304` can hide a change for at most 15 days. A 115 KB page takes 21 KB on disk. The planning estimate of 20 KB was close. Any stored visit can be read back with one command, and a damaged original replaces itself at the next visit. Replaced originals go 30 days later with one command: a file of 211 MB with 13,000 records gave back 63 MB in 15 seconds. The command was killed 9 times beside two running crawlers, and no record was lost. The storage interface and S3 stay open.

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

For A2 part 1, add `read_raw_record` to `crawler/writer/raw_pages.py` and use it in `RawPageWriter` as well. `process_job` calls `RawPageWriter.can_read` after its first transaction and before the request, only when it would send validators. `crawler/raw_show.py` finds the visit and formats the output, and `crawler/monitor.py`, which owns the `drishti` command, registers `raw show`.

For A2 part 2, `RawPageWriter` locks each file it creates (`lock_file` in `crawler/writer/raw_pages.py`), and `read_raw_members` returns a checked record and its request byte for byte. `crawler/raw_clean.py` holds the cleanup. For each file with a removable original it does this:

1. Skip the file if a process holds its lock, if a visit that may have written to it is still running, or if too little can go.
2. Write a note `<file>.clean` with the name of the new file and one attempt whose original will go.
3. Copy the records to keep into the new file, call `fsync`, and read every one back.
4. In one transaction, move the pointers of the kept records and clear those of the deleted ones. Roll back if a pointer changed or anything else still points to the old file.
5. Delete the old file, then the note.

A run starts by finishing every note it finds. If the attempt in the note still points to the old file, the transaction never happened, so the new file goes. If its pointer is empty, the transaction happened, so the old file goes. Anything else means another database, and the run stops. A lock on `clean.lock` keeps a second cleanup out. `crawler/monitor.py` registers `raw clean`.

## Concrete Steps

Working directory: repository root. The database must be disposable and have `test` in its name.

    $env:DATABASE_URL = "postgresql+asyncpg://postgres@127.0.0.1:55434/drishti_warc_test"
    $env:TEST_DATABASE_URL = $env:DATABASE_URL
    poetry install
    poetry run alembic upgrade head
    poetry run pytest tests/crawler/worker/test_raw_storage.py tests/crawler/writer/test_raw_pages.py -q

## Validation and Acceptance

Given a page whose response repeats a header, the crawl stores a record whose body and headers equal what the server sent. A `304` and an identical `200` store a `revisit` that leads to that record. A write failure stores no document and leaves the target due for a retry. `drishti raw show` returns the same bytes, and reports a missing, cut-off, corrupt or mismatched record with exit code 1. The tests named above fail before the change and pass after. `test_write_path_round_trips_per_page` still counts 2 transactions and at most 15 statements. Ruff is clean, Pyright reports at most 41 errors, and `alembic upgrade head`, `downgrade -1`, `upgrade head` and `check` pass. A skipped database test is not acceptance.

For A2 part 2, `poetry run pytest tests/crawler/worker/test_raw_clean.py -q` passes. It interrupts a cleanup at every step and runs it again. No record that the database points to may be lost, and no extra file may stay.

## Idempotence and Recovery

Tests write WARC files only to pytest's temporary folder. A record left behind by a failed finalize is never referenced and is harmless. `downgrade -1` drops the pointers but not the files, so run it only on the disposable database.

## Interfaces and Dependencies

`fastwarc` 2.x writes and reads the files. `warcio` is a development dependency that checks them independently.

In `crawler/writer/raw_pages.py`:

    class RawPageWriter:
        def __init__(self, directory: Path, *, max_file_bytes: int = WARC_MAX_FILE_BYTES) -> None: ...
        def write(self, fetched: FetchRecord, original: RawRecord | None) -> RawRecord | None: ...
        def can_read(self, original: RawRecord) -> bool: ...
        def close(self) -> None: ...

    def read_raw_record(directory: Path, pointer: RawRecord) -> StoredResponse: ...

It belongs in `crawler/writer` because that package owns what a crawl persists. It never touches the database.

Revision note (2026-12-27): added A2 part 1, reading and damaged files, because it completes the same checklist item and uses the same contract.

Revision note (2026-12-28): added A2 part 2, deletion of replaced originals.
