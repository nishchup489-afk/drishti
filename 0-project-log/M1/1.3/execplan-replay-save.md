# Execution plan: save what today's parser reads

This plan follows PLAN.md at the repository root. It is a living document. It covers part 2 of checklist 1.3. Part 1, the preview, is in `execplan-replay-preview.md` in this folder.

## Purpose / Big Picture

After this change, `poetry run drishti replay --apply` saves the text that today's parser reads from the saved originals, and `poetry run drishti replay <url> --apply` does it for one page. Without `--apply` the command stays a read-only preview. Nothing is downloaded. See it by running `poetry run pytest tests/crawler/worker/test_replay_apply.py -q`, which crawls fake pages through the real worker job, changes the parser and saves the result.

## Progress

- [x] (2026-12-28) Read the writer, the replay, the version commands and the indexer.
- [x] (2026-12-28) Migration and model.
- [x] (2026-12-28) `--apply`.
- [x] (2026-12-28) `drishti versions`, `diff` and `changes`.
- [x] (2026-12-28) Tests, with a killed command and two writers at once.
- [x] (2026-12-28) Speed on 3,000 pages that change and 3,000 that do not.
- [x] (2026-12-28) ADR-0064, overview, project log, README, checklist.
- [x] (2026-12-28) Ruff, Pyright, full suites, review of the diff.

## Surprises & Discoveries

- Observation: setting `extractor_version` of a proven text to today's version would spoil an older comparison.
  Evidence: a page has versions 1 and 2, both made by parser 1, and version 2 is a real change. If version 2 is set to parser 2, `drishti changes` says that this change may come from the parser.
- Observation: saving costs almost nothing next to parsing.
  Evidence: 3,000 pages took 91 seconds in the preview and 93 seconds with every text saved.

## Decision Log

- Decision: a second new column, `confirmed_extractor_version`, holds the proof that a newer parser gives the same text. `extractor_version` keeps saying which parser made the text.
  Rationale: see the surprise above. Both facts are needed: the older one to compare with the version before, the newer one to compare with the version after.
  Date/Author: 2026-12-28.
- Decision: compare the pages first without a lock, and again inside the transaction that saves them.
  Rationale: a database that is up to date needs no lock and no write. The second comparison uses the same function, so it notices everything that changed in between.
  Date/Author: 2026-12-28.
- Decision: `document` gets no `extractor_version`.
  Rationale: its text equals its newest version, which has it.
  Date/Author: 2026-12-28.

## Outcomes & Retrospective

`--apply` saves exactly the text that the writer would save, for 108 combinations of page history and parser. A kill, Ctrl+C, a lost connection, a deadlock, a second run at the same time and a crawl at the same time were all tried on a real database, and none left a half page or a text twice. Pages from real sites were not tested here.

## Context and Orientation

`document` holds the newest text of a page. `document_version` holds every text, numbered from 1. `extractor_version` in it says which parser made a text (`EXTRACTOR_VERSION` in `crawler/processing/processing.py`). A target is an address in the crawl queue (`crawl_target`), and `document.last_crawl_target_id` is the address that wrote the text last. An original is the saved answer of the server. A replay reads it again.

`crawler/worker/jobs/utility.py` saves a crawled page. It takes PostgreSQL advisory locks, which are locks on names, for the canonical URL and the hash of each document in sorted order. `crawler/writer/documents.py` has the statements.

## Plan of Work

A migration adds `replayed` and `confirmed_extractor_version` to `document_version`. `crawler/writer/documents.py` gets the shared lock function and `save_replayed`, which updates a document and adds its version with the existing statements. `crawler/replay.py` decides for each page if it can be saved, and saves small groups in a transaction of their own. `crawler/monitor.py` gets `--apply`. `compare_versions` and `drishti changes` learn that a replayed version is a change of the parser.

A page is saved only if its text came from this same original, this address wrote it last, the canonical URL is the same, and an older or unknown parser made it. Everything else is counted with its reason.

## Concrete Steps

    poetry run alembic upgrade head
    poetry run pytest tests/crawler/worker/test_replay_apply.py -q
    poetry run drishti replay
    poetry run drishti replay --apply

## Validation and Acceptance

A second `--apply` saves nothing. A crawl after it adds no version. A removed page stays removed. A command killed in the middle leaves only complete pages, and the next run saves the rest.

## Idempotence and Recovery

Running the command again is always safe. The migration adds two columns with constant defaults and can be undone with `alembic downgrade -1`, which loses only the marks.

## Interfaces and Dependencies

No new dependency. `replay_all(open_session, directory, cores=..., save_session=None)` and `replay_one(open_session, directory, normalized_url, save_session=None)` save if they get a session that can write.
