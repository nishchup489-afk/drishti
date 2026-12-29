# History 1.5 — Show what changed on a page

December 29, 2026 · Status: done.

## What was built

`drishti diff <url>` shows what changed between two saved versions of a page and leaves out noise. [ADR-0062](../../../docs/document-writer/ADR-0062-show-changes-and-hide-only-certain-noise.md) has the rules and the reasons.

1. The comparison goes line by line. Each change has a kind (heading, code, table or text) and the heading above it. [Comparison](../../../crawler/page_diff.py)
2. Six kinds of noise are hidden: last updated date, publication date, copyright year, view or comment count, relative time, and spacing. The output always says how many changes were hidden and why. [Rules](../../../crawler/page_noise.py)
3. `--from` and `--to` choose the versions. `--all` shows the noise too. [Command](../../../crawler/monitor.py)
4. Pairs of example pages are plain files, and a new folder is a new test. [How to add one](../../../tests/crawler/page_diff/README.md)
5. In a terminal, the output has colors, wrapped lines and marks on the words that differ. A file or a pipe gets plain text. [Terminal view](../../../crawler/page_diff_view.py)
6. `drishti changes` lists the pages that changed recently, newest first, with the command that shows each change. Pages with only small changes are counted for each rule. [List](../../../crawler/page_changes.py)

7. The table `change` has one row for each pair of neighbouring versions: real, small, made by the parser, or unsure. The indexer fills it while a crawl runs. [ADR-0066](../../../docs/document-writer/ADR-0066-one-row-for-each-change.md) has the reasons, and there is an [execution plan](execplan-change-table.md). [Recorder](../../../crawler/change_recorder.py)

The crawler works as before.

## What is open

Nothing in 1.5. Adaptive recrawl (1.6) will use the rows of the kind `real`.

## Measured result

A typical page takes 4 ms and a page of 216 KB takes 86 ms. The terminal view adds 2 ms and 11 ms. With 20,000 versions of 13 KB, `drishti changes` takes 2.3 seconds, and 5.4 seconds if no change is real. That was before the `change` table. With it, 1,000 small changes take 0.02 seconds instead of 2.

The indexer needs 3 ms for each new version, and 26 ms to find out that there is none among 100,000.

On 86 pairs of older copies of real pages, 64 had changes. All 27 changes that are hidden now are noise. With the first rules, 8 of 9 were not certain. [EXP-0014](../../../docs/document-writer/EXP-0014-noise-rules-on-real-pages.md)

## Cases that needed care

- **A recorder could have blocked a crawler.** A crawler locks its address and then the page. The recorder now skips what is locked and takes it in the next round.
- **New rules make old rows wrong.** Each row has the version of the rules, and older ones are computed again without looking new.
- **Counters of different articles were compared.** In a list, `8 comments` of an old article became `11 comments` of a new one. A line that occurs more than once is now hidden only if the lines above it are the same.
- **"2 days ago" can be news.** It is hidden only if it grew by the time between the visits.
- **Equal lines made `difflib` very slow.** A page of 3,000 equal lines took three minutes. With a limit on the pairs it looks at, it takes 0.02 seconds.
- **A table can look like noise.** `1,000 views` in a price table is a limit, not a counter. Dates and counts in tables are always shown.
- **A heading can be a date.** `Updated 3 May 2026` names an entry in a changelog. Dates and counts in titles and headings are always shown.
- **A plan limit looks like a counter.** `10,000 views` in a list is hidden only if the number did not go down and is not round in both versions.
- **A year alone can describe a book.** `Published 2019` becoming 2020 is shown.
- **A version number can look like a date.** `2026.05.03` is shown.
- **A list of contents repeats the headings.** The last place that fits is taken as the heading.
- **Bold text in a heading changes the saved heading but no line.** The command says so instead of claiming that both versions are the same.
- **Words are marked only in certain pairs.** Each removed line must share at least half of its words with the added line at the same place, and fit no other line as well. Otherwise nothing is marked. Lines over 2,000 characters and blocks of more than 20 lines are not searched, to stay fast.
- **Page text can look like a color command.** `[red]` or `[link=...]` in a page is shown as it is.
- **Nearly all changes can be small.** Then a list of 20 real changes could need a very long search. It stops after 1,000 comparisons and says from which date on not everything was checked.
- **A copied command could run a program.** A page chooses its own canonical URL, and `$(...)` in it would run in a shell. For such a URL, no command is printed.
- **Rich cut long commands at the edge of the window.** They now stay in one piece, so they can be copied.
- **Windows failed on an emoji in a pipe.** `drishti diff` writes UTF-8 to a file or pipe. `drishti versions` still fails there.
