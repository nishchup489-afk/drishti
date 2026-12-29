---
id: ADR-0063
title: Preview what today's parser would change by reading saved originals again
status: accepted
date: '2026-12-28'
area: crawler
feature: document-writer
code:
- crawler/replay.py
- crawler/monitor.py:replay
- crawler/page_diff.py:compare_versions
supersedes: null
superseded_by: null
related:
- ADR-0021
- ADR-0052
- ADR-0060
- ADR-0061
- ADR-0062
---

# ADR-0063: Preview what today's parser would change by reading saved originals again

## TL;DR

`drishti replay` reads the newest saved original of each page again with today's parser and shows what would change. It downloads nothing and saves nothing. The preview comes first, because a wrong replay that saves its result would damage every page at once.

## Context

Drishti keeps the original answer of every parsed page (ADR-0060). When the parser improves, those pages should benefit without being downloaded again. The parser version has been 1 since originals are kept, so today a replay should find no difference. Any difference means that the replay is wrong or that the parser changed without a new version number.

## Decision

`drishti replay <url>` shows the difference for one page. `drishti replay` reads every page and prints a summary. Saving the result with `--apply` is **planned**, and so is an `extractor_version` column on `document`.

### What is read

- Only web pages. Feeds, sitemaps and API answers are skipped and counted, and so are pages whose saved text came from one of them.
- Only the newest original of each address.
- The headers and the final URL come from the newest visit with status 200 that brought this body. A server can send the same body with a new `X-Robots-Tag` or charset, and the crawler parsed it again then. A 304 was never parsed.

The original goes through the same functions as a downloaded page: `parse_resource`, then `process`.

### What is compared

`content_hash`, which also decides if the writer adds a version. It covers title, description, body, headings and code blocks. The author, dates, tags and other metadata are not part of it, so a change there is not reported.

The original did not change, so every difference is shown. The noise rules of ADR-0062 are not used.

| Case | Result |
| --- | --- |
| Same hash | same text |
| Other hash | would change |
| The page would get a canonical URL that has no text yet | would change, with the new URL |
| No text is saved, text now | would change |
| The crawl found no text in the newest original, but an older text is saved | compared with the older text; if they differ, would change, with a note that the saved text is from an earlier original |
| No text then, none now | counted as "no text to save", not as "same" |
| Another address wrote the saved text, and it differs | not compared |

`tests/crawler/worker/test_replay_and_writer.py` gives today's text to the real writer for many page histories. The writer must add a version exactly when the preview says "would change". The exceptions are texts from another address, a feed or an API. There the writer could replace the text, but the preview leaves it alone.

### Pages that cannot be replayed

Each reason has its own count: no original because the page was crawled before Drishti kept them, original deleted or missing, original damaged, rejected by today's parser, and an address that brings another page now. An error in one page becomes a result and does not stop the others.

### Database

Every read uses a `READ ONLY` transaction, so PostgreSQL itself refuses a write. Pages are read in batches of 50. No transaction is open while pages are parsed. Afterwards the pages are looked up again, and one that was crawled or moved in the meantime is replayed again.

## Options considered

| Option | Pros | Cons | Verdict |
| --- | --- | --- | --- |
| Preview first, save later | A mistake in the replay harms nothing | Two steps to build | chosen |
| Save changed text at once | One step | A mistake changes every page | rejected |
| Read whole WARC files (`--from-warc <file>`) | Needs no database | Reads replaced originals too, and does not know which text belongs to a record | rejected |
| Choose a parser (`--parser html-v2`) | Two parsers can be compared | There is only one parser | rejected |
| Take the headers from the stored original | Simpler | Misses a newer `noindex` or charset, and reports changes that are none | rejected |
| Hide noise as `drishti diff` does | Shorter output | Hides a change of the parser | rejected |
| Several processes | Faster | About 50 pages per second is enough for now | rejected |

## Why

The preview is only useful if zero means zero. So it uses the crawler's own functions, the writer's own comparison, and a count for everything it could not compare.

## Consequences

- Gained: a parser change can be checked on all saved pages before it goes live.
- Accepted limitations / tech debt:
  - A change of only the author, a date or tags is not reported.
  - A page crawled before originals were kept needs one new crawl.
  - A page with two addresses is read twice, once for each.
  - If two addresses share a page, only the one that wrote the saved text is compared.
- What now depends on this decision: `--apply` (rest of 1.3).

## Invariants

- The command makes no network request and writes nothing to the database or to the raw files.
- Every address with an original is in exactly one count, or in two if it brought another page before.
- A page that was not compared is never counted as "same".

## Failure modes

- A page is crawled during the replay: it is read again.
- `drishti raw clean` moves an original during the replay: the page is read again from the new place.
- The page text contains control characters: they are printed as visible codes.

## Evidence

- Measured: 400 generated pages of 48 KB on average took 7.6 seconds in each of three runs, about 53 pages per second. Windows 11, Python 3.14, one process.
- Tests: `tests/crawler/worker/test_replay.py`. The pages in it are crawled by the real job, and replaying them gives no difference. The test for "nothing is written" compares every row of every table and every byte of the raw files.
- Not tested: pages from real sites. The owner runs the preview on those.

## Revisit when

- A preview with an unchanged parser version reports a difference.
- A preview of all pages takes more than an hour.
- There is a second parser.

## Rules for future changes

- Do not download anything during a replay.
- Send a replayed page through `parse_resource` and `process`, like a downloaded one. Do not copy their logic.
- Decide "would change" with `content_hash`, like the writer. Do not use the noise rules there.
- Add a history to `test_replay_and_writer.py` for each new case in the comparison.
- Count every page that was not compared, with its reason.
- Do not hold a transaction open while parsing.
- Take the headers from the newest 200 visit with this body, not from the visit that stored it.
- Regression tests that must keep passing: `tests/crawler/worker/test_replay.py`.
