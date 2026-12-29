# History — Release 0.2.0

December 28, 2026 · Status: tested, not published.

## What it contains

0.2.0 is the version of Drishti that remembers pages: [conditional GET](1.1/etag-and-last-modified.md), [raw pages](1.2/raw-page-storage.md), [replay](1.3/replay-preview.md), [page versions](1.4/page-versions.md), and [diffs and the list of changed pages](1.5/show-page-changes.md).

Phase 1 is not finished. The `change` table (rest of 1.5), adaptive recrawl, config files and plugins are missing, and so is the crawl of 50 sites for 7 days.

## Release test

Windows 11, Python 3.14 and PostgreSQL 18, with a new clone and new databases. CI runs the test suite on Linux with PostgreSQL 17.

| Test | Result |
| --- | --- |
| All tests | 1,588 passed, 2 skipped |
| Fresh install with the steps of the README | Works |
| Upgrade of a 0.1.0 database with 20,000 pages | 5 seconds, every page unchanged, each with a version 1 |
| Crawl of six documentation sites, killed after 45 seconds | 83 pages stored. The next run continued, up to 195 pages |
| Same pages crawled again, 85 seconds | 153 answers `304`, no body downloaded, no new version |
| `replay` of the 196 crawled addresses | The same text for all of them |
| `replay --apply` with a changed parser, killed, then run twice at once | 96 new texts, 99 confirmed, none saved twice. Queue, visits, `last_seen_at` and raw files unchanged |
| Indexer after that | Exactly the 96 new texts indexed again |

## Speed against 0.1.0

`fake_web_load.py --balanced --hosts 400 --pages 40 --latency-ms 300 --seconds 30`, first crawl of every page, the two versions in turns:

| Run | 0.1.0 | 0.2.0 | Difference |
| --- | --- | --- | --- |
| 1 | 78.6 requests per second | 73.2 | -7% |
| 2 | 98.3 requests per second | 92.9 | -6% |

A first crawl is slower, because it also saves the original and the first version. Neither version broke the gap between requests to one host. Two short runs on one computer show the size of the difference, not its exact value.

## Not tested

- A real page that changed between two crawls. No page of the six sites changed within minutes, so the list of changes and its noise filters are tested only with prepared pages.
- A crawl of several days.
