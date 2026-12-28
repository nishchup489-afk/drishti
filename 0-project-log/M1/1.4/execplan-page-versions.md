# Execution plan: list every version of a page's text

This plan follows PLAN.md at the repository root. It is a living document. It covers checklist 1.4. Diffs (1.5) and replay of old pages (1.3) are not part of it.

## Purpose / Big Picture

After this change, Drishti keeps the text of every version of a page. Before it, a changed page overwrote the old text. `poetry run drishti versions <url>` lists the versions with number, date, title and whether the original response is still stored. See it by running `poetry run pytest tests/crawler/worker/test_page_versions.py -q`, which crawls a fake page through the real worker job, changes it, and lists its versions.

## Progress

- [x] (2026-12-28) Read the write path, set up a disposable PostgreSQL 18, and measured finalize before the change.
- [x] (2026-12-28) Table, model and migration with backfill.
- [x] (2026-12-28) Save versions in finalize.
- [x] (2026-12-28) `drishti versions <url>`.
- [x] (2026-12-28) Tests.
- [x] (2026-12-28) Measurements after the change, on real page text and on a large table.
- [x] (2026-12-28) ADR-0061, overview, project log, checklist.
- [x] (2026-12-28) Ruff, Pyright, migration cycle, full suites, review of the diff.

## Surprises & Discoveries

- Observation: CI runs PostgreSQL 17, while the crawl database is PostgreSQL 18.
  Evidence: `.github/workflows/ci.yml`. `RETURNING old.content_hash` exists only since 18, so the upsert cannot report the old hash.
- Observation: building the insert in SQLAlchemy for every page took longer than running it.
  Evidence: 1.03 ms per call, of which PostgreSQL needed about 0.3 ms. Built once, with arrays as parameters, a call takes 0.38 ms.
- Observation: `test_write_path_round_trips_per_page` allowed 15 statements, and a new page already used all of them.
  Evidence: the full suite failed with 16. The limit is now 16 for a new text and stays 15 for an unchanged page.

## Decision Log

- Decision: a version is written by one `INSERT ... SELECT` from `document`, after the upsert and in the same transaction.
  Rationale: the upsert holds the row lock, and a new statement sees everything committed before that lock was granted. So `max(version_no) + 1` is correct without another lock. The text does not travel to the database twice.
  Date/Author: 2026-12-28.
- Decision: compare the document's hash with the hash of its newest version, inside that statement.
  Rationale: the writer only knows that something changed, and that includes the author or a date. The newest version always has the hash of the document, so this comparison is the same as comparing old and new hash.
  Date/Author: 2026-12-28.
- Decision: backfilled rows have no `extractor_version`, and name an attempt only if its telemetry recorded a change of this document to exactly this hash.
  Rationale: a guess would look like a fact later. Attempts from before the `change` record existed also have no stored original, so little is lost.
  Date/Author: 2026-12-28.

## Outcomes & Retrospective

The plan was carried out as written, except for the statement limit above. A new or changed page costs 0.8 to 0.9 ms more in finalize, an unchanged page nothing measurable. A version takes 6 to 8 KB for a page with 12.7 KB of text. [ADR-0061](../../../docs/document-writer/ADR-0061-keep-every-version-of-a-pages-text.md) has all numbers. A page that shows a new date on every visit gets a version on every visit; checklist 1.5 has to deal with that.

## Context and Orientation

A crawl target (`db/models/crawler_frontier.py`) is one URL in the PostgreSQL queue. An attempt (`db/models/crawl_attempt.py`) is one visit to it. A document (`db/models/documents.py`) is the stored text of one page, found by its canonical URL. The indexer builds search rows from `document`.

`process_job` in `crawler/worker/jobs/jobs.py` fetches, parses and processes a page with no transaction open. Then `_finalize` in `crawler/worker/jobs/utility.py` writes everything in one transaction. PostgreSQL may cancel it with deadlock error `40P01`; then only `_finalize` runs again. A page costs two transactions (ADR-0056).

`_store_processed_documents` in the same file takes an advisory lock per canonical URL and calls `store_documents` in `crawler/writer/documents.py`. That writes a batch with one upsert. A URL that occurs twice in the batch is written in a second round. The upsert keeps the stored content if the incoming one is poorer (ADR-0052).

`content_hash` (`crawler/processing/fingerprint.py`) covers title, description, body, headings and code blocks. Author, tags, dates and other metadata are not part of it.

The original responses are in WARC files (ADR-0060). The attempt row says where. `drishti raw clean` moves records and clears those columns, so a version must refer to the attempt and not copy the position.

## Plan of Work

Add `DocumentVersion` in `db/models/document_version.py` and a revision after `b7d2c9e41f06`. The revision creates the table, copies each document as version 1, and only then builds the indexes.

Add `EXTRACTOR_VERSION` to `crawler/processing/processing.py`. A test pins the fingerprint of a fixed page to it, so a change of the output cannot go unnoticed.

In `store_documents`, after the upsert of each round, run one insert for the documents whose stored data changed. `store_documents` gets the attempt ID from `_finalize`.

Add `crawler/page_versions.py`, which finds the document of a URL and its versions, and register `versions` in `crawler/monitor.py`, which owns the `drishti` command.

## Concrete Steps

Working directory: repository root. The database must be disposable and have `test` in its name.

    $env:DATABASE_URL = "postgresql+asyncpg://postgres@127.0.0.1:55482/versions_test"
    $env:TEST_DATABASE_URL = $env:DATABASE_URL
    poetry run alembic upgrade head
    poetry run pytest tests/crawler/worker/test_page_versions.py tests/crawler/worker/test_version_migration.py -q

## Validation and Acceptance

Given a page that changes from A to B and back to A, the command lists three versions. An unchanged visit, a `304`, a change of author only, a rejected poorer text and a removed page add none. The tests named above fail before the change and pass after. `test_write_path_round_trips_per_page` counts 2 transactions and at most 16 statements for a new page, 15 for an unchanged one. Ruff is clean, Pyright reports at most 41 errors, and `alembic upgrade head`, `downgrade -1`, `upgrade head` and `check` pass. A skipped database test is not acceptance.

## Idempotence and Recovery

The migration runs in one transaction. If it fails, nothing changed and it can run again. `downgrade -1` drops the table with all old versions, so run it only on the disposable database.
