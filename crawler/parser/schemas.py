
"""Data structures for Developer's Eye content parsers.

These schemas represent extracted content before normalization,
classification, deduplication, and database persistence.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from crawler.records import ParsedDocument as ParsedDocument


@dataclass(slots=True)
class DiscoveredLink:
    """A hyperlink extracted from an HTML page, feed, or API."""

    url: str
    anchor_text: str = ""
    rel: tuple[str, ...] = ()
    nofollow: bool = False
    kind: Literal["page", "sitemap", "rss", "api"] = "page"


@dataclass(slots=True)
class ParseResult:
    """Complete result of parsing one fetched resource."""

    source_url: str
    content_type: str

    documents: tuple[ParsedDocument, ...] = ()
    discovered_links: tuple[DiscoveredLink, ...] = ()
