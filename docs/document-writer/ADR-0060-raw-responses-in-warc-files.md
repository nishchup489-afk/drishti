---
id: ADR-0060
title: Keep the original response of every parsed page in local WARC files
status: accepted
date: '2026-12-27'
area: crawler
feature: document-writer
code:
- crawler/writer/raw_pages.py
- crawler/raw_show.py
- crawler/raw_clean.py
- crawler/records.py:HttpExchange
- crawler/records.py:StoredResponse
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

The worker saves the original response of every parsed page in a WARC file under `data/warc/` before it stores the page. The attempt row says where the record is. This makes any stored page traceable to its exact response, and lets a new parser run without the network. `drishti raw clean` deletes an original 30 days after a newer one replaced it. A page's newest original always stays.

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

A `revisit` names the original it refers to by record ID, URL and date. The writer reads these from the original itself and checks all of it, so a missing or damaged original is noticed.

`WARC-Date` is the time the answer had arrived. The duration of the fetch stays in the attempt's telemetry.

### Truthful headers

The fetcher keeps header names, order, case and repeats as received (`HttpExchange`). It asks for an uncompressed body and refuses a compressed one, so a compressed body is never stored. Chunked transfer is already undone when the body arrives.

A header that does not describe the stored body gets the prefix `X-Crawler-`: every `Transfer-Encoding`, a `Content-Length` with another length, and a `Content-Encoding` other than `identity`. The value stays readable, and no reader tries to decode the body twice. In a `revisit` for an identical `200`, `Content-Length` describes the body in the original.

### Files

- FastWARC writes them. Each record is its own gzip member, so file, offset and length are enough to read one record.
- Each process creates its own files, named `drishti-<UTC time>-<process id>-<random>.warc.gz`, and never opens an earlier one for writing. It starts a new file once the current one has reached 1 GB.
- Page jobs share one writer. Compression runs outside its lock. The append runs inside it, in a thread, so the event loop stays free.
- `fsync` runs before the writer returns, because PostgreSQL makes the pointer durable at commit. `fsync` of a file saves its content, not its name, so on Linux and macOS the writer also syncs the folder of each new file and the parent of each folder it creates.
- A process holds a system lock on its current file until it closes it. The system drops the lock when the process ends, even if it is killed. A file without a lock is therefore never written again.
- Only the local disk is supported.

### The pointer

`crawl_attempt` gets `warc_file` (name only), `warc_offset`, `warc_length`, `payload_digest` and `warc_refers_to_id`. The last is set only for a `revisit` and is the attempt that holds the original.

`crawl_target` gets `raw_attempt_id`, the attempt that holds the newest original, and `last_full_fetch_at`.

A full download sets `last_full_fetch_at`, even if the bytes are the same. A `304` does not. A `304` without a readable original clears it.

### Order of work

Fetch, parse, write the record, finalize. The write has no open transaction. A finalize repeated after a deadlock neither fetches nor writes again. If the write fails, the attempt fails with `error_category` `persistence`, nothing is stored, and the target is retried with the normal backoff. A record whose finalize failed stays in the file without a pointer.

### Reading

`read_raw_record` in `crawler/writer/raw_pages.py` is the only reader. It opens the file at the stored offset and reads the stored length, so damage elsewhere in the file does not matter. It returns a record only if all of this holds:

1. The file exists and holds that many bytes at that position.
2. The bytes are exactly one gzip member with a correct checksum. zlib checks this, because FastWARC accepts a member that was cut off.
3. The record has the expected type and the payload digest from the database.
4. For an original, the SHA-256 digest of the body is that same digest.

Otherwise it raises `RawRecordError` with the reason. Nothing is returned in part.

`drishti raw show <url> [--at <date or time>]` shows the newest visit, or the newest one that started at or before `--at`. The URL is normalized as in the frontier. If several sources have the URL, the newest visit of all of them counts. The command also compares the record's URL and time with the visit's telemetry, because two visits can have the same body.

Only the body goes to stdout. The visit, the visit that stored the body, and the response headers go to stderr. On a terminal, control and invisible characters are printed as escapes such as `\x1b`. `--output` saves the exact bytes to a new file, because Windows PowerShell 5.1 changes redirected bytes. The command uses a read-only transaction and never writes to `data/warc/`.

### Recovery

Before the worker sends validators, it reads and checks the whole original. If that fails, it sends none, and the server returns the full page. That page is then stored as a new original, even if its bytes are the same. The check runs in a thread and outside any transaction. If the original becomes unreadable between the check and a `304`, the next visit downloads the page.

A damaged record stays in its file and the attempt keeps its pointer, so `raw show` still reports the damage for that visit.

### Retention

- A page's newest original is never deleted, whatever its age.
- An original is deleted once it was replaced at least 30 days ago (`REPLACED_ORIGINAL_PERIOD` in `config/crawler.py`). The time counts from when the next original of the same page was saved (`finished_at`), even if that one was deleted since.
- An unchanged page keeps its original. A `304` or identical `200` does not replace it.
- `revisit` records stay, also when their original was deleted. They take about 1 KB and show when the page was seen unchanged, and with which headers.
- Attempt rows, documents, `payload_digest` and `warc_refers_to_id` stay. Only `warc_file`, `warc_offset` and `warc_length` of the deleted original become null.
- Deletion runs only when someone types `drishti raw clean --apply`. Without `--apply` the command makes the same checks and changes nothing.

**A deleted original cannot be shown or replayed again.** That holds for its own visit and for every visit that refers to it. `raw show` then says that the copy is no longer stored.

The foreign key on `raw_attempt_id` stops anyone from deleting the attempt with the newest original.

### How a file is cleaned

A record cannot be cut out of a file, so the command copies the records to keep into a new file. It handles one file at a time, and the one with the most to free comes first.

It leaves a file alone and says why if:

- a process still holds its lock;
- a visit that may have written to it has not finished. That is any unfinished attempt that started before the file's last change and whose lease ended less than an hour ago or is still running. An hour also covers a clock that differs from the database's;
- less than 20% of its stored bytes can go. So at most four bytes are copied for each byte freed. A file with nothing to keep is always deleted;
- the copy would leave less than 1 GB free on the disk;
- a record that must stay is missing or damaged;
- it is missing, or its name is not one the crawler makes.

Files that the database does not know are never touched. For all others:

1. Write a note, `<file>.clean`, with the name of the new file and one attempt whose original will go. Flush it to disk.
2. Copy each record to keep and its request, byte for byte, into a new file. Flush it, then read every record back and compare it.
3. In one transaction, move the pointers of the kept records and clear those of the deleted ones. If one of them changed meanwhile, or anything else still points to the old file, roll back.
4. Delete the old file, then the note.

Records without a pointer are not copied.

A run with `--apply` first finishes every note it finds. The database decides. If the attempt in the note still points to the old file, step 3 never happened and the new file goes. If its pointer is null, step 3 happened and the old file goes. Any other answer means that the files belong to another database, and the command stops. It never deletes a file that something points to.

A lock on `data/warc/clean.lock` keeps a second cleanup out. The empty file stays there.

## Options considered

| Option | Pros | Cons | Verdict |
| --- | --- | --- | --- |
| WARC files on local disk, pointer on the attempt | Standard format, one record readable alone, small rows | Files and database can disagree | chosen |
| Bodies in PostgreSQL | One transaction for everything | Large rows, larger backups, slower vacuum | rejected: cost grows with every page |
| `warcio` as the writer | Pure Python, widely used | Speed not compared here | kept as a test dependency, to check the files with a second reader |
| All pointer columns on the target | One table | Loses the pointers of earlier visits, which page versions (checklist 1.4) need | rejected |
| A separate table for raw records | Clean separation | One more insert per page for a one-to-one relation | rejected |
| Original's record ID, URL and date in the database | No file read for a `304` | Three more columns, and a missing file stays hidden | rejected |
| Check only that the file exists before sending validators | Slightly less work | Damage is found only after a `304`, so the page is recovered one visit later | rejected: the full check costs well under 1 ms |
| Mark damaged originals in a new column | No file read before the request | Needs a scan that finds the damage first | rejected: the check needs no stored state |
| Keep one original per file, so that deleting needs no copy | Simple deletion | Millions of small files; slow to back up and list | rejected |
| A table for cleanups in progress | No note files | One more table for a state that lives for seconds | rejected: the note proves the same |
| Treat a file without pointers as garbage | No note needed | A wrong or restored database would delete everything | rejected |
| Recognise a live crawler by the process ID in the file name | No lock | The system reuses process IDs | rejected |
| Delete a `revisit` with its original | Frees about 1 KB each | Loses the proof that a page was seen unchanged | rejected |
| S3 storage or a storage interface | Off the machine | No crawl needs it yet | deferred |

## Why

Two columns on the target answer the two questions asked before every request: is there a raw copy, and how old is the last full download. They are read in the statement that locks the target, so a page still costs two transactions.

The pointer sits on the attempt because an attempt is one visit and a record is one response. A moved record then needs one row changed, and every `revisit` still finds it through the attempt.

## Consequences

- Gained: exact originals for replay, inspection and page versions.
- Accepted limitations / tech debt:
  - **The files can hold cookies that sites set, and anything else in a response.** Treat `data/warc/` as private. It is ignored by Git. Drishti sends no cookies or credentials, so the request records hold none.
  - A page marked `noindex` is still stored raw. Only its document is held back.
  - Disk use still grows with the number of pages and with changes in the last 30 days. Replaced originals go only when someone runs the cleanup, and up to a fifth of a file can wait.
  - Files and database must be backed up together. A database backup from before a cleanup points to files that are gone.
  - **Crawlers started before this version hold no lock.** Restart them before the first cleanup. Windows also refuses to delete a file that is open, but other systems do not.
  - Every page crawled before this change is downloaded in full once.
- What now depends on this decision: the rule for sending validators (ADR-0059), and later replay (checklist 1.3) and page versions (1.4).

## Contract for reading, moving and deleting records

- Newest originals: join `crawl_target.raw_attempt_id` to `crawl_attempt.id`.
- Original of a `revisit`: follow `warc_refers_to_id` once. It never points to another `revisit`.
- A replaced original: `warc_file` is set, `warc_refers_to_id` is null, and no target points to it. It was replaced when the next original of the same target was stored.
- A deleted original: `warc_file` is null, `payload_digest` is set and `warc_refers_to_id` is null.
- The `request` record directly follows its `response` or `revisit`. `warc_length` covers only the first of the two.
- To move a record, copy it with its request, call `fsync`, then change `warc_file`, `warc_offset` and `warc_length` on that one attempt.
- To delete a record, set those three columns to null and keep the digest. It marks the attempt as an original, and an older one may still count its 30 days from it.
- If a record moves while its page is being fetched, the worker may not find it. That costs one more full download.
- Nothing deletes attempts today. Deleting many would need indexes on `raw_attempt_id` and `warc_refers_to_id`.

## Invariants

- No document from a fetched response is stored unless its record is on disk.
- `raw_attempt_id` never points to a `revisit`.
- A record in a file is never changed. Only a failed append is cut off.
- A WARC file is deleted only when no attempt points to it.

## Failure modes

- Disk full: the partial record is cut off, the attempt fails, and the target is retried.
- Crash after the write: the record has no pointer. The page is fetched again when its lease expires.
- Crash during the write: the file ends in a partial record that no pointer leads to. Earlier records stay readable by offset. The file is not repaired.
- Cleanup killed, or the database or disk fails during it: nothing that a visit points to is lost. Until the transaction commits, the old file is complete. After it, the new one is. The next run with `--apply` deletes the file that is not needed.
- Someone has the old file open on Windows: the pointers already lead to the new file. The old one stays until the next run.
- Damaged or missing file: `raw show` ends with an error and exit code 1. Other records in the file stay readable. The page is downloaded in full at its next visit.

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

Cost of checking the original before a conditional request, on 60 saved documentation pages of 92 KB on average, already in the system's file cache:

| Median | 95th percentile | Slowest |
| --- | --- | --- |
| 0.26 ms | 0.61 ms | 1.6 ms |

A `304` costs this twice, because the writer checks the original again before it refers to it. A page without validators skips the check before the request.

| Recrawl on a fake web in which every page answers `304` (4 workers, 400 hosts, 6,000 pages, 4 runs each) | Before | After |
| --- | --- | --- |
| At full load | 329 requests/s | 320 requests/s (−2.5%) |

Single pairs differed by −9% to +1%, so the 2.5% is within the noise. The fake pages are about 3 KB. Reading from a slow or uncached disk was not measured.

Cleanup, measured on the same machine:

| Sample | Result |
| --- | --- |
| One file of 211 MB with 13,000 records, of which 3,000 can go | 63 MB freed in 15 s with `--apply`; the preview took 11 s, and 5 s with the file in the system's cache |
| Moving 50,000 pointers in one transaction, 1,000,000 attempts | 1.2 s |
| Finding the 5,000 records of one file among 1,000,000 attempts | 128 ms without `ix_crawl_attempt_warc_file`, 4 ms with it |
| Finding all files with something to delete among 1,000,000 attempts | 4.0 s, once per run |
| Saving a visit, 4 connections | 0.296 ms without the index, 0.299 ms with it |

The index takes 7 MB. The 50,000 pointers are what a full file of 1 GB holds at 20 KB per page. Only the rows of that file are locked meanwhile.

In another test, the command was killed 9 times at random moments while two crawler processes saved 4,395 visits. After every kill, each stored record that the database pointed to could be read. After a last full run, the folder held no other file than `clean.lock` without a pointer, and `warcio` read every record.

- Repeat with `tests/benchmarks/bench_raw_pages.py` and `tests/benchmarks/fake_web_load.py`.
- Assumed: other sites have pages of similar size.
- Not tested: a disk that is really full, and a power cut. The tests simulate the first and kill the process instead of the second. The folder sync of the writer and the cleanup on Linux runs only in CI.
- Tests: `tests/crawler/writer/test_raw_pages.py`, `tests/crawler/worker/test_raw_storage.py`, `tests/crawler/worker/test_raw_clean.py`.

## Revisit when

- `data/warc/` passes half of the free disk space.
- Workers run on more than one machine.
- Writing takes more than 5% of a page's total time in a real crawl.

## Rules for future changes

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
- Regression tests that must keep passing: `test_raw_pages.py`, `test_raw_storage.py`, `test_raw_clean.py`, `test_write_path_round_trips_per_page`.
