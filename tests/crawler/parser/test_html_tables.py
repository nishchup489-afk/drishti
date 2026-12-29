"""Rows of HTML tables in the extracted text."""
from datetime import datetime, timezone
import re

import pytest
from bs4 import BeautifulSoup

from crawler.page_diff import compare_versions
from crawler.parser.html.extractor import extract_main_content
from crawler.parser.parser import parse
from db.models.document_version import DocumentVersion


def lines(html):
    page = f"<html><head><title>Table</title></head><body><main>{html}</main></body></html>".encode()
    [document] = parse(url="https://example.com/table", content=page, content_type="text/html").documents
    return document.body.splitlines()


ROW = "<tr><td>next()</td><td>one value</td></tr>"


ROWS = {
    "thead": (f"<table><thead><tr><th>Name</th><th>Use</th></tr></thead><tbody>{ROW}</tbody></table>",
              ["Name | Use", "next() | one value"]),
    "no thead": (f"<table><tr><th>Name</th><th>Use</th></tr>{ROW}</table>", ["Name | Use", "next() | one value"]),
    "several header rows": (f"<table><thead><tr><th>A</th><th>B</th></tr><tr><th>C</th><th>D</th></tr></thead>{ROW}</table>",
                            ["A | B", "C | D", "next() | one value"]),
    "header in tfoot": (f"<table>{ROW}<tfoot><tr><th>Sum</th><td>1</td></tr></tfoot></table>",
                        ["next() | one value", "Sum | 1"]),
    "first cell of each row": ("<table><tr><th>Speed</th><td>10</td><td>20</td></tr><tr><th>Size</th><td>1</td><td>2</td></tr></table>",
                               ["Speed | 10 | 20", "Size | 1 | 2"]),
    "header between other cells": ("<table><tr><td>1</td><th>Name</th><td>2</td></tr></table>", ["1 | Name | 2"]),
    "spaces and line ends": ("<table>\n <tr>\n  <th>\n   Long\n   name\n  </th>\n  <th> Use </th>\n </tr>\n</table>",
                             ["Long name | Use"]),
    "link, code and span": ("<table><tr><th><a href='/n'>Name</a></th><th><code>yield</code> <b>now</b></th>"
                            "<th><span>U</span><span>se</span></th></tr></table>", ["Name | yield now | Use"]),
    "empty cells": ("<table><tr><th></th><th>Low</th><th></th><th>High</th></tr></table>", ["| Low | | High"]),
    "colspan and rowspan": ("<table><tr><th rowspan='2'>Name</th><th colspan='2'>Size</th></tr>"
                            "<tr><th>Low</th><th>High</th></tr></table>", ["Name | Size", "Low | High"]),
    "caption": ("<table><caption>Speeds</caption><tr><th>Name</th><th>Use</th></tr></table>", ["Speeds", "Name | Use"]),
    "nested table": ("<table><tr><th>Outer</th><td><table><tr><th>A</th><th>B</th></tr></table></td></tr></table>",
                     ["Outer |", "A | B"]),
    "no header": (f"<table>{ROW}</table>", ["next() | one value"]),
    "text around it": ("Before<table><tr><th>Name</th><th>Use</th></tr></table>after", ["Before", "Name | Use", "after"]),
}


@pytest.mark.parametrize(("table", "expected"), ROWS.values(), ids=ROWS)
def test_cells_of_a_row_stay_in_one_line(table, expected):
    assert lines(table) == expected


@pytest.mark.parametrize("cells", [
    "<th>One<br>two</th><th>Three</th>",
    "<th><p>One</p></th><th><p>Two</p><p>three</p></th>",
    "<th><div>One</div></th><td>Two</td>",
    "<th><ul><li>One</li><li>Two</li></ul></th><th>Three</th>",
    "<th>One<pre>a = 1\n  b = 2</pre></th><th>Two</th>",
    "<th><h3>One</h3></th><th>Two</th>",
], ids=["br", "p", "div", "list", "code block", "heading"])
def test_header_cell_is_read_like_any_other_cell(cells):
    table = f"<table><tr>{cells}</tr>{ROW}</table>"
    assert lines(table) == lines(re.sub(r"(</?)th>", r"\1td>", table))


# Cells like those of Sphinx and of other tools that put blocks into a cell
BLOCKS_IN_CELLS = {
    "paragraph in each cell": (
        "<table class='docutils align-default'><thead><tr class='row-odd'><th class='head'><p>Name</p></th>"
        "<th class='head'><p>Use</p></th></tr></thead><tbody><tr class='row-even'><td><p><code>next()</code></p></td>"
        "<td><p>one value</p></td></tr></tbody></table>", ["Name | Use", "next() | one value"]),
    "several paragraphs": ("<tr><td><p>One</p><p>two</p></td><td><p>Three</p>\n<p>four</p>five</td></tr>", ["One two | Three four five"]),
    "br": ("<tr><td>One<br>two<br/></td><td><br>Three</td></tr>", ["One two | Three"]),
    "div": ("<tr><td><div><div>One</div></div></td><td>Two</td></tr>", ["One | Two"]),
    "list": ("<tr><td>Modes</td><td><ul class='simple'><li><p>read</p></li><li><p>write</p></li></ul></td></tr>",
             ["Modes | \u2022 read \u2022 write"]),
    "numbered list after a text": ("<tr><td>Steps<ol><li>open<li>read</ol></td><td>2</td></tr>", ["Steps \u2022 open \u2022 read | 2"]),
    "list in a list": ("<tr><td><ul><li>a<ul><li>b</li></ul></li></ul></td><td>2</td></tr>", ["\u2022 a \u2022 b | 2"]),
    "empty blocks and items": ("<tr><td><p></p></td><td><ul><li></li><li>one</li></ul></td><td><p>Two</p></td><td></td></tr>",
                               ["| \u2022 one | Two |"]),
    "comment between the cells": ("<tr><!-- a --><td><p>One</p></td><!-- b --><td><p>Two<!-- c --></p></td></tr>", ["One | Two"]),
    "end tags left out": ("<tr><td><p>One<td><p>Two<tr><td><p>Three<td>Four", ["One | Two", "Three | Four"]),
    "spans over cells": ("<tr><td colspan='2'><p>One</p></td><td rowspan='2'><p>Two</p></td></tr><tr><td><p>3</p></td><td><p>4</p></td></tr>",
                         ["One | Two", "3 | 4"]),
    "five parts": (f"<tr><td>{'<p>a</p>' * 5}</td><td>b</td></tr>", ["a a a a a | b"]),
    "no text at all": ("<tr><td><p></p></td><td><br></td></tr>", ["|"]),
}


@pytest.mark.parametrize(("rows", "expected"), BLOCKS_IN_CELLS.values(), ids=BLOCKS_IN_CELLS)
def test_short_blocks_in_cells_do_not_split_the_row(rows, expected):
    assert lines(rows if rows.startswith("<table") else f"<table>{rows}</table>") == expected


# One such cell, and the whole row keeps a line for each block.
LARGE_CELLS = {
    "heading": ("<h3>Part</h3><p>Text</p>", ["Part", "Text"]),
    "code block": ("<p>Text</p><pre>if x:\n    yield 1</pre>", ["Text", "if x:", "    yield 1"]),
    "nested table": ("<p>Text</p><table><tr><td><p>a</p></td><td><p>b</p></td></tr></table>", ["Text", "a | b"]),
    "section": ("<section><p>Text</p></section>", ["Text"]),
    "definitions": ("<dl><dt>Term</dt><dd>Text</dd></dl>", ["Term", "Text"]),
    "many blocks": ("<p>a</p>" * 6, ["a"] * 6),
    "long text": (f"<p>{'word ' * 150}</p><p>Text</p>", [("word " * 150).strip(), "Text"]),
}


@pytest.mark.parametrize(("cell", "expected"), LARGE_CELLS.values(), ids=LARGE_CELLS)
def test_row_with_a_large_cell_keeps_its_lines(cell, expected):
    row = f"<tr><td><p>One</p></td><td>{cell}</td><td><p>Three</p></td></tr>"
    after = ["Two | 2"]
    assert lines(f"<table>{row}<tr><td><p>Two</p></td><td><p>2</p></td></tr></table>") == ["One", "|", *expected, "|", "Three", *after]


@pytest.mark.parametrize("wrap", [lambda page: page, lambda page: f"<table><tr><td><p>Logo</p></td><td>{page}</td></tr></table>",
                                  lambda page: f"<table><tr><td>{page}</td></tr></table>"],
                         ids=["one table", "in a second table", "in a table with one cell"])
def test_layout_table_does_not_become_one_line(wrap):
    menu = "".join(f"<a href='/{name}'>{name}</a><br>" for name in ("Home", "News", "Docs", "Links", "Mail", "About"))
    text = "".join(f"<p>{f'Paragraph {number} of an old page. ' * 5}</p>" for number in range(3))
    found = lines(wrap(f"<table><tr><td>{menu}</td><td><h1>Welcome</h1>{text}</td></tr></table>"))
    assert {"Home", "News", "About", "Welcome", ("Paragraph 1 of an old page. " * 5).strip()} <= set(found)


def test_blocks_in_a_row_with_one_cell_keep_their_lines():
    assert lines("<table><tr><td><p>One</p><p>two</p></td></tr></table>") == ["One", "two"]


@pytest.mark.parametrize("extra", ["text", "<span>text</span>"])
def test_row_with_something_beside_its_cells_keeps_its_lines(extra):
    # A browser moves this out of the table, but an HTML parser can leave it there.
    soup = BeautifulSoup(f"<main><table><tr>{extra}<td><p>One</p></td><td>Two</td></tr></table></main>", "html.parser")
    assert extract_main_content(soup).body == "text\nOne\n| Two"


def test_deeply_nested_layout_tables():
    html = "<p>Text</p>"
    for _ in range(100): html = f"<table><tr><td><p>Menu</p></td><td>{html}</td></tr></table>"
    # Only the innermost row has no table inside.
    assert lines(html) == ["Menu", "|"] * 99 + ["Menu | Text"]


def test_code_block_in_a_table_keeps_its_lines():
    table = "<table><tr><th>Example</th><th>Use</th></tr><tr><td><pre>if x:\n    yield 1</pre></td><td>lazy</td></tr></table>"
    assert lines(table) == ["Example | Use", "if x:", "    yield 1", "| lazy"]


@pytest.mark.parametrize("cell", ["{}", "<p>{}</p>", "<ul><li>{}</li><li>x</li></ul>"], ids=["text", "paragraph", "list"])
def test_changed_row_is_shown_as_a_row_of_a_table(cell):
    def version(number, use):
        rows = "".join(f"<tr><th>{cell.format(name)}</th><th>{cell.format(value)}</th></tr>"
                       for name, value in (("Name", use), ("next()", "one value")))
        return DocumentVersion(version_no=number, fetched_at=datetime(2026, 1, number, tzinfo=timezone.utc), title="Table",
                               body="\n".join(lines(f"<table>{rows}</table>")),
                               extractor_version=2, metadata_={}, replayed=False)

    [change] = compare_versions(version(1, "Use"), version(2, "Purpose"), show_all=False).changes
    [old], [new] = change.removed, change.added
    assert change.kind == "Table" and "Name" in old and new == old.replace("Use", "Purpose")
