---
id: ADR-0059
title: Verify unchanged answers with a full download at least every 15 days
status: accepted
date: '2026-12-26'
area: crawler
feature: fetcher
code:
- crawler/worker/jobs/jobs.py
- crawler/worker/jobs/utility.py:_next_validators
- db/models/crawler_frontier.py
supersedes: null
superseded_by: null
related:
- ADR-0021
- ADR-0058
- ADR-0060
- EXP-0012
---

# ADR-0059: Verify unchanged answers with a full download at least every 15 days

## TL;DR

A page's `304` answers are trusted for at most 15 days after its last full download. Then Drishti leaves the validators out once and downloads the page. A wrong `304` looks the same as a correct one, so a full download is the only way to find out.

Implemented on 2026-12-27 with raw storage ([ADR-0060](../document-writer/ADR-0060-raw-responses-in-warc-files.md)).

## Context

[ADR-0058](ADR-0058-conditional-get-validators-on-the-target.md) lets an unchanged page answer `304` without a body. The answer depends on the server being right. In [EXP-0012](EXP-0012-trust-in-304-answers.md) a server that wrongly answered `304` kept Drishti's copy outdated for 58.5 of 60 simulated days, and nothing would have ended it.

ADR-0060 stores raw responses. A page crawled before that has validators but no stored original, and would not get one while it keeps answering `304`.

## Decision

On each visit the worker sends the stored validators only if both are true:

1. The target's last full download was less than 15 days ago.
2. A raw copy of the page is stored, and the worker has just read and checked all of it (ADR-0060).

Otherwise it sends none, and the server returns the full page. The parsed `200` then replaces the validators under the ADR-0058 rules and restarts the 15 days, even if the bytes are the same. A `304` does not restart them. If the raw copy cannot be read when a `304` arrives, the period ends at once and the next visit downloads the page.

The 15 days are one constant for every site. Checklist 1.6 may shorten the period per site from measured changes.

The period does not depend on raw retention, because retention never deletes a page's newest raw copy. ADR-0060 owns that rule.

## Options considered

| Option | Pros | Cons | Verdict |
| --- | --- | --- | --- |
| Full download at least every 15 days | Limits how long a wrong `304` can hide a change | One extra download per page and period | chosen |
| Always send validators | Least bandwidth | A wrong `304` is never found | rejected: no limit on staleness |
| Never send validators | Always verified | About 9 times the bytes of the chosen option on an honest fake server | rejected: gives up the 1.1 saving |
| A different period per site type | Fits news and manuals better | Needs labels or change history that does not exist yet | deferred to checklist 1.6 |

## Why

Fresh data matters more to this project than a small bandwidth saving. On an honest fake server the 15-day period cost 93 KB instead of 59 KB over 60 days, and downloading every visit cost about 850 KB. Against a server that always answers `304`, it cut the longest outdated period from 58.5 to 13.5 days.

## Consequences

- Gained: a limit on how long a wrong `304` can hide a change, and a raw original for pages crawled before ADR-0060.
- Accepted limitations / tech debt:
  - A change can still stay hidden until the next full download.
  - A page visited less often than every 15 days is downloaded in full on every visit.
  - After ADR-0060 is deployed, every page with validators is downloaded in full once.
- What now depends on this decision: `crawl_target.raw_attempt_id` and `crawl_target.last_full_fetch_at`.

## Invariants

- A target whose last full download is 15 days old or older sends no validators.
- A target without a readable raw copy sends no validators.
- A `304` never counts as a full download.

## Failure modes

- The full download fails. The target keeps its old time, so the next visit asks for the full page again.
- A server alternates between old and new copies. A full download can return the old one, and this rule does not detect that.

## Evidence

- Measured: EXP-0012. The benefit and cost are from fake servers.
- Measured: 0 of 56 real `304` answers were wrong, but no sampled page changed during the 28 minutes of the test.
- Assumed: some real servers give wrong `304` answers after an edit. No case has been observed.
- Tests: `tests/crawler/worker/test_raw_storage.py`.

## Revisit when

- A repeated live pass covers pages that changed. If their `304` answers are all correct, try a longer period. If any is wrong, shorten it for that site.
- Forced downloads make up more than 10% of the bytes of a real crawl.
- Checklist 1.6 can estimate how often each page changes.

## Rules for future changes

- Do not count a `304` as a full download.
- Do not send validators for a page that has no stored raw copy.
- Do not raise the 15-day limit without a live measurement that includes changed pages.
