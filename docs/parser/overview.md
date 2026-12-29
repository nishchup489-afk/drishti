# HTML and structured resource parsing

Area: crawler · Status: active

## Purpose

Extracts documents and discovery links from HTML, XML sitemaps, RSS/Atom and mapped JSON. Parsing is bounded and separate from persistence; page meta policy aggregates every applicable restriction.

The text of an HTML page has one line for each block, such as a paragraph, heading or list item. The cells of a table row share one line and are joined with ` | `, header cells included. If a cell is large, as in tables for the layout of a page, the row has a line for each block instead ([ADR-0065](ADR-0065-join-only-the-rows-of-data-tables.md)).

Reviewed against `facd333` on 2026-11-02. “Active” means implementation exists, not that it is integrated into every caller or production-verified.

## Code

- [`crawler/src/crawler/parser`](../../../crawler/src/crawler/parser)

## How-it-works docs

- [`crawler/src/crawler/parser/docs/parser.md`](../../../crawler/src/crawler/parser/docs/parser.md)
- [`crawler/src/crawler/parser/docs/sitemap.md`](../../../crawler/src/crawler/parser/docs/sitemap.md)
- [`crawler/src/crawler/parser/docs/rss_atom.md`](../../../crawler/src/crawler/parser/docs/rss_atom.md)
- [`crawler/src/crawler/parser/docs/json_api.md`](../../../crawler/src/crawler/parser/docs/json_api.md)

## Records

| ID | Type | Title | Status |
| --- | --- | --- | --- |
| [ADR-0018](ADR-0018-bounded-format-adapters.md) | decision | Parse HTML, sitemap, feed and JSON resources into explicit shared contracts | accepted |
| [ADR-0065](ADR-0065-join-only-the-rows-of-data-tables.md) | decision | Write a table row in one line only if all its cells are short | accepted |
| [INC-0012](INC-0012-robots-metadata-union.md) | incident | Later or bot-specific robots metadata restrictions were ignored | resolved |

## Decisions to record

The identified decisions for this feature are indexed above. Record new decisions or changed trade-offs before altering their invariants.

## Rules for future changes

- Add malformed and boundary fixtures with each adapter change.
- Preserve code indentation and typed discovery links.
- Raise `EXTRACTOR_VERSION` when the same page would give another text ([ADR-0061](../document-writer/ADR-0061-keep-every-version-of-a-pages-text.md)).
- Join a table row only if all its cells are short. Do not join the rows of layout tables.
- Stop the search in a cell at the first large block, so that nested tables stay cheap.
- Read header cells and other cells of a table in the same way. `drishti diff` recognizes a row by ` | `.
- Do not replace all-tag policy aggregation with first-tag lookup.
- Keep parser and crawler bot identity aligned.
