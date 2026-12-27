---
id: ADR-0058
title: Store HTTP validators on the crawl target and revalidate only its own URL
status: accepted
date: '2026-12-25'
area: crawler
feature: fetcher
code:
- crawler/fetcher/fetch.py
- crawler/policy_and_politeness/policy_coordinator.py
- crawler/worker/jobs/jobs.py
- crawler/worker/jobs/utility.py:_next_validators
- crawler/scheduler/repository.py:complete_target
- db/models/crawler_frontier.py
supersedes: null
superseded_by: null
related:
- ADR-0011
- ADR-0016
- ADR-0056
- ADR-0059
- EXP-0012
---

# ADR-0058: Store HTTP validators on the crawl target and revalidate only its own URL

## TL;DR

Each crawl target keeps the `ETag` and `Last-Modified` of the last response Drishti parsed. A revisit sends them back, so an unchanged page can answer `304 Not Modified` with no body.

## Context

Before this change every revisit downloaded and parsed the full page, then found through the content fingerprint that nothing had changed. A `304` avoids both, but it also skips parsing. A wrong or outdated validator would therefore hide a real change.

## Decision

`crawl_target` has two nullable columns, `etag` and `last_modified_at`. The worker reads them with the claim and passes them to the coordinator, which sends `If-None-Match` and `If-Modified-Since` on the first hop only. The finalize transaction updates the pair with the target transition:

| Response | Stored validators |
| --- | --- |
| `200`, parsed, no redirect | Replaced by the response's pair. A missing header clears its column. |
| `200`, parsed, after a redirect | Cleared |
| `304`, no redirect | Replaced where the response sends a new value, otherwise kept |
| `404` or `410` | Cleared |
| Anything else | Unchanged |

ETags are stored exactly as received, including quotes and `W/`. An empty or non-ASCII ETag and an unreadable date are treated as missing.

## Options considered

| Option | Pros | Cons | Verdict |
| --- | --- | --- | --- |
| Columns on the crawl target | Available before the request; one pair per fetched URL | Two more columns on a hot table | chosen |
| Columns on the document | Next to the content hash | A sitemap has no document, a feed has many, and the fetcher would need a join | rejected: wrong cardinality |
| Store the final URL with the validators | Redirected pages could also return `304` | Another column, and the redirect can change between visits | rejected: no measured need |

## Why

`If-None-Match` applies to the URL being requested, and the target is the row that represents that URL. Clearing on doubt costs one full download. Keeping a wrong validator can hide a change until the server's validator changes.

## Consequences

- Gained: An unchanged page costs headers only, with no parse, process or document write.
- Accepted limitations / tech debt:
  - A target that redirects downloads the full page on every visit.
  - A parser or processor change does not reach unchanged pages. Clear both columns for the affected targets to force a full fetch.
  - A `304` does not refresh `document.last_seen_at`. `crawl_target.last_fetched_at` records the visit.
  - If a site changes only its `X-Robots-Tag` header and keeps its ETag, a `304` hides that change.
  - A server that wrongly answers `304` hides a change for as long as it keeps doing so. [ADR-0059](ADR-0059-verify-unchanged-answers-with-full-downloads.md) limits this to 15 days.
- What now depends on this decision: the 304 share in the crawler report.

## Invariants

- Stored validators describe the target's own URL and the content Drishti last parsed from it.
- A redirect hop never receives the original URL's validators.
- A target whose documents were marked unavailable has no validators.

## Failure modes

- A server that ignores the headers answers `200`. The content fingerprint labels the page unchanged and no document is stored.
- Without the `404` rule, a page that returned with its old ETag would answer `304`, skip parsing and stay unavailable (see [ADR-0011](../document-writer/ADR-0011-soft-availability-for-removed-pages.md)).
- HTTPX encodes header text as ASCII. Storing a non-ASCII ETag would make every later request for that URL fail.

## Evidence

- Measured: a synthetic recrawl of 400 unchanged pages returned 400 `304` responses and 0 body bytes. The Phase 0 code downloaded 1,124,680 bytes for the same recrawl. See the [project log](../../0-project-log/M1/1.1/etag-and-last-modified.md).
- Measured: 56 of 96 pages on 10 real documentation sites answered `304`, and none of those answers was wrong. See [EXP-0012](EXP-0012-trust-in-304-answers.md) for its limits.
- Tests: `tests/crawler/worker/test_postgres_pipeline.py`, `tests/crawler/fetcher/test_fetcher.py`, `tests/crawler/policy_and_politeness/test_policy_coordinator.py`

## Revisit when

- Redirected targets make up a large part of the revisit bytes.
- A parser change must reach every stored page.
- Version history (checklist 1.4) needs a record of each unchanged visit.

## Rules for future changes

- Do not store validators from a response that was not parsed or that came from a redirect.
- Clear the validators whenever stored documents are marked unavailable or must be parsed again.
- Send validators on the first hop only.
