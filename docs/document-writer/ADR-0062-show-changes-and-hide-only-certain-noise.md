---
id: ADR-0062
title: Show changes between versions line by line and hide only what is certainly noise
status: accepted
date: '2026-12-28'
area: crawler
feature: document-writer
code:
- crawler/page_diff.py
- crawler/page_noise.py
- crawler/page_versions.py:find_pair
- crawler/monitor.py:diff
supersedes: null
superseded_by: null
related:
- ADR-0021
- ADR-0061
---

# ADR-0062: Show changes between versions line by line and hide only what is certainly noise

## TL;DR

`drishti diff <url>` compares two saved versions of a page line by line. It hides a changed line only if a named rule explains the whole difference, and it always says how many changes it hid and why. A hidden real change is the worst mistake, so a rule that is not sure shows the line.

## Context

Drishti keeps every text of a page (ADR-0061). A page that shows a new date or counter on every visit gets a new version each time, and the real changes are hard to find among them. The next step, a `change` table, will record only what counts as a change. The rules must be right before that.

## Decision

The command only reads. Nothing is stored, and the crawler does not use these rules yet.

### Which versions

| Options | Compared |
| --- | --- |
| none | the newest version with the one before it |
| `--from N` | N with the newest |
| `--to M` | the version before M with M |
| `--from N --to M` | N with M, also if others are between them |

The older version always comes first, even if `--from` is higher than `--to`. So `-` always means "was removed" and `+` always means "was added".

### What is compared

Title, description and body, with `difflib` from Python's standard library. The parser writes one line per paragraph, heading, list item and table row, so a line is a useful unit.

For each change the command shows the kind of the lines and the nearest heading above them:

| Kind | When |
| --- | --- |
| Heading, Code | The line is in the version's saved list of headings or code blocks, and only one place in the body fits |
| Table | The line has cells joined with ` \| `, and so does a line next to it, or a cell begins or ends at the line break |
| Text | Everything else, and every line whose kind is not certain |

A line that keeps its text but becomes or stops being a heading or code is shown too. If the saved lists of headings or code differ but no changed line explains it, the output says so.

### What is hidden

| Name in the output | What may differ |
| --- | --- |
| last updated date | The date or time after "updated", "last update", "modified" or "edited", also "3 days ago" |
| publication date | The same after "published" or "posted", but not a year alone |
| copyright year | The year or years after "©" or "Copyright", or at the end of a line that begins with "©" |
| view or comment count | The number of views, visits, likes, comments, replies, reactions or claps, if it did not go down and is not round in both versions |
| spacing | Spaces, line breaks and empty lines outside code |

These rules apply only if the phrase is the whole line, or a whole part between dots as in `By Ana · Updated 3 May 2026 · 120 views`. After a date, "by" and a name, or a new sentence, may follow, and they must be the same in both versions.

A number is round if it ends in two or more zeros or uses "k" or "m". A page counter only grows and is hardly ever round twice, but a plan limit is. So `1,210 views` becoming `1,255 views` is hidden, and `10,000 views` becoming `25,000 views` or `5,000 views` is shown.

A rule cuts its part out of both lines. If the rest is equal, the change is hidden. If not, both lines are shown in full.

These are always shown:

- Any difference in a line that is, or may be, code.
- A date or a count in the title, in a heading, or in a line that may be a heading. A changelog names its entries like that. The title is included because a page without one gets its first heading as title.
- A date or a count in a table. There it can be the content, such as a limit of 1,000 views.
- A line that was only added or only removed, unless it is empty.
- A year first and then dots, as in `2026.05.03`, because some programs number their versions like that.

### A changed crawler

If the two versions have different extractor versions, or one is unknown, the output says that the difference may come from Drishti and not from the page.

### Pages with many equal lines

`difflib` tries every pair of equal lines again after each match. With 3,000 equal lines that took three minutes. So at most 100,000 pairs are allowed. Above that, the most frequent lines cannot start a match, but they still match next to one. If they find none, they are shown as removed and added. That can show too much and never too little.

## Options considered

| Option | Pros | Cons | Verdict |
| --- | --- | --- | --- |
| Compare lines, with the noise cut out first | Simple; noise and real changes next to each other are told apart | A long paragraph is shown in full for one changed word | chosen |
| Compare first and check the changed lines after | Rules see only changed lines | In a block of several changed lines it is not clear which old line belongs to which new one | rejected |
| Match dates and numbers anywhere in a line | Hides more noise | Hides "Support ends in 2026" becoming 2027 | rejected |
| Another diff library | May be faster | A new dependency; `difflib` is fast enough with the limit | rejected |
| `difflib`'s own `autojunk` | Built in | Works only from 200 lines, and ignores frequent lines in every long page, also when there is time | rejected |
| Hide every changed count | Hides more noise | Hides a plan limit that changes | rejected |
| Settings for the rules | Each user can choose | Nobody needs them yet, and results would differ between computers | rejected |

## Why

Shown noise costs a moment of reading. A hidden change is never found. Whole-line rules are easy to explain, and each hidden change names its rule, so a wrong rule is noticed.

## Consequences

- Gained: a readable list of what changed, also between versions far apart.
- Accepted limitations / tech debt:
  - The rules know only English words. `Zuletzt aktualisiert am 3. Mai` is shown.
  - Noise is shown if the date is on a line of its own, in a heading, in a table, or after another separator, as in `By Ana | Updated 3 May 2026`.
  - If a line has noise and a real change, both lines are shown in full.
  - **A real change could be hidden** if a line consists only of a phrase from the table above and still matters. Examples: a limit that goes up and is not round in both versions, such as `50 comments` becoming `100 comments`; a full date that matters, such as `Published 3 May 2019` corrected to 4 May; or `Updated 2025` becoming `Updated 2026` in a list of products.
  - A real counter is shown if it goes down, for example after spam was deleted, or if it is written like `1.2k views` both times.
  - A moved paragraph is shown as removed at one place and added at another.
  - The heading above a change can be wrong if the same words appear again later as a normal line. The change itself is shown correctly.
- What now depends on this decision: the `change` table (rest of 1.5) and adaptive recrawl (1.6).

## Invariants

- Every changed line is shown, or counted with the name of a rule.
- The command writes nothing.
- No difference inside code is hidden.

## Failure modes

- The parser changes and the saved headings no longer fit the body: lines are called text, and nothing is hidden because of it.
- The page contains control characters: they are printed as visible codes, as in the other commands.

## Evidence

Measured on Windows 11 and Python 3.14, median of 7 runs, comparison only:

| Page | Lines | Size | Time |
| --- | --- | --- | --- |
| Typical | 150 | 13 KB | 4 ms |
| Large | 2,500 | 216 KB | 86 ms |
| Very large | 20,000 | 1.7 MB | 1.3 s |
| Every second line equal, 10% changed | 6,000 | 41 KB | 1.5 s |
| All lines equal, half changed | 3,000 | 15 KB | 0.02 s, and 184 s without the limit |

Other programs were using the computer. Another run was up to twice as fast.

- Not tested: pages from real sites. The owner tries the command on those before the `change` table is built.
- Tests: `tests/crawler/page_diff/`, `tests/crawler/worker/test_page_diff_command.py`. Each rule and each protection was broken once to see a test fail. Code has two protections. Breaking the first one alone changes nothing visible, because the second one still shows the line; breaking both fails ten tests.

## Revisit when

- A real page shows a hidden change that matters. Add it as an example first.
- More than a tenth of the shown changes on real pages are noise.
- A comparison takes more than five seconds.

## Rules for future changes

- Hide a change only if a named rule explains the whole difference. If a rule is not sure, show the line.
- Always print how many changes were hidden and why.
- Keep all noise rules in `crawler/page_noise.py`. Do not add settings for them.
- Add an example folder for each new rule, and one for a lookalike that must be shown.
- Do not apply noise rules to code, tables, titles, headings, or a line that may be one of them.
- Hide a count only if it did not go down and is not round in both versions.
- Keep the limit on pairs of equal lines, or measure a page with thousands of equal lines.
- Regression tests that must keep passing: `tests/crawler/page_diff/`, `test_page_diff_command.py`.
