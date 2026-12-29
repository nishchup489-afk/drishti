"""Rows of HTML tables in the extracted text."""
import re

import pytest

from crawler.page_diff import compare_versions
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


def test_code_block_in_a_table_keeps_its_lines():
    table = "<table><tr><th>Example</th><th>Use</th></tr><tr><td><pre>if x:\n    yield 1</pre></td><td>lazy</td></tr></table>"
    assert lines(table) == ["Example | Use", "if x:", "    yield 1", "| lazy"]


def test_changed_header_is_shown_as_a_row_of_a_table():
    def version(number, use):
        body = "\n".join(lines(f"<table><tr><th>Name</th><th>{use}</th></tr>{ROW}</table>"))
        return DocumentVersion(version_no=number, title="Table", body=body, extractor_version=2, metadata_={}, replayed=False)

    [change] = compare_versions(version(1, "Use"), version(2, "Purpose"), show_all=False).changes
    assert (change.kind, change.removed, change.added) == ("Table", ("Name | Use",), ("Name | Purpose",))
