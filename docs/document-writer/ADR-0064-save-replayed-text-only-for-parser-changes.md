---
id: ADR-0064
title: Save the result of a replay only if a newer parser is the only reason for it
status: accepted
date: '2026-12-28'
area: crawler
feature: document-writer
code:
- crawler/replay.py
- crawler/monitor.py:replay
- crawler/writer/documents.py:save_replayed
- crawler/writer/documents.py:confirm_versions
- crawler/writer/documents.py:lock_documents
- crawler/page_diff.py:compare_versions
- crawler/page_changes.py
supersedes: null
superseded_by: null
related:
- ADR-0052
- ADR-0056
- ADR-0061
- ADR-0062
- ADR-0063
---

# ADR-0064: Save the result of a replay only if a newer parser is the only reason for it

## TL;DR

`drishti replay --apply` saves the texts that the preview shows, each as a new version with the mark `replayed`. It saves a text only if the page is certainly the same and a newer parser made the difference. So a real change of a page never looks like a change of the parser, or the other way round.

## Context

A better parser helps only new visits, unless the saved originals are read again. ADR-0063 shows what would change. Saving it is riskier: a mistake reaches every page, a crawler can work on the same pages at that moment, and the list of changed pages (ADR-0062) must not fill up with changes that no page made.

## Decision

`drishti replay --apply` and `drishti replay <url> --apply` save. Without `--apply`, the command stays a preview in read-only transactions.

### Which texts are saved

All of this must be true:

- The saved text came from this same original, and this address wrote it last.
- The canonical URL is the same.
- An older parser version made the saved text, or an unknown one.

Everything else is left to the next crawl and counted with its reason:

| Case | Why it is not saved |
| --- | --- |
| The parser version is the same, but the text differs | The parser changed without a new `EXTRACTOR_VERSION`, or there is a bug. The output says so |
| A newer parser made the saved text | An old checkout must not bring an old text back |
| Another canonical URL | The text would go to another document |
| No saved text | The document would be new, not changed |
| The saved text is from an earlier original | The page changed too, not only the parser |
| Feed or API text, text from another address, or rejected by today's parser | As in the preview |

So `--apply` on a database that is up to date saves nothing.

### What is written

**The text differs.** The document gets the new title, description, body, author, dates, type, metadata and hash. `updated_at` moves, so the indexer picks it up. The text is also saved as a new version with `replayed` = true, today's `extractor_version`, and the time and visit of the original. The older versions stay.

**The text is the same.** `confirmed_extractor_version` of the newest version is set to today's parser version. Nothing else changes, not even `updated_at`.

**Never changed:** `last_seen_at`, the availability, who acquired the page, the crawl queue, visits, events and raw files. A removed page stays removed. No link is queued.

### Two columns in `document_version`

- `replayed` says that this text came from the same original as the version before it.
- `extractor_version` says which parser made the text. It never changes.
- `confirmed_extractor_version` says which newer parser was proven to give the same text from the same original. It is null without a proof.

One column for the last two is not enough. Take a page with versions 1 and 2, both made by parser 1. Version 2 is a real change. Parser 2 then reads the text of version 2 again without a difference. Setting `extractor_version` of version 2 to 2 would help the comparison with version 3, but the change from 1 to 2 would then look like a change of the parser. With both numbers, both comparisons are right.

`document` has no `extractor_version`. Its text equals its newest version, which has it.

### How it is saved

1. Pages are read, parsed and compared as in the preview, without an open transaction. Pages with nothing to save need no lock and no write.
2. The others are saved in transactions of up to 10 pages. Each one takes the advisory locks of the crawler in the same order, with the same function (`lock_documents`).
3. Under the locks, the pages and their documents are read and compared again, with the same code as before. Only what is still to save is written. A page that was crawled or moved in the meantime goes back to step 1.
4. A deadlock repeats the whole transaction, as in the crawler. Nothing is parsed again for it.

There is no bookmark. Running the command again reads all pages again and saves the rest.

### Order of work after a parser change

1. Raise `EXTRACTOR_VERSION`.
2. `drishti replay` and look at the result.
3. Back up the database.
4. Restart all crawlers, so that they use the new parser.
5. `drishti replay --apply`, before the next crawl.

A crawler that still runs the old code brings the old text back at its next full download of the page, and that looks like a change. Step 5 comes before the next crawl, because a crawl with the new parser would save the parser's change without the mark.

### The other commands

- `drishti diff` between a replayed version and the one before it says that the original is the same, and shows every difference.
- `drishti changes` does not list such a pair. It counts it, and `--all` lists it with a mark.
- `drishti versions` shows `(replay)` behind the number.

## Options considered

| Option | Pros | Cons | Verdict |
| --- | --- | --- | --- |
| Save only pure parser changes, with a mark | Every version has one clear reason | Some pages wait for the next crawl | chosen |
| Save everything that the preview shows | Complete at once | Mixes changes of the page and of the parser | rejected |
| Overwrite the newest version | No extra text stored | The older text is lost, and a bad parser cannot be undone | rejected |
| Move `extractor_version` forward for the same text | One column less | An earlier real change looks like a parser change | rejected |
| One transaction for all pages | All or nothing | Blocks crawlers for the whole run | rejected |
| A bookmark for the next run | Skips finished pages | More state that can be wrong; reading again is safe | rejected |
| Compare only once, under the locks | One comparison | Locks and transactions also for pages with nothing to save | rejected |

## Why

The list of changed pages and later the crawl schedule depend on knowing what changed: the page or the parser. A replay is the only moment when Drishti knows this for certain, so it saves that knowledge and leaves every unclear case alone.

## Consequences

- Gained: a better parser reaches old pages without a download, and the list of changes stays clean.
- Accepted limitations / tech debt:
  - A change of only the author, a date or tags is not saved, because it is not in the hash. The next crawl brings it.
  - Every page with a new text is stored once more, as with any change.
  - The command cannot know if an old crawler is still running.
  - The time of a replayed version is the time of the download, not of the replay. No column holds the time of the replay.
- What now depends on this decision: the `change` table and adaptive recrawl (rest of 1.5 and 1.6) may use `replayed`.

## Invariants

- A real change of a page never has `replayed` = true.
- Without `--apply`, nothing is written.
- A page is saved completely or not at all, whatever ends the command.
- A second run without a crawl in between writes nothing.
- A newer text is never replaced by an older one.

## Failure modes

- The command is stopped or killed, or the connection is lost: up to 10 pages per open transaction are not saved. The next run saves them.
- A crawler saves the same page at the same time: one waits for the other. If the crawler was first, the page is read again.
- Two runs at the same time: each text is saved once.
- A lock is held for more than a minute: the command ends with an error. The next run goes on.

## Evidence

- Measured with 3,000 generated pages like those of a documentation site, 308 KB on average, with the default of 10 cores on a processor with 20:

| Run | Time | Pages per second | Processor time of the first process |
| --- | --- | --- | --- |
| Preview, every text differs | 91 s | 33 | 5% of one core |
| `--apply`, every text differs | 93 s | 32 | 15% of one core |
| `--apply` again, nothing to save | 94 s | 32 | 5% of one core |
| `--apply`, every text is the same | 94 s | 32 | 8% of one core |

Saving costs almost nothing next to parsing. The first process needs a little more memory, 0.13 GB instead of 0.12. 3,000 new versions made the table 70 MB larger.

- The migration changed a table of 6,000 versions and 144 MB in about 2 ms. PostgreSQL does not rewrite the rows.

- `tests/crawler/worker/test_replay_apply.py`: which pages are saved and what is written, a second run, two runs at once, a crawl before and after the save, a real deadlock, a killed command, Ctrl+C and a lost connection.
- `tests/crawler/worker/test_replay_and_writer.py`: 108 combinations of page history and parser. Every saved text equals what the real writer would save.
- `tests/crawler/worker/test_version_migration.py`: the migration with rows, up and down twice.
- Not tested: pages from real sites.

## Revisit when

- Parser changes to the author, dates or tags must be saved too.
- A replay saves so many texts that the table becomes too large.
- There is a second parser.

## Rules for future changes

- Save a replayed text only if a newer parser is the only reason for the difference. Count everything else with its reason.
- Set `replayed` only in `save_replayed`, and never for a visit.
- Do not change `extractor_version` of a saved version. A proof for a newer parser goes into `confirmed_extractor_version`.
- Take the locks with `lock_documents` before you write a document, and compare again after that.
- Do not move `last_seen_at` or the availability in a replay. Nobody saw the page.
- Keep reading and parsing outside of the transaction that saves.
- Regression tests that must keep passing: `test_replay_apply.py`, `test_replay_and_writer.py`.
