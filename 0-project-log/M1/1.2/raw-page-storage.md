# History 1.2 — Raw page storage

December 27, 2026 · Status: writing, reading and damaged files are done. Deletion is open.

## What was built

Every parsed page keeps its original response in a WARC file under `data/warc/`. [ADR-0060](../../../docs/document-writer/ADR-0060-raw-responses-in-warc-files.md) has the rules and the reasons.

1. The fetcher keeps the request, the status line and the original header list. [Fetcher](../../../crawler/fetcher/fetch.py)
2. After parsing, the worker writes the response and its request. An unchanged page gets a small `revisit` record that refers to the original. [Writer](../../../crawler/writer/raw_pages.py)
3. Finalize saves file, offset and length on the attempt, and the newest original on the target. [Finalize](../../../crawler/worker/jobs/utility.py)
4. Validators are sent only if a raw copy exists and the last full download is less than 15 days old ([ADR-0059](../../../docs/fetcher/ADR-0059-verify-unchanged-answers-with-full-downloads.md)). [Job](../../../crawler/worker/jobs/jobs.py)

5. `drishti raw show <url> [--at <date>]` prints the exact stored body. Damaged records give an error and never a wrong page. [Reader](../../../crawler/writer/raw_pages.py), [lookup](../../../crawler/raw_show.py)
6. The worker checks the whole original before it sends validators. If the original is missing or damaged, the page is downloaded in full at once.

## Measured result

A documentation page of 115 KB takes 21 KB on disk, and an unchanged visit takes 1 KB. Writing takes about 1 ms. The planning estimate of 20 KB per page was close. At full load the crawler is about 5% slower. When politeness limits the speed, there is no difference.

Checking an original of 92 KB before a conditional request takes 0.26 ms (median). In a recrawl at full load in which every page answered `304`, the crawler was about 2.5% slower, which is within the noise.

## Cases that needed care

- **A header can lie about the stored body.** Chunked transfer is undone before the body arrives, so `Transfer-Encoding: chunked` would make a reader decode it again. Such headers are renamed.
- **The original disappears between the request and the `304`.** The visit ends normally without a record, and the next visit downloads the page in full.
- **Two foreign keys between attempts and targets.** A SQLAlchemy join of the two tables now needs an explicit condition.
- **FastWARC accepts a cut-off gzip member.** The reader decompresses with zlib, which checks the length and the checksum.
- **A revisit could refer to a damaged original.** The writer used to read only the original's headers. It now checks the body too.
- **Windows PowerShell 5.1 rewrites redirected bytes.** `--output` saves the body directly.
- **FastWARC's `write` returns the uncompressed size.** The length comes from the file.

## Migration

Revision `4c1e7a9d2b60` adds five columns to `crawl_attempt` and two to `crawl_target`. All are nullable, so existing rows stay valid. `downgrade -1` drops the pointers but leaves the files.
