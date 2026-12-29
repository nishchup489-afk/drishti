---
id: ADR-0061
title: Keep the text of every version of a page in its own table
status: accepted
date: '2026-12-28'
area: crawler
feature: document-writer
code:
- db/models/document_version.py
- db/migrations/versions/c5e8a13b7d24_document_versions.py
- crawler/writer/documents.py:_add_versions
- crawler/processing/processing.py:EXTRACTOR_VERSION
- crawler/page_versions.py
- crawler/monitor.py:versions
supersedes: null
superseded_by: null
related:
- ADR-0011
- ADR-0021
- ADR-0052
- ADR-0056
- ADR-0060
---

# ADR-0061: Keep the text of every version of a page in its own table

## TL;DR

When the text of a page changes, finalize saves the new text as a row in `document_version`, in the same transaction as the document. The text of every version is kept forever. `document` still holds the newest text, so search and the indexer work as before.

## Context

Drishti overwrote the old text when a page changed. The originals in WARC files (ADR-0060) cannot replace a history, because `drishti raw clean` may delete one 30 days after it was replaced. Speed is a main goal of 2.0, and a page may cost only two transactions (ADR-0056).

## Decision

### When a version is saved

| Visit | New version |
| --- | --- |
| New page | yes, number 1 |
| Another `content_hash` than the stored one | yes |
| Same text, or a `304` | no |
| Only the author, a date, tags or other metadata changed | no; `document` is updated as before |
| Poorer text that ADR-0052 rejects | no |
| Page removed (`404`, `410`) | no; its versions stay |
| Page returns with the same text | no |
| Page returns with another text | yes |

`content_hash` covers title, description, body, headings and code blocks. A page that changes from A to B and back to A has three versions. The entries of feeds and API answers follow the same rules.

### What is saved

`document_version` holds the document ID, `version_no`, `fetched_at`, `content_hash`, title, description, body, `metadata`, `extractor_version` and `crawl_attempt_id`.

- `metadata` is the document's metadata, with headings and code blocks, but without `acquisition_provenance` and `content_source_id`. Those two describe who found the page.
- `fetched_at` is the time the download ended.
- `crawl_attempt_id` is the visit that brought the text. That row says where the original is. The version does not copy the position, because `drishti raw clean` moves records.
- Author, publication date and document type are only in `document`.

There is no link to the previous version. It is the one with the next lower number.

### How it is saved

After each upsert round, one `INSERT ... SELECT` copies the changed documents into `document_version`. It takes the highest number of the document plus one, and skips a document whose newest version already has the same hash. If no document changed, the statement does not run. The statement is built once per process, because building it for each page took longer than running it (1.0 ms against 0.4 ms in total).

The upsert locks the document row until commit. A second writer waits there, and its next statement sees the version that the first one saved. The unique constraint on `(document_id, version_no)` is a second guard. A finalize repeated after a deadlock starts from nothing, so it saves the version once.

### Extractor version

`EXTRACTOR_VERSION` in `crawler/processing/processing.py` is a number that stands for parsing, normalization and the fingerprint together. Raise it by one when a change gives another text for the same page. A test pins the fingerprint of a fixed page to the number and fails if only one of them changes.

After such a change, pages get a new version although the site did not change them. The two versions then have different extractor versions.

`extractor_version` names the parser that made the text and never changes. If `drishti replay --apply` proves that a newer parser gives the same text, `confirmed_extractor_version` names that one. `replayed` marks a version that a replay made (ADR-0064).

### Existing documents

The migration copies each document as its version 1.

- `crawl_attempt_id` is set only if that attempt recorded that it changed this document to exactly this hash. The newest such attempt counts. `fetched_at` is then the time of its download.
- Otherwise `crawl_attempt_id` is null and `fetched_at` is the document's `updated_at`. **That date means "the page had this text by then".** The text can be older, because a change of the author also moves `updated_at`.
- `extractor_version` is null in every copied row.

### The command

`drishti versions <url>` lists number, date, title and what became of the original, oldest first. It finds the document by its canonical URL. If there is none, it takes the document that the newest visit to this URL brought.

| Original | Meaning |
| --- | --- |
| `stored` | The database has a position for it. `drishti raw show` also checks the file |
| `deleted` | `drishti raw clean` deleted it |
| `not stored` | The visit is from before originals were kept |
| `unknown` | Copied by the migration without a certain visit |

## Options considered

| Option | Pros | Cons | Verdict |
| --- | --- | --- | --- |
| Full text per version in a second table | Every version is read alone; `document` stays as it is | One text stored twice for each page | chosen |
| Only differences between versions | Less space | Reading one version needs all before it; one damaged row breaks the rest | rejected |
| All versions in `document` | No copy of the newest text | Every search and index query needs a filter, on a much larger table | rejected |
| Only originals, extract again when needed | No text stored twice | Originals are deleted after 30 days | rejected |
| Send the text again as parameters | Simple insert | The text travels twice | rejected |
| Database trigger | No code in the writer | Hidden, and it knows neither the visit nor the extractor version | rejected |
| `RETURNING old.content_hash` in the upsert | Skips the statement when only metadata changed | Needs PostgreSQL 18; CI runs 17 | rejected |
| Delete old versions after some time | Less space | Loses the history, which is the goal | rejected by the owner |

## Why

A copy inside the database needs no second transfer of the text. PostgreSQL also copies long, already compressed values without compressing them again. An unchanged page, the most frequent case in a recrawl, pays nothing.

## Consequences

- Gained: the full history of each page's text, also after its originals were deleted.
- Accepted limitations / tech debt:
  - **A page that shows a new date or counter on every visit gets a new version on every visit.** See the sizes below. Diffs (checklist 1.5) decide which changes matter.
  - A new or changed page takes one more statement. The limit in `test_write_path_round_trips_per_page` went from 15 to 16. An unchanged page keeps 15.
  - If only metadata changed, the statement runs and saves nothing.
  - The version of a feed entry names the visit to the feed. `drishti raw show` finds that response under the feed's URL, not the entry's.
  - The database must be migrated while no crawler runs. An older crawler would save documents without versions. The next new text of such a page is then saved, but the text in between is lost.
- What now depends on this decision: diffs (1.5) and adaptive recrawl (1.6).

## Invariants

- The newest version of a document has the document's `content_hash`.
- The versions of a document are numbered 1, 2, 3 and so on without a gap.
- A document and its version are committed together or not at all.
- Two consecutive versions have different hashes.

## Failure modes

- Finalize fails: neither the document nor the version is stored.
- The migration fails: it runs in one transaction, so nothing changed.
- **Downgrading drops the table and with it every older text.**

## Evidence

Measured on Windows 11, Python 3.14, PostgreSQL 18 and an SSD, with 139 saved documentation pages that have 12.7 KB of body text on average.

Time of one finalize, average of the medians of 4 runs each, old and new code in turn:

| Page | Before | After | Statements |
| --- | --- | --- | --- |
| New | 14.2 ms | 15.0 ms (+0.8 ms) | 7 → 8 |
| Text changed | 14.2 ms | 15.1 ms (+0.9 ms) | 7 → 8 |
| Only a date in the text changed | 14.3 ms | 15.1 ms (+0.9 ms) | 7 → 8 |
| Unchanged | 14.1 ms | 14.1 ms | 7 → 7 |

Other programs were using the computer during these runs. On the idle computer, the old code took about 10 ms. These pages have no links and no progress events, so the count is lower than the 16 in the test.

| Crawl speed on a fake web, all pages new (4 workers, 400 hosts, 4 runs each) | Before | After |
| --- | --- | --- |
| At full load | 168 requests/s | 166 requests/s (−1%) |

Single pairs differed by −4% to +2%, so the 1% is within the noise. The fake pages are about 3 KB. A statement built for every page had cost 7%.

Disk space per version, with indexes:

| Version | Bytes |
| --- | --- |
| First version of a page | 7,544 |
| Changed text | 6,129 |
| Only a date in the text changed | 7,838 |

PostgreSQL compresses each text alone, so a small change costs as much as a new page. One million versions take about 7.5 GB. A page that shows a new date and is visited daily adds 2.9 MB per year, and 10,000 such pages add 29 GB.

Migration of 100,000 documents (845 MB) and 1,000,000 attempts (384 MB): 12 seconds. The new table took 813 MB. Allow as much free disk space as `document` uses, and more for the write-ahead log.

- Repeat with `tests/benchmarks/bench_versions.py` and `tests/benchmarks/fake_web_load.py`.
- Assumed: other sites have texts of similar size.
- Not tested: a real crawl database, and a migration that runs out of disk space.
- Tests: `tests/crawler/worker/test_page_versions.py`, `tests/crawler/worker/test_version_migration.py`, `tests/crawler/processing/test_extractor_version.py`.

## Revisit when

- `document_version` takes more than half of the database's disk.
- Saving versions takes more than a quarter of finalize in a real crawl.
- More than a tenth of all visits save a version that differs only in a date or a counter.

## Rules for future changes

- Do not delete a saved version or change its text.
- Save a version only in the transaction that writes its document.
- Do not add a statement for unchanged pages.
- Do not copy the WARC position into a version. Refer to the attempt.
- Raise `EXTRACTOR_VERSION` when the same page would give another text.
- Leave the attempt or extractor version null if it is not certain.
- Before editing, check the upsert and its row locks in `store_documents`.
- Regression tests that must keep passing: `test_page_versions.py`, `test_version_migration.py`, `test_extractor_version.py`, `test_write_path_round_trips_per_page`.
