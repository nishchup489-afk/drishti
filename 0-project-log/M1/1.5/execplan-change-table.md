# Execution plan: remember which changes of a page are real

This plan follows PLAN.md at the repository root. It is a living document. It covers the last part of checklist 1.5, the `change` table.

## Purpose / Big Picture

After this change, Drishti keeps one row for each pair of neighbouring versions of a page. The row says if the page really changed. The indexer writes the rows while a crawl runs, and `drishti changes` reads them. See it by crawling a page twice, running `poetry run python -m indexer.worker.runner --once`, and reading the table `change`. `poetry run pytest tests/crawler/worker/test_change_recorder.py -q` does the same with fake pages.

## Progress

- [x] (2026-12-29) Read the writer, the version commands, the replay and the indexer.
- [x] (2026-12-29) Table and migration.
- [x] (2026-12-29) Recorder, and the indexer that runs it.
- [x] (2026-12-29) `drishti changes` reads the table.
- [x] (2026-12-29) Tests.
- [x] (2026-12-29) Measurements with 100,000 pairs.
- [x] (2026-12-29) ADR-0066, project log, overview, README, checklist.
- [x] (2026-12-29) Ruff, Pyright, full suites, review of the diff.

## Surprises & Discoveries

- Observation: once a version has a newer one, nothing about it changes any more.
  Evidence: `confirm_versions` writes only to the newest version of a page, under the locks of the writer. So a row stays right until the noise rules change.

- Observation: the indexer locks a new page for a moment while it indexes it, so the recorder in the same program skips some new pages in the first round.
  Evidence: `test_indexer_that_is_killed_in_the_middle` found 8 or 9 saved rows and not always 10. The next round, 10 seconds later, takes them.
- Observation: no index was needed besides the primary key.
  Evidence: `EXPLAIN` with 100,000 pairs. The search for missing rows joins two unique indexes and takes 26 ms.

## Decision Log

- Decision: the indexer records the changes, in a task of its own.
  Rationale: it already runs next to every crawl, in another process. A comparison needs the processor for up to a second, and in a crawler that would delay downloads. A command that a person runs would leave 1.6 with old rows.
  Date/Author: 2026-12-29.
- Decision: `drishti changes` stays read-only. It compares a pair itself if the pair has no row yet.
  Rationale: it then misses nothing, and a command that lists things does not write.
  Date/Author: 2026-12-29.
- Decision: the recorder skips a page or crawl target that another transaction has locked, and takes it in the next round.
  Rationale: a crawler locks its target first and the page after that. A recorder that waited for one while it held the other could deadlock with it.
  Date/Author: 2026-12-29.
- Decision: the names of the noise rules are stored too.
  Rationale: `drishti changes` prints how many pairs each rule explains. Without the names it would have to compare all of them again.
  Date/Author: 2026-12-29.

## Outcomes & Retrospective

Drishti now knows for each new version if the page really changed, a few seconds after the crawl and without a new program. `drishti changes` prints the same as before and is up to 100 times faster. The rows were not tested in a long crawl of real sites. Whoever builds 1.6 must not read a missing row as "no change", because the indexer may not be running.

## Context and Orientation

`document` holds the newest text of a page. `document_version` holds every text, numbered from 1 without gaps. `extractor_version` in it says which parser made a text, and `replayed` says that `drishti replay --apply` made it from the same original as the version before. A target is an address in the crawl queue (`crawl_target`). `crawl_attempt` has one row for each visit of a target, and a version refers to the visit that brought it.

`crawler/page_diff.py:compare_versions` compares two versions line by line and marks each change that a rule in `crawler/page_noise.py` explains, such as a new "last updated" date. `crawler/page_changes.py` lists the pages that changed, for `drishti changes`. It compares every pair again each time.

The indexer (`indexer/worker/runner.py`) is a second program that builds the search rows. With `--forever` it looks for new work every 10 seconds.

## Plan of Work

`db/models/version_change.py` and a migration add the table. `crawler/page_noise.py` gets `NOISE_RULES_VERSION`. The new module `crawler/change_recorder.py` finds pairs without a current row, compares them outside of a transaction, and saves them 10 at a time. `indexer/worker/runner.py` runs it. `crawler/page_changes.py` reads the rows and skips the comparison of pairs that it only counts.

Not part of this plan: any use of the rows by the scheduler (1.6).

## Concrete Steps

    poetry run alembic upgrade head
    poetry run pytest tests/crawler/worker/test_change_recorder.py tests/crawler/worker/test_page_changes.py -q
    poetry run python -m indexer.worker.runner --once

## Validation and Acceptance

Each kind of change gets its row. A second run writes nothing. Two recorders at once and a killed recorder leave each pair with exactly one row. `drishti changes` prints the same with and without rows. The database is a disposable one, and a skipped test does not count. Ruff, Pyright, and the migration up, down and up again pass.

## Idempotence and Recovery

The rows can be computed again at any time from `document_version`. `alembic downgrade -1` drops the table, and after an upgrade the indexer fills it again.

## Interfaces and Dependencies

No new dependency and no new setting. `record_changes(session_factory, *, shard_count=1, shard_index=0) -> int` records everything that is missing and returns the number of saved rows.
