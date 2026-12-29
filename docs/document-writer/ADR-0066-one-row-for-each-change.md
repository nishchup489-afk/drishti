---
id: ADR-0066
title: Keep one row for each change of a page, written by the indexer
status: accepted
date: '2026-12-29'
area: crawler
feature: document-writer
code:
- db/models/version_change.py
- crawler/change_recorder.py
- crawler/page_changes.py
- crawler/page_noise.py:NOISE_RULES_VERSION
- indexer/worker/runner.py:record_forever
supersedes: null
superseded_by: null
related:
- ADR-0061
- ADR-0062
- ADR-0064
- EXP-0014
---

# ADR-0066: Keep one row for each change of a page, written by the indexer

## TL;DR

The table `change` has one row for each pair of neighbouring versions. It says whether the page really changed. The indexer writes the rows, because it already runs next to every crawl and a comparison there cannot delay a download.

## Context

`document_version` says that a text differs, but not if it matters: a new "last updated" date is also a new version. `drishti changes` compared all pairs again on each call. Adaptive recrawl (1.6) needs to know how often a page really changes, for many pages and without a person who runs a command.

## Decision

### The row

| Column | Meaning |
| --- | --- |
| `document_id`, `to_version` | The page and the newer version. Together the primary key |
| `from_version` | The version before. Always one less |
| `detected_at` | When the newer text was downloaded |
| `crawl_target_id` | The address whose visit brought the newer text. Null if unknown |
| `kind` | See below |
| `lines_added`, `lines_removed` | Size as in `drishti diff`, without noise |
| `noise` | Names of the noise rules that hide a part of the change |
| `rules_version` | `NOISE_RULES_VERSION` that decided the kind |

The changed lines are not stored. Both texts are kept forever, so `drishti diff` can compute them.

### The kinds

The first one that fits is taken.

| Kind | When |
| --- | --- |
| `parser` | `drishti replay --apply` made the newer text from the same original (ADR-0064) |
| `small` | Every changed line is noise, or no line changed |
| `unsure` | Another or an unknown parser made one of the texts, so the page may not have changed |
| `real` | Everything else |

A small change gets a row too. Without one, the same pair would be compared again in each round.

### Who writes it

`indexer.worker.runner --forever` starts a task next to the indexing. At each round, and then every `--poll-seconds`, it does this:

1. Find pairs without a row of the current rules, with one query. There is no bookmark.
2. Read 10 pairs with their texts and compare them, without an open transaction.
3. Save the 10 rows in one transaction.

With `--once`, the indexer records everything that is missing and ends. With several indexers and shards, each one takes the documents of its shard.

### Together with other programs

- **Two recorders:** both may compare the same pair. The primary key keeps one row.
- **A crawler or indexer that holds the page or target:** the recorder skips the pair and takes it in the next round. A crawler locks its target first and then the page. A recorder that holds one and waits for the other could deadlock with it.
- **A page that is deleted meanwhile:** its rows are not saved. Existing rows go with the versions. Drishti has no command that merges two documents.

### New rules

When the noise rules or the comparison change, `NOISE_RULES_VERSION` goes up by hand. Rows of older rules are then found by the same query and computed again. `detected_at` and the key stay, so an old change does not look new. A program that still runs the old rules never replaces a newer row.

No row becomes wrong in another way. Once a version has a newer one, nothing writes to it any more.

### `drishti changes`

It still goes through the versions, newest first, and reads the row of each pair. It compares only the pairs that it lists, to show their headings, and the pairs without a current row. So it misses nothing, also if no indexer runs. It stays read-only.

## Options considered

| Option | Pros | Cons | Verdict |
| --- | --- | --- | --- |
| The indexer writes the rows | No new service, not in a crawler | No rows while no indexer runs | chosen |
| The crawler, when it saves a page | The row is there at once | Makes the transaction longer that holds the lease | rejected |
| The crawler, in the background | Runs in every crawl | A comparison takes the processor from the downloads in the same process | rejected |
| `drishti changes` writes them | Nothing runs in the background | 1.6 would see old rows unless a person runs it | rejected |
| A new service | Independent | One more program to start and watch | rejected |
| No row for a small change | Fewer rows | The same pair is compared again and again | rejected |
| Store the changed lines | Fast to show | Stores text a third time, and new rules make it wrong | rejected |
| Remember the last version that was recorded | A cheaper search | Versions become visible in another order than their numbers, so some would be missed | rejected |

## Why

The schedule must not learn from noise, and a wrong row must be repairable. A row that can be computed again from the versions at any time is safe to lose, to repeat and to replace.

## Consequences

- Gained: a cheap answer to "did this page really change, and when".
- Accepted limitations / tech debt:
  - Without a running indexer there are no new rows. `drishti changes` still works, but 1.6 must not take a missing row as "no change".
  - A new page that is just being indexed gets its row one round later, about 10 seconds.
  - The search reads the index entry of every version in each round. See "Revisit when".
  - The first start after the upgrade compares all existing pairs, which takes the time below. Indexing goes on, but slower.
  - A changed text from a feed has the feed as its target.
  - There is no index on `crawl_target_id` or `detected_at`, because no query needs one yet.
- What now depends on this decision: adaptive recrawl (1.6).

## Invariants

- At most one row for each document and newer version.
- Only `replayed` versions have the kind `parser`.
- No transaction is open during a comparison.
- A second run without a new version or new rules writes nothing.

## Failure modes

- The indexer is killed: up to 10 compared pairs are not saved. The next round finds them.
- The database is not reachable: the error is logged, and the next round tries again. Indexing is not affected.
- One pair cannot be compared: it is logged and tried again in each round. The others are recorded.

## Evidence

Measured with 250,000 generated versions of about 5 KB. 50,000 pages have 3 versions, which makes 100,000 pairs, and 100,000 pages have one.

| What | Time |
| --- | --- |
| Search for missing rows, nothing new | 26 ms |
| Record all 100,000 pairs, reading and saving included | 295 s, 3 ms for each pair |
| Compare two texts of 4 KB / 71 KB / 728 KB / 7.4 MB | 1 / 21 / 488 / 3,076 ms |

| `drishti changes`, without the start of the program | Before | After |
| --- | --- | --- |
| The newest 1,000 pairs are all small | 1.96 s | 0.02 s |
| `--limit 100`, 3,200 pairs, 100 of them real | 7.2 s | 1.0 s |
| `--limit 100`, 200 pairs, 100 of them real | 1.0 s | 0.9 s |
| `--limit 20`, 100,000 first versions and no pair | 0.50 s | 0.73 s |

`EXPLAIN` shows that both queries use only indexes that are there anyway. The search joins the unique index of `document_version` with the primary key of `change`. The list reads `document_version` by time and looks up each row by its primary key. So there is no other index on `change`. 100,000 rows take 16 MB with their index.


- `tests/crawler/worker/test_change_recorder.py`: each kind, a first version, a page that goes back, a replay between two crawls, two recorders at once, a killed indexer, new rules, deleted and locked pages, and very large pages.
- `tests/crawler/worker/test_page_changes.py`: every test runs with and without recorded rows, and the output is the same.
- `tests/crawler/worker/test_version_migration.py`: up, down and up again with existing versions.
- Not tested: a long crawl of real sites.

## Revisit when

- The search for missing rows takes over a second. It grows with the number of versions.
- Something needs the changed part of the page.

## Rules for future changes

- Raise `NOISE_RULES_VERSION` when the same two texts would get another kind or size.
- Only a change of the kind `real` may affect when a page is crawled again.
- Record changes in the indexer, and never in a crawler.
- Do not wait for a locked page or crawl target while recording. Skip it.
- Do not save a bookmark for the recorder. Missing rows are found with a query.
- Do not change `detected_at` when a row is computed again.
- `drishti changes` must compare a pair that has no current row itself.
