# Execution plan: keep table rows in one line

This plan follows PLAN.md at the repository root. It is a living document.

## Purpose / Big Picture

After this change, a row of a data table is one line in the saved text, also if its cells are header cells or hold paragraphs, lists or line breaks. Pages that use tables for their layout stay readable. See it by running `poetry run pytest tests/crawler/parser/test_html_tables.py -q`.

## Progress

- [x] (2026-12-29) Header cells, with `EXTRACTOR_VERSION` 2 and a test through `replay --apply`.
- [x] (2026-12-29) Fetched real pages, one request at a time, to choose the limits.
- [x] (2026-12-29) Rows with short blocks in their cells.
- [x] (2026-12-29) Comparison of the old and the new parser, and speed.
- [x] (2026-12-29) ADR-0065, overview, project log, checklist.
- [x] (2026-12-29) Ruff, Pyright, full suites, review of the diff.

## Surprises & Discoveries

- Observation: the first fix did nothing for Sphinx, because it puts a paragraph into every cell.
  Evidence: 385 rows on six pages of the Python, SQLAlchemy and Sphinx documentation were still split.

## Decision Log

- Decision: judge each row by itself, with limits for the parts and the size of a cell.
  Rationale: ADR-0065.
  Date/Author: 2026-12-29.
- Decision: `EXTRACTOR_VERSION` stays 2 for both changes.
  Rationale: version 2 was not released between them, so no saved text has the state in the middle.
  Date/Author: 2026-12-29.

## Outcomes & Retrospective

The rows of all Sphinx pages that were tried are one line. No tried layout page became one long line. Three rows on one page lost line breaks inside source code.

## Context and Orientation

`crawler/parser/html/extractor.py` walks through the main part of a page and collects lines of text. Each block starts a new line. `crawler/page_diff.py` recognizes a table row by ` | `. `EXTRACTOR_VERSION` in `crawler/processing/processing.py` says which parser made a text, and `drishti replay --apply` brings a new parser to saved pages.

## Plan of Work

Take `th` out of the list of blocks. For each `tr`, decide if all cells are short, and if so, write a space where a line would end.

## Concrete Steps

    poetry run pytest tests/crawler/parser tests/crawler/page_diff tests/crawler/worker/test_replay_apply.py -q

## Validation and Acceptance

Sphinx tables give one line for each row. A layout table keeps a line for each block. A page without tables does not change.

## Idempotence and Recovery

The change only affects parsing. The older texts stay as versions.

## Interfaces and Dependencies

No new dependency, setting or public function.
