# History 1.3 — Keep table headers in one line

December 29, 2026 · Status: done.

## What was wrong

Every header cell of a table had a line of its own, while the other cells of a row shared one:

```text
before        after
Name          Name | Use
| Use         next() | one value
next() | one value
```

The parser starts a new line for each block of a page, such as a paragraph or a row. `th` was in that list, and `td` was not. Now it is not in the list either. [Extractor](../../../crawler/parser/html/extractor.py)

This changes the text of pages, so `EXTRACTOR_VERSION` is now 2. It is the first change of the parser that `drishti replay --apply` brings to saved pages.

## What to do after the update

1. Run `poetry run drishti replay` and look at the result. Only pages with header cells should change.
2. Back up the database.
3. Restart all crawlers. One that still runs the old code brings the old texts back.
4. Run `poetry run drishti replay --apply` before the next crawl.

The [README](../../../README.md#save-the-text-of-a-new-parser) explains the last step. The pages do not count as changed in `drishti changes`.

## How it was checked

- 10,000 random pages, many of them with broken HTML, were read by the old and the new parser. The 6,361 pages without a header cell gave the same result. On the 3,639 others, the new text equals what the old parser gave when each `th` was replaced by `td`. Headings and code blocks were the same.
- Parsing takes the same time: 74 ms per documentation page with both parsers, and 81 ms if every table cell is a header.
- One test follows a page from a text of version 1 through the preview and `--apply` to the next crawl. [Test](../../../tests/crawler/worker/test_replay_apply.py)
- Not checked: pages from real sites.

## What is open

A paragraph, a list or a line break inside a cell still splits the row, for header cells and other cells alike. Pages made with Sphinx, such as the Python documentation, put a paragraph into every cell of many tables, so **those tables do not get better with this change**. It is a separate fault, and its fix needs another `EXTRACTOR_VERSION`.
