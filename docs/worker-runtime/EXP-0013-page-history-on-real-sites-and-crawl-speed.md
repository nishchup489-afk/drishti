---
id: EXP-0013
title: Page history on real sites, and what it costs in crawl speed
status: done
outcome: adopt
date: '2026-12-28'
area: crawler
feature: worker-runtime
informs: []
---

# EXP-0013: Page history on real sites, and what it costs in crawl speed

## Question

Do conditional GET, saved originals, page versions and replay work together on real sites, also after a crash? And how much slower is a first crawl than in `v0.1.0`, which had none of them?

## Why it matters

Each feature was tested alone, mostly with prepared pages. This checks them together before they are used.

## Setup

- Hardware / OS: Windows 11 computer with 20 logical processors.
- Versions: Python 3.14, PostgreSQL 18 in a throwaway cluster, a new clone and new databases.
- Code: `v0.1.0` at `969f8dd`, and `7385d6f`, which `main` contains.
- Live data: Python, Flask, Click, SQLite, curl and nginx documentation from `config/sources/documentation.json`, with `max_pages` 40, `max_depth` 2 and no sitemaps.
- Old data: 20,000 generated pages in a database at migration `0001`.

## Method

- Live: crawl with `--low-end` and kill it after 45 seconds. Continue for 75 seconds with an indexer beside it. Make all pages due again and crawl for 85 seconds.
- Replay: raise `EXTRACTOR_VERSION` and let the parser add a line to every text with an odd length. Run `replay --apply`, kill it after the first saved pages, then run it twice at the same time.
- Upgrade: `alembic upgrade head` on the old database, with a checksum of all documents before and after.
- Speed: the fake web of the benchmark, first crawl of every page, two runs per version in turns.

## Reproduce

The speed part, once in a checkout of each version. The database must be migrated, disposable, and have `test` in its name.

```powershell
$env:BENCH_DATABASE_URL = "postgresql+asyncpg://postgres@127.0.0.1:5432/drishti_bench_test"
poetry run python tests/benchmarks/fake_web_load.py --balanced --hosts 400 --pages 40 --latency-ms 300 --seconds 30
```

## Results

| Test | Result |
| --- | --- |
| Crawl, killed after 45 seconds | 83 documents. The next run continued without an error, up to 195 documents with one version each |
| Same pages crawled again | 153 visits, all `304`, no body downloaded, no new version |
| `replay` of the 196 crawled addresses | The same text for all of them |
| `replay --apply` with the changed parser | 96 new texts and 99 confirmed ones, none saved twice. Queue, visits, `last_seen_at` and raw files unchanged |
| Indexer after that | Exactly the 96 new texts indexed again |
| Upgrade of 20,000 old pages | 5 seconds. Every document unchanged, each with a version 1 |

| Speed run | `v0.1.0` | With page history | Difference |
| --- | --- | --- | --- |
| 1 | 78.6 requests per second | 73.2 | -7% |
| 2 | 98.3 requests per second | 92.9 | -6% |

No run broke the gap between requests to one host.

## Analysis

The features work together, and a crash loses only the pages in progress. A first crawl is slower, because it also saves the original and the first version. Two short runs on one computer show the size of the difference, not its exact value.

Not covered:

- A real page that changed between two crawls. None did within minutes, so `drishti changes` and its noise filters are tested only with prepared pages.
- A crawl of several days.

## Outcome

Adopt. The noise filters still need a trial on real changes before the `change` table is built.
