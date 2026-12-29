"""Find the saved versions of a page for `drishti versions` and `drishti diff`."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import case, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from crawler.raw_show import utc_text
from db.models.crawl_attempt import CrawlAttempt
from db.models.crawler_frontier import CrawlTarget
from db.models.document_version import DocumentVersion
from db.models.documents import Document
from db.models.source import Source


class NoVersions(Exception):
    """Drishti holds no text of a page with this URL."""


class NoPair(Exception):
    """The page has no two versions with the chosen numbers."""


@dataclass(frozen=True, slots=True)
class PageVersion:
    """One row of the list."""

    number: int
    fetched_at: datetime
    title: str
    # What became of the original response: "stored", "deleted", "not stored" or "unknown"
    original: str
    # Whether a replay made this text from the original of the version before
    replayed: bool


async def find_document(session: AsyncSession, normalized_url: str) -> tuple[int, str]:
    """Return the ID and the canonical URL of a page. Raises NoVersions.

    The page is the document with this URL. If there is none, it is the document that
    the newest visit to this URL brought, because a page can name another canonical URL.
    """
    document = (await session.execute(
        select(Document.id, Document.canonical_url).where(Document.canonical_url == normalized_url)
    )).one_or_none()
    if document is None:
        document = (await session.execute(_visited_document(normalized_url))).one_or_none()
    if document is None:
        # The unique index on targets starts with the source, so go through the sources.
        targets, visited = (await session.execute(
            select(func.count(CrawlTarget.id), func.count(CrawlTarget.last_fetched_at))
            .select_from(Source).join(CrawlTarget, CrawlTarget.source_id == Source.id)
            .where(CrawlTarget.normalized_url == normalized_url)
        )).one()
        if not targets:
            raise NoVersions(f"Drishti does not know this URL: {normalized_url}")
        if not visited:
            raise NoVersions(f"This URL is queued but no page was downloaded yet: {normalized_url}")
        raise NoVersions(f"Drishti visited this URL but stored no page text for it: {normalized_url}")
    return document.id, document.canonical_url


async def find_versions(session: AsyncSession, normalized_url: str) -> tuple[str, list[PageVersion]]:
    """Return the canonical URL of a page and its versions, oldest first. Raises NoVersions."""
    document_id, canonical_url = await find_document(session, normalized_url)
    original = aliased(CrawlAttempt)
    # The body is in the visit's own record or, if the visit found the same bytes as
    # before, in the original that its record refers to. Only a cleanup clears a
    # pointer and leaves the digest.
    body = case((CrawlAttempt.warc_refers_to_id.is_(None), CrawlAttempt.warc_file), else_=original.warc_file)
    state = case(
        (DocumentVersion.crawl_attempt_id.is_(None), literal("unknown")),
        (CrawlAttempt.payload_digest.is_(None), literal("not stored")),
        (body.is_(None), literal("deleted")),
        else_=literal("stored"),
    )
    versions = [PageVersion(*row) for row in await session.execute(
        select(DocumentVersion.version_no, DocumentVersion.fetched_at, DocumentVersion.title, state,
               DocumentVersion.replayed)
        .outerjoin(CrawlAttempt, CrawlAttempt.id == DocumentVersion.crawl_attempt_id)
        .outerjoin(original, original.id == CrawlAttempt.warc_refers_to_id)
        .where(DocumentVersion.document_id == document_id)
        .order_by(DocumentVersion.version_no))]
    if not versions:
        raise NoVersions(f"This page has no saved version yet: {canonical_url}")
    return canonical_url, versions


async def find_pair(session: AsyncSession, normalized_url: str, from_number: int | None = None,
                    to_number: int | None = None) -> tuple[str, DocumentVersion, DocumentVersion]:
    """Return the canonical URL of a page and two of its versions, the older one first.

    Without to_number, the second one is the newest. Without from_number, the first one is
    the version before the second. Raises NoVersions, or NoPair if the numbers do not fit.
    """
    document_id, canonical_url = await find_document(session, normalized_url)
    newest = await session.scalar(
        select(func.max(DocumentVersion.version_no)).where(DocumentVersion.document_id == document_id))
    if newest is None:
        raise NoVersions(f"This page has no saved version yet: {canonical_url}")
    # The numbers have no gaps.
    existing = "only version 1" if newest == 1 else f"versions 1 to {newest}"
    for number in (from_number, to_number):
        if number is not None and not 1 <= number <= newest:
            raise NoPair(f"Version {number} does not exist. This page has {existing}")
    if newest == 1:
        raise NoPair("This page has only one saved version, so there is nothing to compare yet")
    second = newest if to_number is None else to_number
    first = second - 1 if from_number is None else from_number
    if first == 0:
        raise NoPair(f"No version comes before version 1. This page has {existing}")
    if first == second:
        raise NoPair(f"Both sides are version {first}. Choose two different ones. This page has {existing}")
    older, newer = await session.scalars(
        select(DocumentVersion)
        .where(DocumentVersion.document_id == document_id, DocumentVersion.version_no.in_((first, second)))
        .order_by(DocumentVersion.version_no))
    return canonical_url, older, newer


def _visited_document(normalized_url: str):
    # A visit that found the page unchanged on the server names no documents.
    # A feed or an API answer brings many documents, and none of them is its own.
    visited = (
        select(CrawlAttempt.telemetry["documents"][0]["id"].as_integer())
        .join(CrawlTarget, CrawlTarget.id == CrawlAttempt.crawl_target_id)
        .join(Source, Source.id == CrawlTarget.source_id)
        .where(CrawlTarget.normalized_url == normalized_url, CrawlTarget.kind == "page",
               CrawlAttempt.telemetry["documents"][0]["id"].is_not(None))
        .order_by(CrawlAttempt.started_at.desc(), CrawlAttempt.id.desc())
        .limit(1).scalar_subquery()
    )
    return select(Document.id, Document.canonical_url).where(Document.id == visited)


def version_lines(canonical_url: str, versions: Sequence[PageVersion]) -> str:
    """Write the list as text. The dates can be passed to `drishti raw show --at`."""
    rows = [("Version", "Date (UTC)", "Original", "Title")]
    rows += [(f"{v.number}{' (replay)' if v.replayed else ''}", utc_text(v.fetched_at), v.original,
              " ".join(v.title.split())) for v in versions]
    widths = [max(len(row[column]) for row in rows) for column in range(3)]
    lines = ["  ".join([*(cell.ljust(width) for cell, width in zip(row, widths)), row[3]]) for row in rows]
    return "\n".join([f"URL: {canonical_url}", "", *lines])
