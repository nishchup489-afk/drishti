---
id: EXP-0012
title: How far a 304 answer can be trusted
status: done
outcome: adopt
date: '2026-12-26'
area: crawler
feature: fetcher
informs:
- ADR-0059
---

# EXP-0012: How far a 304 answer can be trusted

## Question

When a site answers `304 Not Modified`, does the copy Drishti stored still match the site? If it does not, how long does Drishti keep the outdated copy, and how much does a periodic full download help?

## Why it matters

A `304` skips the download and the parse ([ADR-0058](ADR-0058-conditional-get-validators-on-the-target.md)). Drishti cannot tell a wrong `304` from a correct one. This informs [ADR-0059](ADR-0059-verify-unchanged-answers-with-full-downloads.md).

## Setup

- Hardware / OS: Windows 11 laptop.
- Versions: Python 3.14, PostgreSQL 18 in a throwaway cluster. Only the synthetic part uses the database.
- Code: branch `claude/exp-304-freshness-10b940` at `4f8b28f`. The live first pass ran an earlier, uncommitted version of the script.
- Synthetic data: 5 pages per server behaviour and refresh period. Four change on average every 4, 10, 20 and 40 days, and one never changes.
- Live data: 96 pages on 10 documentation hosts from `config/sources/documentation.json`, at most 10 per host.

## Method

- Baseline: the crawler as it is, which sends validators whenever it has them.
- Variable changed: a full download forced every 7, 15 or 30 days. The benchmark simulates this by clearing the stored validators. The crawler does not do it.
- Synthetic: the real worker job visits fake servers once a day for 60 simulated days. The fake server's true content is known, so every `304` is scored.
- Live: a first full pass, then a conditional pass 28 minutes later. Every `304` was followed by a full download and compared by raw bytes, extracted text and `X-Robots-Tag`.
- Runs per variant: the synthetic part ran twice with identical output. The live conditional pass ran once.

## Reproduce

The database must be migrated, disposable, and have `test` in its name.

```powershell
$env:BENCH_DATABASE_URL = "postgresql+asyncpg://postgres@127.0.0.1:55433/drishti_bench_test"
python tests/benchmarks/bench_freshness.py synthetic
python tests/benchmarks/bench_freshness.py live first
python tests/benchmarks/bench_freshness.py live again   # at least 15 minutes later; repeatable
```

## Results

### Real sites

| Measure | Pages |
| --- | --- |
| Revisited | 96 |
| Sent a validator | 66 |
| Answered `304` | 56 |
| `304` checked with a full download | 56 |
| `304` that was wrong (bytes, text or robots header) | 0 |
| Answered `200` | 40 |
| `200` whose content had changed | 0 |

The conditional pass downloaded 2,110,319 body bytes. The same pages took 10,984,684 bytes in full, so revalidation saved 81%. The full downloads made to check each `304` are not counted.

| Hosts | Validator offered | Result |
| --- | --- | --- |
| docs.python.org, developer.mozilla.org, doc.rust-lang.org, react.dev, www.sqlite.org, learn.microsoft.com | Strong ETag | 56 of 56 pages answered `304` |
| www.php.net | `Last-Modified` only | 0 of 10. The date moved forward although the page had not changed. |
| www.postgresql.org, docs.djangoproject.com | None | 20 full downloads |
| go.dev | None on 8 pages, redirect on 2 | 10 full downloads |

### Fake servers

Each row covers 300 visits. "Wrong" counts `304` answers that left an outdated copy. "Days outdated" is the longest time since the missed change.

| Server behaviour | Full download | Wrong `304` | Changes missed | Days outdated | KB |
| --- | --- | --- | --- | --- | --- |
| Honest | never forced | 0 | 0 of 21 | 0 | 59 |
| Honest | every 7 days | 0 | 0 of 21 | 0 | 143 |
| Honest | every 15 days | 0 | 0 of 21 | 0 | 93 |
| Honest | every 30 days | 0 | 0 of 21 | 0 | 73 |
| Always answers `304` | never forced | 162 | 21 of 21 | 58.5 | 0 |
| Always answers `304` | every 7 days | 56 | 8 of 21 | 5.5 | 113 |
| Always answers `304` | every 15 days | 93 | 11 of 21 | 13.5 | 57 |
| Always answers `304` | every 30 days | 138 | 15 of 21 | 27.5 | 28 |
| ETag never changes | never forced | 162 | 21 of 21 | 58.5 | 0 |
| ETag never changes | every 15 days | 93 | 11 of 21 | 13.5 | 56 |
| Edited twice in one second, date only | never forced | 141 | 21 of 42 | 31.0 | 60 |
| Edited twice in one second, date only | every 15 days | 117 | 18 of 42 | 14.0 | 93 |
| Older file put back, date only | never forced | 85 | 11 of 21 | 31.5 | 28 |
| Older file put back, date only | every 15 days | 48 | 8 of 21 | 12.5 | 65 |
| Only the `noindex` header changes | never forced | 85 | 11 of 21 | 31.5 | 0 |
| Only the `noindex` header changes | every 15 days | 61 | 8 of 21 | 12.5 | 56 |

Servers that ignore validators, issue a new ETag on every visit, or redirect never answered `304`. They missed nothing and downloaded about 850 KB each.

## Analysis

- Real sites gave no wrong `304`. This is weak evidence. No sampled page changed in the 28 minutes between passes, so no server had the chance to hide a change. The test rules out servers that answer `304` to content they no longer serve at that moment. It says nothing about how a server behaves after an edit.
- The 56 answers come from 6 hosts, so they are not 56 independent observations.
- When a server is wrong, the crawler never recovers unaided. The outdated period grew to almost the whole simulation.
- A forced download limits the outdated period to the refresh interval. It does not prevent the error or recover versions that came and went between downloads.
- On an honest server, forcing one every 15 days cost 93 KB instead of 59 KB, against about 850 KB for downloading every visit.
- 30 of 96 real pages had no usable validator and 10 more had a date that never matched. Forced downloads add nothing for these pages, because every visit is already a full download.
- The fake servers show what can go wrong, not how often it does.

## Outcome

Adopt a periodic full download, starting at 15 days (ADR-0059). Its benefit is measured on fake servers. Its need on real sites is not shown yet. Repeat `live again` after days or weeks, when some pages have changed, and add the result here.
