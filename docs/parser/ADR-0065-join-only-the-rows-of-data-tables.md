---
id: ADR-0065
title: Write a table row in one line only if all its cells are short
status: accepted
date: '2026-12-29'
area: crawler
feature: parser
code:
- crawler/parser/html/extractor.py
supersedes: null
superseded_by: null
related:
- ADR-0061
- ADR-0062
- ADR-0064
---

# ADR-0065: Write a table row in one line only if all its cells are short

## TL;DR

A row of a data table is one line of text: `Name | Use`. Paragraphs, lists and line breaks inside a cell no longer split it. A row with a large cell keeps one line for each block, because old sites put their whole page into table cells.

## Context

The parser starts a new line for each block. Sphinx, which makes much of the documentation that Drishti crawls, puts a paragraph into every cell. So each cell had its own line, with a line `|` between them.

Joining every row is not possible. Many old sites use a table for the layout of the page, with the menu in one cell and the text in another. Such a page would become one very long line, which is bad for reading, search and `drishti diff`.

## Decision

A row is one line if it has at least two cells and every cell is short. A cell is short if

- it holds only text, inline tags, `br`, `p`, `div`, `ul`, `ol` and `li`,
- it has at most 5 parts of text, and
- its text has at most 500 characters. Every tag and every piece of text inside counts as one more character.

The parts of a cell are joined with a space. Each list item starts with `•`. If one cell is not short, the whole row is written as before, with a line for each block. `pre` is never short, so code keeps its lines.

The rule looks only at the HTML of the row, so the same page always gives the same text.

The search in a cell stops at the first tag that is not allowed, and at the limits. So it never goes into a nested table, and nesting does not make it slower.

## Options considered

| Option | Pros | Cons | Verdict |
| --- | --- | --- | --- |
| Judge each row by its cells | A table can have both kinds of rows. Cheap | Rows of one table can look different | chosen |
| Judge the whole table | All its rows look alike | One code example splits the table of a whole page | rejected |
| Join every row | Simple | Layout pages become one line | rejected |
| Trust `role`, `class` or `thead` | Clear where it is given | Many data tables have none of them | rejected |

## Why

On 19 real pages, 440 rows were split although their cells were simple. In nearly all of them, a cell had 1 to 4 parts and at most 340 characters. The limits are a little above that.

## Consequences

- Gained: tables made with Sphinx are readable, and a changed cell is shown together with the rest of its row.
- Accepted: a cell that holds source code with `br` inside `code` or `samp`, and not in `pre`, loses its line breaks. That was the case in 3 of 469 changed rows.
- Accepted: a small layout row, such as two links side by side, becomes one line too.
- Accepted: a table with a single row is shown as "Text" by `drishti diff`, because a sentence can contain ` | ` too. This was already so for plain cells.

## Invariants

- `pre` inside a cell keeps its lines and stays in `code_blocks`.
- Only the line ends and `•` differ from the text with a line for each block. No text is lost or added.

## Evidence

- 12,000 random pages, many with broken HTML, were compared with a second implementation of the rule that feeds the parser of version 1. All texts were equal. Pages without a header cell and without such a row did not change.
- 19 pages of 14 sites: 469 lines changed, the longest new line has 323 characters, and no layout page became one line.
- Time to extract the text: 67 ms per documentation page before and 68 ms now. If every table cell is a header cell with a paragraph: 76 ms and 77 ms. 100 nested layout tables: 326 ms and 306 ms. One page with 20,000 rows of such cells: 1.7 s and 2.1 s.
- Tests: `tests/crawler/parser/test_html_tables.py`.

## Revisit when

- A site with real data tables goes over the limits.
- Search needs the cells of a table as separate values.

## Rules for future changes

- Join a table row only if all its cells are short. Do not join the rows of layout tables.
- Stop the search in a cell at the first large block, so that nested tables stay cheap.
