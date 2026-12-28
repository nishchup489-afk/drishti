# History 1.2 — Raw page storage

December 28, 2026 · Status: writing, reading, damaged files and deletion are done. A storage interface with S3 is open.

## What was built

Every parsed page keeps its original response in a WARC file under `data/warc/`. [ADR-0060](../../../docs/document-writer/ADR-0060-raw-responses-in-warc-files.md) has the rules and the reasons.

1. The fetcher keeps the request, the status line and the original header list. [Fetcher](../../../crawler/fetcher/fetch.py)
2. After parsing, the worker writes the response and its request. An unchanged page gets a small `revisit` record that refers to the original. [Writer](../../../crawler/writer/raw_pages.py)
3. Finalize saves file, offset and length on the attempt, and the newest original on the target. [Finalize](../../../crawler/worker/jobs/utility.py)
4. Validators are sent only if a raw copy exists and the last full download is less than 15 days old ([ADR-0059](../../../docs/fetcher/ADR-0059-verify-unchanged-answers-with-full-downloads.md)). [Job](../../../crawler/worker/jobs/jobs.py)

5. `drishti raw show <url> [--at <date>]` prints the exact stored body. Damaged records give an error and never a wrong page. [Reader](../../../crawler/writer/raw_pages.py), [lookup](../../../crawler/raw_show.py)
6. The worker checks the whole original before it sends validators. If the original is missing or damaged, the page is downloaded in full at once.
7. `drishti raw clean` lists originals that were replaced at least 30 days ago. With `--apply` it deletes them and frees the space. A page's newest original always stays. **A deleted original cannot be shown or replayed again.** [Cleanup](../../../crawler/raw_clean.py)

## Measured result

A documentation page of 115 KB takes 21 KB on disk, and an unchanged visit takes 1 KB. Writing takes about 1 ms. The planning estimate of 20 KB per page was close. At full load the crawler is about 5% slower. When politeness limits the speed, there is no difference.

Checking an original of 92 KB before a conditional request takes 0.26 ms (median). In a recrawl at full load in which every page answered `304`, the crawler was about 2.5% slower, which is within the noise.

Cleaning a file of 211 MB with 13,000 records freed 63 MB in 15 seconds. Nothing was lost when the command was killed 9 times while two crawlers ran.

## Cases that needed care

- **A header can lie about the stored body.** Chunked transfer is undone before the body arrives, so `Transfer-Encoding: chunked` would make a reader decode it again. Such headers are renamed.
- **The original disappears between the request and the `304`.** The visit ends normally without a record, and the next visit downloads the page in full.
- **Two foreign keys between attempts and targets.** A SQLAlchemy join of the two tables now needs an explicit condition.
- **FastWARC accepts a cut-off gzip member.** The reader decompresses with zlib, which checks the length and the checksum.
- **A revisit could refer to a damaged original.** The writer used to read only the original's headers. It now checks the body too.
- **Windows PowerShell 5.1 rewrites redirected bytes.** `--output` saves the body directly.
- **A file may still be in use.** A crawler locks the file it writes to, and the system drops the lock when the process ends. A record that is on disk but not saved in the database yet also keeps its file.
- **A file without pointers is not always garbage.** It could belong to another database. A note beside the file names one deleted attempt, and the database must confirm it before anything is deleted.
- **An original can be replaced by one that was deleted itself.** Its digest stays, so the 30 days still count from it.
- **FastWARC's `write` returns the uncompressed size.** The length comes from the file.

## Migration

Revision `4c1e7a9d2b60` adds five columns to `crawl_attempt` and two to `crawl_target`. All are nullable, so existing rows stay valid. Its downgrade drops the pointers but leaves the files.

Revision `b7d2c9e41f06` adds an index on `crawl_attempt.warc_file`. Restart running crawlers before the first cleanup, because older ones do not lock their file.
