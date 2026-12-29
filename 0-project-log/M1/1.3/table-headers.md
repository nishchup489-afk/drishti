# History 1.3 — Keep table rows in one line

December 29, 2026 · Status: done.

## What was wrong

Every header cell of a table had a line of its own. A paragraph, a list or a line break inside any cell split the row as well. Sphinx puts a paragraph into every cell, so its tables looked like this:

```text
before        after
Name          Name | Use
|             next() | one value
Use
next()
|
one value
```

There were two causes in the [extractor](../../../crawler/parser/html/extractor.py):

- The parser starts a new line for each block of a page. `th` was in the list of blocks, and `td` was not. Now it is not in the list either.
- Blocks inside a cell started new lines too. Now a row is one line if all its cells are short. Old sites put their whole page into table cells, and such rows keep a line for each block. [ADR-0065](../../../docs/parser/ADR-0065-join-only-the-rows-of-data-tables.md) has the exact rule.

This changes the text of pages, so `EXTRACTOR_VERSION` is now 2. It is the first change of the parser that `drishti replay --apply` brings to saved pages.

## What to do after the update

1. Run `poetry run drishti replay` and look at the result. Only pages with tables should change.
2. Back up the database.
3. Restart all crawlers. One that still runs the old code brings the old texts back.
4. Run `poetry run drishti replay --apply` before the next crawl.

The [README](../../../README.md#save-the-text-of-a-new-parser) explains the last step. The pages do not count as changed in `drishti changes`.

## How it was checked

- 12,000 random pages, many of them with broken HTML, were read by the old and the new parser. All new texts equal those of a second, separate implementation of the rule. Pages without a header cell and without such rows did not change. Headings and code blocks were always the same.
- 19 pages of 14 real sites, among them the Python documentation, SQLAlchemy, Sphinx and old sites with layout tables: 469 new lines, the longest with 323 characters. No layout page became one line. Three rows got worse: they hold source code with line breaks outside of `pre`.
- Parsing takes about the same time: 67 ms per documentation page before and 68 ms now. 100 layout tables inside each other take 326 ms and 306 ms.
- One test follows a page from a text of version 1 through the preview and `--apply` to the next crawl. [Test](../../../tests/crawler/worker/test_replay_apply.py)

## What is open

Six other faults of the parser are in the [checklist](../../../CHECKLIST.md) under 2.7. One fault of `drishti diff` is there under 1.5.
