# Execution plan: preview what today's parser would change

This plan follows PLAN.md at the repository root. It is a living document. It covers part 1 of checklist 1.3. Saving the result (`--apply`) is part 2 and not part of it.

## Purpose / Big Picture

After this change, `poetry run drishti replay <url>` reads the saved original of a page again with today's parser and shows what would change. Without a URL it does that for every page and prints a summary. It downloads nothing and saves nothing. See it by running `poetry run pytest tests/crawler/worker/test_replay.py -q`, which crawls fake pages through the real worker job and replays them.

## Progress

- [x] (2026-12-28) Read the parse, write and diff code, and set up a disposable PostgreSQL 18.
- [x] (2026-12-28) `crawler/replay.py` and the command.
- [x] (2026-12-28) Preview wording in the diff and its terminal view.
- [x] (2026-12-28) Tests.
- [x] (2026-12-28) Speed on 400 generated pages.
- [x] (2026-12-28) ADR-0063, overview, project log, README, checklist.
- [x] (2026-12-28) Ruff, Pyright, full suites, review of the diff.
- [x] (2026-12-28) Profile of realistic pages.
- [x] (2026-12-28) `--cores`, with tests for equal output, a process that dies, and Ctrl+C.
- [x] (2026-12-28) Speed and memory with 1, 2, 4, 10 and 20 cores.

## Surprises & Discoveries

- Observation: a body that did not change is parsed again, with the headers of the new answer.
  Evidence: `test_page_without_text_stays_without[noindex-later]`. The headers of the stored original would give a text that the crawler no longer saves.
- Observation: a progress bar that shows nothing still wrote an empty line to a file.
  Evidence: the first test run failed on it. The bar is now switched off outside a terminal.
- Observation: `content_hash` covers the title, description, headings and code blocks, not only the body.
  Evidence: `crawler/processing.py`. A change of only the title is reported.
- Observation: real pages were much slower than the first generated ones.
  Evidence: the owner's replay needs about 45 minutes. Generated pages with long navigation and colored code give 4 to 6 pages per second with one core.
- Observation: the replay itself wastes nothing worth fixing. The parser takes nearly all the time.
  Evidence: a profile of 20 pages. Beautiful Soup and the copy of its tree are at the top.
- Observation: when the command was killed, its processes stayed.
  Evidence: `test_processes_end_if_the_command_is_killed` hangs without the thread that watches the first process.

## Decision Log

- Decision: compare with `document.content_hash`.
  Rationale: the writer adds a version under the same condition.
  Date/Author: 2026-12-28.
- Decision: compare with the saved text also if the newest visit found no text, and prove the comparison against the real writer.
  Rationale: a review found that such pages counted as changes. The test with the writer found two more cases.
  Date/Author: 2026-12-28.
- Decision: show every difference and do not use the noise rules.
  Rationale: the page is the same, so even a changed date line comes from the parser.
  Date/Author: 2026-12-28.
- Decision: all reads use the read-only session of the monitor, and none is open while parsing.
  Rationale: PostgreSQL refuses a write by itself, and a long run does not block a cleanup of old rows.
  Date/Author: 2026-12-28.
- Decision: look the pages up again after parsing, and repeat those that changed.
  Rationale: otherwise a page crawled at that moment would be compared with the text of another original.
  Date/Author: 2026-12-28.
- Decision: one process, no settings. Replaced by the next one.
  Rationale: 53 pages per second on small pages seemed enough for a preview.
  Date/Author: 2026-12-28.
- Decision: `--cores`, by default half of the available cores and at most 16.
  Rationale: the owner asked for it, because real pages are slow. Half keeps the computer usable, and each process needs about 0.2 GB of memory.
  Date/Author: 2026-12-28.
- Decision: a process that dies stops the replay with an error.
  Rationale: incomplete counts could look like a good result. Finding the page that caused it needs more code, and it has not happened yet.
  Date/Author: 2026-12-28.

## Outcomes & Retrospective

Pages crawled by the real job give no difference when replayed, including redirects, canonical URLs, other charsets, compressed answers and `X-Robots-Tag`. A changed parser gives a difference. Pages from real sites were not tested here. With 10 cores, the replay is about 9 times as fast as with one.

## Context and Orientation

A target is an address in the crawl queue (`crawl_target`). Each visit is a `crawl_attempt`. `crawl_target.raw_attempt_id` names the visit that stored the newest full original in a WARC file. A visit that brought the same body again stores only its headers and refers to that original (`warc_refers_to_id`). `document` holds the newest text of a page, and `document_version` holds every text. `document.last_crawl_target_id` is the address that wrote the text last.

## Plan of Work

`crawler/replay.py` loads targets in batches, reads their originals with `read_visit`, sends them through `parse_resource` and `process`, and compares the hash with the document's. `crawler/monitor.py` gets the command. `crawler/page_diff.py` and `crawler/page_diff_view.py` learn to name a side that has no version number. `read_raw_record` raises `RawRecordMissing` if the file does not exist, so missing and damaged originals can be told apart. `crawler/_worker_processes.py` starts and ends the processes for `--cores`.

## Concrete Steps

    poetry run pytest tests/crawler/worker/test_replay.py tests/crawler/worker/test_replay_cores.py -q
    poetry run drishti replay https://example.com/docs
    poetry run drishti replay
    poetry run drishti replay --cores 1

## Validation and Acceptance

`TEST_DATABASE_URL` and `DATABASE_URL` point to a migrated test database. The tests pass and none is skipped. In them, a page that did not change gives "Nothing would change", and every table and raw file is the same after a replay as before.

## Idempotence and Recovery

The command can run at any time and as often as wanted. Two runs give the same output if nothing was crawled between them. There is no migration.

## Artifacts and Notes

    Pages read again: 400
          400  same text
            0  would change
    Could not be replayed: 0
    Skipped: 0

    This was a preview. Nothing was saved.

## Interfaces and Dependencies

`replay_one(open_session, directory, normalized_url)` returns one `Result`. `replay_all(open_session, directory, cores=...)` yields the results of one page at a time. `count_pages(session)` and `Summary` make the summary. No new dependency.
