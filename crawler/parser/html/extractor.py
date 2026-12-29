"""Extract readable main content from an already-parsed HTML document.

No HTTP requests, database access, or mutations of the caller's soup tree.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import re

from bs4 import BeautifulSoup, Comment, Declaration, Doctype, NavigableString, Tag


_REMOVE_TAGS = frozenset({
    "head", "script", "style", "noscript", "template", "nav", "footer", "aside",
    "form", "button", "input", "select", "textarea", "dialog", "iframe",
    "canvas", "svg", "menu",
})
_BLOCK_TAGS = frozenset({
    "address", "article", "blockquote", "dd", "div", "dl", "dt", "h1", "h2",
    "h3", "h4", "h5", "h6", "header", "hr", "li", "main", "ol", "p",
    "section", "table", "tbody", "tfoot", "thead", "tr", "ul",
})
# A cell can hold a few of these and still be read as a part of one line.
_CELL_BLOCKS = frozenset({"br", "div", "li", "ol", "p", "ul"})
_LARGE_BLOCKS = (_BLOCK_TAGS | {"caption", "pre", "td", "th"}) - _CELL_BLOCKS
_MAX_CELL_PARTS = 5
# Characters of text, and one for each tag and text, so that a search in a cell always ends soon.
_MAX_CELL_SIZE = 500
_NOISE_MARKERS = frozenset({
    "ad-banner", "advert", "advertisement", "breadcrumb", "breadcrumbs",
    "cookie-banner", "cookie-consent", "cookie-notice", "nav", "navbar",
    "navigation", "pagination", "related-posts", "share-buttons", "side-nav",
    "sidebar", "site-footer", "site-header", "site-nav", "skip-link",
    "social-share", "table-of-contents", "toc",
})
_NOISE_ROLES = frozenset({"navigation", "complementary", "contentinfo", "search"})
_HIDDEN_STYLE = re.compile(
    r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden)\s*"
    r"(?:!important)?\s*(?:;|$)",
    re.IGNORECASE,
)
_WHITESPACE = re.compile(r"\s+")
_NOT_TEXT = (Comment, Declaration, Doctype)


@dataclass(frozen=True, slots=True)
class ExtractedContent:
    body: str
    headings: tuple[str, ...]
    code_blocks: tuple[str, ...]


def _is_noise(tag: Tag) -> bool:
    if tag.name in _REMOVE_TAGS:
        return True
    if tag.has_attr("hidden") or tag.has_attr("inert"):
        return True
    if str(tag.get("aria-hidden", "")).casefold() == "true":
        return True
    if str(tag.get("role", "")).casefold() in _NOISE_ROLES:
        return True
    if _HIDDEN_STYLE.search(str(tag.get("style", ""))):
        return True

    markers = [str(tag.get("id", "")).casefold()]
    markers.extend(str(name).casefold() for name in tag.get("class", []))
    return any(marker in _NOISE_MARKERS for marker in markers)


def _is_data_row(row: Tag) -> bool:
    """Whether the row has several cells, and all of them are short.

    Old sites use tables for the layout of the whole page. Such a cell holds headings,
    other tables or a lot of text, and one line for all of it could not be read.
    """
    cells = 0
    for child in row.children:
        if isinstance(child, Tag):
            if child.name not in {"td", "th"} or not _is_short(child):
                return False
            cells += 1
        elif isinstance(child, NavigableString) and not isinstance(child, _NOT_TEXT) and child.strip():
            return False
    return cells > 1


def _is_short(cell: Tag) -> bool:
    size = parts = 0
    new_part = True
    for node in cell.descendants:
        size += 1
        if isinstance(node, Tag):
            if node.name in _LARGE_BLOCKS:
                return False
            new_part = new_part or node.name in _CELL_BLOCKS
        elif isinstance(node, NavigableString) and not isinstance(node, _NOT_TEXT) and (text := node.strip()):
            size += len(text)
            parts += new_part
            new_part = False
        if size > _MAX_CELL_SIZE or parts > _MAX_CELL_PARTS:
            return False
    return True


class _TextCollector:
    def __init__(self) -> None:
        self._in_data_row = False
        self.lines: list[str] = []
        self.fragments: list[str] = []
        self.code_blocks: list[str] = []

    def _line_break(self) -> None:
        if self._in_data_row:
            self.fragments.append(" ")
            return
        text = "".join(self.fragments)
        self.fragments.clear()
        text = _WHITESPACE.sub(" ", text).strip()
        if text:
            self.lines.append(text)

    def walk(self, node: Tag | NavigableString) -> None:
        if isinstance(node, _NOT_TEXT):
            return
        if isinstance(node, NavigableString):
            self.fragments.append(_WHITESPACE.sub(" ", str(node)))
            return
        if not isinstance(node, Tag):
            return
        if node.name == "br":
            self._line_break()
            return
        if node.name == "pre":
            self._line_break()
            code = node.get_text("", strip=False).replace("\r\n", "\n").replace("\r", "\n").strip("\n")
            if code.strip():
                self.code_blocks.append(code)
                self.lines.append(code)
            return

        is_block = node.name in _BLOCK_TAGS
        if is_block:
            self._line_break()
        if node.name in {"td", "th"} and node.find_previous_sibling(["td", "th"]) is not None:
            self.fragments.append(" | ")
        if self._in_data_row and node.name == "li" and node.get_text(strip=True):
            self.fragments.append("\u2022 ")

        # A data row holds no other row.
        if node.name == "tr":
            self._in_data_row = _is_data_row(node)
        for child in node.children:
            self.walk(child)
        if node.name == "tr":
            self._in_data_row = False

        if is_block:
            self._line_break()

    def result(self, root: Tag) -> ExtractedContent:
        self.walk(root)
        self._line_break()
        headings = tuple(
            text
            for heading in root.find_all(["h1", "h2", "h3", "h4", "h5", "h6"])
            if (text := _WHITESPACE.sub(" ", heading.get_text(" ", strip=True)).strip())
        )
        return ExtractedContent(
            body="\n".join(self.lines),
            headings=headings,
            code_blocks=tuple(self.code_blocks),
        )


def extract_main_content(soup: BeautifulSoup | Tag) -> ExtractedContent:
    """Return cleaned body text, headings and code blocks without changing soup."""
    if not isinstance(soup, Tag):
        raise TypeError("soup must be a BeautifulSoup or Tag instance")

    candidates = (
        soup.find("main"),
        soup.find(attrs={"role": "main"}),
        soup.find("article"),
        soup.body if isinstance(soup, BeautifulSoup) else None,
        soup,
    )
    for candidate in candidates:
        if not isinstance(candidate, Tag):
            continue
        working = deepcopy(candidate)
        for tag in list(working.find_all(True)):
            if tag.parent is not None and _is_noise(tag):
                tag.decompose()
        if _is_noise(working):
            continue
        extracted = _TextCollector().result(working)
        if extracted.body:
            return extracted

    return ExtractedContent(body="", headings=(), code_blocks=())
