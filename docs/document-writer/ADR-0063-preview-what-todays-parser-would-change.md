---
id: ADR-0063
title: Preview what today's parser would change by reading saved originals again
status: accepted
date: '2026-12-28'
area: crawler
feature: document-writer
code:
- crawler/replay.py
- crawler/_worker_processes.py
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

`drishti replay <url>` shows the difference for one page. `drishti replay` reads every page and prints a summary. `--apply` saves the result (ADR-0064). Without it, everything below is read-only.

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

Every read uses a `READ ONLY` transaction, so PostgreSQL itself refuses a write. Pages are read in batches of 50. A batch has no transaction open while its pages are parsed. Afterwards the pages are looked up again, and one that was crawled or moved in the meantime is replayed again.

### Several cores

Almost all the time goes into parsing HTML, so `drishti replay` parses in several processes. `--cores N` sets how many. `--cores 1` starts no other process, and neither does the replay of a single page.

- Without the option, half of the available cores are used, but at most 16. Half keeps the computer usable. 16 processes need about 3 GB of memory.
- The other processes only read the raw file, parse and process. All database work stays in the first one.
- Two batches, plus one for every 25 cores or part of that, are in work at a time. This keeps the cores busy and bounds the memory. Results are shown in the order of the batches, so the output is the same for any number of cores.
- If one of the processes dies, the command stops with an error instead of showing incomplete counts.
- Ctrl+C reaches only the first process, which then kills the others. If the first process is killed itself, the others notice it and end.

## Options considered

| Option | Pros | Cons | Verdict |
| --- | --- | --- | --- |
| Preview first, save later | A mistake in the replay harms nothing | Two steps to build | chosen |
| Save changed text at once | One step | A mistake changes every page | rejected |
| Read whole WARC files (`--from-warc <file>`) | Needs no database | Reads replaced originals too, and does not know which text belongs to a record | rejected |
| Choose a parser (`--parser html-v2`) | Two parsers can be compared | There is only one parser | rejected |
| Take the headers from the stored original | Simpler | Misses a newer `noindex` or charset, and reports changes that are none | rejected |
| Hide noise as `drishti diff` does | Shorter output | Hides a change of the parser | rejected |
| Several processes | 9 times as fast with 10 cores | About 0.2 GB of memory for each | chosen |
| One process only | Simplest | About 45 minutes for the pages of the owner | rejected |
| Threads | Less memory | Python runs only one of them at a time | rejected |
| Use all cores by default | Fastest | The computer is hard to use meanwhile | rejected |
| Continue without a process that died | The other pages are still read | The page that ended it would end the next one too, unless it is found and skipped | rejected for now |

## Why

The preview is only useful if zero means zero. So it uses the crawler's own functions, the writer's own comparison, and a count for everything it could not compare.

## Consequences

- Gained: a parser change can be checked on all saved pages before it goes live.
- Accepted limitations / tech debt:
  - A change of only the author, a date or tags is not reported.
  - A page crawled before originals were kept needs one new crawl.
  - A page with two addresses is read twice, once for each.
  - If two addresses share a page, only the one that wrote the saved text is compared.
  - One page that makes a process crash stops the whole replay, and the error does not name it.
  - A page with around 1,000 nested tags is at the limit of what the parser can read. There, it can be read with some numbers of cores and rejected with others.
  - Each process also loads the code of the command itself, because Windows starts Python processes like that. This takes about 3 seconds and 90 MB.
- What now depends on this decision: `--apply` (ADR-0064).

## Invariants

- The command makes no network request and, without `--apply`, writes nothing to the database. It never changes the raw files.
- Every address with an original is in exactly one count, or in two if it brought another page before.
- A page that was not compared is never counted as "same".
- The output does not depend on the number of cores.
- No process is left after the command has ended, whatever ended it.

## Failure modes

- A page is crawled during the replay: it is read again.
- `drishti raw clean` moves an original during the replay: the page is read again from the new place.
- A process dies, for example because the memory is full: the command stops with an error.
- The page text contains control characters: they are printed as visible codes.

## Evidence

- Measured with 3,000 generated pages like those of a documentation site: 300 KB on average, with long navigation, colored code and tables. Windows 11, Python 3.14, a processor with 20 cores of two kinds, 11 to 14% of it used by other programs. The 3 to 5 seconds until the first result are not included. The run with one core was stopped after 200 pages, with 2 cores after 400 and with 4 after 750.

| Cores | Pages per second | Compared with one core | Memory of all processes that read pages |
| --- | --- | --- | --- |
| 1 | 4.2 | 1 | 0.2 GB |
| 2 | 9.6 | 2.3 | 0.4 GB |
| 4 | 18.7 | 4.5 | 0.8 GB |
| 10 (the default here) | 36.4 | 8.7 | 1.9 GB |
| 20 | 54.4 | 13 | 3.7 GB |

- With 20 cores, 18 were busy on average and the first process used 8% of one. So the processor is the limit, not the database or the first process. Some of its cores are slower than others.
- One page took 160 ms in one process: 40% building the tree of the HTML, 42% extracting the text, 10% links and 5% metadata. Python code in Beautiful Soup does most of that. Copying the tree before the text is extracted is about a quarter of all the time.
- An earlier measurement gave 53 pages per second with one core. Its pages were small (48 KB) and simple, and real ones are much slower.
- Tests: `tests/crawler/worker/test_replay.py` and `test_replay_cores.py`. The second one presses Ctrl+C in a real console and looks for processes that are left. The pages in it are crawled by the real job, and replaying them gives no difference. The test for "nothing is written" compares every row of every table and every byte of the raw files.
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
- Keep database work out of the processes that parse, and keep the output the same for any number of cores.
- Start processes only through `worker_processes`, so that none is left behind.
- Take the headers from the newest 200 visit with this body, not from the visit that stored it.
- Regression tests that must keep passing: `tests/crawler/worker/test_replay.py` and `test_replay_cores.py`.
