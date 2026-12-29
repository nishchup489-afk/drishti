# Document persistence and availability

Area: crawler · Status: active

## Purpose

Persists extracted content and durable attempts. Unavailable pages retain document identity; index removal must coordinate vocabulary deltas. Original responses are kept in WARC files on local disk, and `drishti raw show` reads them back. A record and, for a new file, its name are synced to disk before PostgreSQL points to it. `drishti raw clean` deletes originals that a newer one replaced at least 30 days ago; those cannot be replayed (ADR-0060). `document` holds the newest text of a page, and `document_version` holds every text it has had. `drishti versions` lists them (ADR-0061), and `drishti diff` shows what changed between two of them. The indexer records in the table `change` which of these changes are real (ADR-0066). `drishti changes` lists the pages that changed recently (ADR-0062). `drishti replay` reads the newest originals again and shows what today's parser would change, without saving it (ADR-0063). With `--apply`, it saves a new text if a newer parser is the only reason for it (ADR-0064).

Reviewed against `facd333` on 2026-11-02. “Active” means implementation exists, not that it is integrated into every caller or production-verified.

## Code

- [`crawler/writer/raw_pages.py`](../../crawler/writer/raw_pages.py)
- [`crawler/raw_show.py`](../../crawler/raw_show.py)
- [`crawler/raw_clean.py`](../../crawler/raw_clean.py)
- [`crawler/writer/documents.py`](../../crawler/writer/documents.py)
- [`crawler/page_versions.py`](../../crawler/page_versions.py)
- [`crawler/page_diff.py`](../../crawler/page_diff.py)
- [`crawler/page_changes.py`](../../crawler/page_changes.py)
- [`crawler/page_noise.py`](../../crawler/page_noise.py)
- [`crawler/change_recorder.py`](../../crawler/change_recorder.py)
- [`crawler/replay.py`](../../crawler/replay.py)
- [`crawler/_worker_processes.py`](../../crawler/_worker_processes.py)
- [`crawler/src/crawler/writer`](../../../crawler/src/crawler/writer)
- [`crawler/src/crawler/worker/jobs/utility.py`](../../../crawler/src/crawler/worker/jobs/utility.py)

## How-it-works docs

- [`crawler/src/crawler/writer/docs/developers_eye_writer_docs.md`](../../../crawler/src/crawler/writer/docs/developers_eye_writer_docs.md)

## Records

| ID | Type | Title | Status |
| --- | --- | --- | --- |
| [ADR-0011](ADR-0011-soft-availability-for-removed-pages.md) | decision | A 404 or 410 marks stored documents unavailable instead of deleting them, and they can come back | accepted |
| [ADR-0021](ADR-0021-extracted-content-and-writer-ownership.md) | decision | Persist extracted documents rather than raw HTML in the primary store | accepted |
| [ADR-0036](../../indexer/vocubulary/ADR-0036-vocabulary-maintenance-and-lock-boundary.md) | decision | Keep vocabulary maintenance transactional and rebuild it with a one-shot CLI | accepted |
| [ADR-0050](ADR-0050-feed-records-never-replace-fetched-pages.md) | decision | A feed or API record never replaces a fetched page, and only a page can remove or revive one | superseded |
| [ADR-0052](ADR-0052-acquisition-provenance-and-content-quality.md) | decision | Preserve first acquisition ownership and reject poorer replacement content | accepted |
| [ADR-0060](ADR-0060-raw-responses-in-warc-files.md) | decision | Keep the original response of every parsed page in local WARC files | accepted |
| [ADR-0061](ADR-0061-keep-every-version-of-a-pages-text.md) | decision | Keep the text of every version of a page in its own table | accepted |
| [ADR-0062](ADR-0062-show-changes-and-hide-only-certain-noise.md) | decision | Show changes between versions line by line and hide only what is certainly noise | accepted |
| [ADR-0063](ADR-0063-preview-what-todays-parser-would-change.md) | decision | Preview what today's parser would change by reading saved originals again | accepted |
| [ADR-0064](ADR-0064-save-replayed-text-only-for-parser-changes.md) | decision | Save the result of a replay only if a newer parser is the only reason for it | accepted |
| [ADR-0066](ADR-0066-one-row-for-each-change.md) | decision | Keep one row for each change of a page, written by the indexer | accepted |
| [EXP-0014](EXP-0014-noise-rules-on-real-pages.md) | experiment | Whether the noise rules hide only noise on real pages | done |
| [INC-0037](INC-0037-thin-pages-and-competing-sources-replaced-content.md) | incident | Thin pages and competing sources replaced richer content and ownership | resolved |

## Decisions to record

The identified decisions for this feature are indexed above. Record new decisions or changed trade-offs before altering their invariants.

## Rules for future changes

- Preserve first acquisition ownership and per-target provenance; use ADR-0052
  for current producer/quality rules (supersedes ADR-0050).

- Never hard-delete a document because of a 404/410; mark it unavailable (ADR-0011).
- The indexer removes index rows and queues vocabulary deltas in its index transaction; the crawler only marks stored content unavailable (ADR-0043, ADR-0052).
- Selected page content can reset `is_available`, `unavailable_at`, `unavailable_http_status`; a rejected competing page or a feed/API record cannot revive it (ADR-0052).
- A feed or API record must not replace a fetched page (ADR-0050).
- Do not store response bodies in PostgreSQL (ADR-0021, ADR-0060). Extracted text belongs there.
- Do not store a page whose original could not be written.
- Do not delete or overwrite a page's newest original.
- Do not write a WARC record inside a transaction or inside the replayable finalize.
- Do not append to a WARC file that another process created.
- Delete or move records only through `drishti raw clean`. Do not run it from the crawler or on a schedule.
- Keep the lock on a WARC file for as long as records may be added, and never open a finished one for writing.
- Keep `payload_digest` when an original is deleted.
- Read records only through `read_raw_record`, and never return a record that failed a check.
- Do not send validators before the whole original was checked.
- Do not log header values or bodies, and do not publish `data/warc/`. The files can hold cookies.
- Do not store a header that claims an encoding or length the stored body does not have.
- Do not delete a saved version or change its text (ADR-0061).
- Save a version only in the transaction that writes its document.
- Do not add a statement for unchanged pages.
- Do not copy the WARC position into a version. Refer to the attempt.
- Raise `EXTRACTOR_VERSION` when the same page would give another text.
- Leave a version's attempt or extractor version null if it is not certain.
- Before editing how versions are saved, check the upsert and its row locks in `store_documents`.
- Hide a change between versions only if a named rule explains the whole difference. If a rule is not sure, show the line (ADR-0062).
- Always print how many changes were hidden and why.
- Keep all noise rules in `crawler/page_noise.py`. Do not add settings for them.
- Add an example folder for each new noise rule, and one for a lookalike that must be shown.
- Do not apply noise rules to code, tables, titles, headings, or a line that may be one of them. Only a relative time may be hidden in a table.
- Hide a relative time only if it grew by the time between the visits (EXP-0014).
- Hide a line that occurs more than once only if the lines above it show that it is the same one (EXP-0014).
- Hide a count only if it did not go down and is not round in both versions.
- Keep the limit on pairs of equal lines in a comparison, or measure a page with thousands of equal lines.
- Raise `NOISE_RULES_VERSION` when the same two texts would get another kind or size. (ADR-0066).
- Only a change of the kind `real` may affect when a page is crawled again.
- Record changes in the indexer, and never in a crawler.
- Do not wait for a locked page or crawl target while recording. Skip it.
- Do not save a bookmark for the recorder. Missing rows are found with a query.
- Do not change `detected_at` when a row is computed again.
- `drishti changes` must compare a pair that has no current row itself.
- Compare versions for a list with `compare_versions`, and do not copy its logic (ADR-0062).
- Bound every search through saved versions, and say in the output where it stopped.
- Print a command with a URL in it only if no shell can run a part of the URL.
- Do not download anything during a replay (ADR-0063).
- Send a replayed page through `parse_resource` and `process`, like a downloaded one. Do not copy their logic.
- Decide if a replayed page would change with `content_hash`, like the writer, and not with the noise rules. Compare new cases with the real writer in `test_replay_and_writer.py`.
- Count every page that a replay did not compare, with its reason.
- Do not hold a transaction open while a replay parses.
- Keep database work out of the processes that parse for a replay, and keep the output the same for any number of cores.
- Start processes only through `worker_processes`, so that none is left behind.
- Take the headers for a replay from the newest 200 visit with this body, not from the visit that stored it.
- Save a replayed text only if a newer parser is the only reason for the difference. Count everything else with its reason (ADR-0064).
- Set `replayed` only in `save_replayed`, and never for a visit.
- Do not change `extractor_version` of a saved version. A proof for a newer parser goes into `confirmed_extractor_version`.
- Take the locks with `lock_documents` before you write a document, and compare again after that.
- Do not move `last_seen_at` or the availability in a replay.
- Restart all crawlers after a change of the parser, before `drishti replay --apply`.
- Keep removal and revival semantics covered by persistence tests.
- Fix incremental correctness before recounting and resuming writers.
- Do not reintroduce a permanent vocabulary worker without an ADR.
- Measure contention before replacing the mutex.
