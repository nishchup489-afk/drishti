---
id: EXP-0014
title: Whether the noise rules hide only noise on real pages
status: done
outcome: adopt
date: '2026-12-29'
area: crawler
feature: document-writer
informs:
- ADR-0062
---

# EXP-0014: Whether the noise rules hide only noise on real pages

## Question

On real edits, does `drishti diff` hide only changes without meaning? Which noise does it still show?

## Why it matters

The `change` table (1.5) will not record a page whose changes are all noise. A real change that is hidden there would be lost. The rules in [ADR-0062](ADR-0062-show-changes-and-hide-only-certain-noise.md) had only been tried on pages written for the tests.

## Setup

- Windows 11, Python 3.14. No database.
- Older copies of public pages from the Wayback Machine, as original bytes without its toolbar.
- 43 pages on about 40 sites: documentation, changelogs, release pages, prices, blogs, news, forums, repositories, package pages and an encyclopedia.
- For most pages, three copies, which make two pairs. The copies of a pair are 4 to 178 days apart, mostly about 5 or 75.

## Method

- Each copy went through the real parser and processor, and each pair through `compare_versions`.
- Baseline: the rules at `78c7767`. Variable changed: the rules on this branch. The pages are the same.
- Every hidden change was read with the lines around it, before and after the change of the rules.
- The shown changes are too many to read all. The search for noise looked at lines that differ only in numbers, dates or ages, and at lines with words such as "updated", "ago" or "comments". The first changes of 28 pages were read too.
- The download made 183 requests, one at a time, with a pause of 5 and later 10 seconds and an honest user agent.

## Reproduce

The copies stay outside of the repository, because they are other people's pages. To repeat it with other pages:

1. Ask `https://web.archive.org/cdx/search/cdx` for the times at which a page was saved.
2. Download two copies from `https://web.archive.org/web/<time>id_/<url>`, slowly.
3. Save them as `before.html` and `after.html` in a new folder in `tests/crawler/page_diff/examples/`, and do not commit it.
4. Run `poetry run pytest tests/crawler/page_diff/test_examples.py -q`. It prints what Drishti shows.

## Results

| | Before | After |
| --- | --- | --- |
| Pairs compared | 86 | 86 |
| Pairs with a change | 64 | 64 |
| Hidden changes | 9 | 27 |
| Hidden although the rule was not sure | 8 | 0 |
| Pairs in which everything is hidden | 0 | 2 |
| Shown changes | 3,310 | 3,413 |

### What was hidden wrongly

All 8 cases were on one page, a list of articles. The articles had been replaced by others, and the counter of an old article was compared with the counter of a new one: `8 reactions` became `11 reactions`. The new articles themselves were shown, so no news was lost. But the output said that a counter had changed, and that was not true.

### What was added

A relative time, such as `10 days ago`, was shown on five sites. In 2 pairs it was the only change. It is now hidden if it grew by the time between the two visits.

### Noise that is still shown

170 of the 3,413 shown changes differ only in numbers, dates or ages. About 127 of them are noise:

| Noise | Changes | Sites | Why there is no rule |
| --- | --- | --- | --- |
| Votes and reputation in a forum | 45 | 1 | Bare numbers |
| Number of likes or comments without a word | 36 | 2 | Bare numbers. A bare number can be a price or a limit |
| Numbers of footnotes | 17 | 1 | One site |
| Stars, forks, commits and reactions of a repository | 15 | 1 | One site |
| Relative times in a list | 4 | 1 | The titles are no headings, and other lines between them changed |
| Comments inside a longer line | 5 | 1 | One site |
| Other counters, and a date between pictures | 5 | 4 | A different form on each site |

The kinds were sorted by hand. Noise next to a real change in the same block is not counted.

## Analysis

- The rules were too sure in lists. A page with one counter was no problem.
- More than three quarters of the shown changes come from 18 pairs with over 50 changes each, mostly lists of news and articles. There, nearly everything is new.
- The number of shown changes grew because equal lines such as `2 days ago` now divide a replaced list into more pieces. No line is missing or new.
- Limits: 22 of the 27 hidden changes are on one page. No copy had a hidden publication date, copyright year or change of spacing, so those rules were not tested on real pages. One person's reading decided what is noise. All pages are in English.

## Outcome

Adopt. The rules in ADR-0062 changed in two ways:

1. A line that occurs more than once is hidden only if it certainly belongs to the same place.
2. Relative times are hidden if they fit the time between the visits.

The pairs in `tests/crawler/page_diff/examples/` cover both, with invented text.
