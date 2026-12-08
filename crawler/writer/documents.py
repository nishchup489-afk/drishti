"""Persist processed documents using a PostgreSQL upsert.

A document is uniquely identified by canonical_url. The Worker supplies a
verified source/target and owns the transaction; this module only writes SQL.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from sqlalchemy import Text, and_, case, cast, func, or_, text, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from db.models.documents import Document
from crawler.processing import ProcessedDocument
from crawler.records import Version

# Feed entries and API records describe a page; they are not the page.
STRUCTURED_FORMATS = ("rss", "atom", "json_api")


def is_structured_record(metadata: Mapping) -> bool:
    return metadata.get("ingestion_format") in STRUCTURED_FORMATS


def page_owned():
    """SQL test for a row whose content came from fetching the page itself."""
    stored = Document.metadata_["ingestion_format"].astext
    return or_(stored.is_(None), stored.not_in(STRUCTURED_FORMATS))


def _structured_may_replace(incoming_body, origin: object):
    """A structured record replaces only another structured record, and never a
    removed page. Another feed must bring at least as much text."""
    stored_origin = func.coalesce(
        Document.metadata_["feed_url"].astext,
        Document.metadata_["api_url"].astext,
    )
    return and_(
        Document.is_available.is_(True),
        ~page_owned(),
        or_(stored_origin == origin,
            func.length(incoming_body) >= func.length(Document.body)),
    )


def _page_may_replace(incoming_body, source_id: int):
    """The same page producer may edit; a new producer must not lose content."""
    content_source = func.coalesce(
        Document.metadata_["content_source_id"].astext,
        cast(Document.source_id, Text),
    )
    return or_(
        and_(page_owned(), content_source == str(source_id)),
        func.length(incoming_body) >= func.length(func.coalesce(Document.body, "")),
    )


@dataclass(frozen=True, slots=True)
class DocumentWriteResult:
    document_id: int
    content_selected: bool
    content_changed: bool


async def store_document(
    session: AsyncSession,
    document: Version | ProcessedDocument,
    *,
    source_id: int,
    crawl_target_id: int,
) -> DocumentWriteResult:
    """Insert a new document, or refresh an existing document with the same URL.

    - last_seen_at is refreshed on every successful observation.
    - updated_at changes only if stored document data actually changed.
    - The returned ID is valid for both INSERT and UPDATE outcomes.

    source_id retains first acquisition ownership. content_source_id identifies
    the current content producer; acquisition_provenance retains each observed
    source/target's latest format, origin, and hash, even when content is kept.
    """
    if isinstance(document, ProcessedDocument):
        document = Version.model_validate(document)
    elif not isinstance(document, Version):
        raise TypeError("document must be a Version or ProcessedDocument")
    if type(source_id) is not int or source_id <= 0:
        raise ValueError("source_id must be a positive integer")
    if type(crawl_target_id) is not int or crawl_target_id <= 0:
        raise ValueError("crawl_target_id must be a positive integer")
    if not isinstance(document.canonical_url, str) or not document.canonical_url:
        raise ValueError("document.canonical_url must be nonempty")
    if not isinstance(document.title, str) or not document.title.strip():
        raise ValueError("document.title must be nonempty")
    if not isinstance(document.content_hash, str) or not document.content_hash:
        raise ValueError("document.content_hash must be nonempty")

    # Preserve structured developer content in JSONB metadata.

    metadata = {
        **document.metadata_dict(),
        "headings": list(document.headings),
        "code_blocks": list(document.code_blocks),
        "tags": list(document.tags),
        "content_source_id": source_id,
        "acquisition_provenance": {
            f"{source_id}:{crawl_target_id}": {
                "source_id": source_id,
                "crawl_target_id": crawl_target_id,
                "origin_url": document.metadata.get("feed_url") or document.metadata.get("api_url") or document.url,
                "format": document.metadata.get("ingestion_format", "html"),
                "content_hash": document.content_hash,
                "body_chars": len(document.body or ""),
            },
        },
    }

    observed_at = func.statement_timestamp()
    statement = insert(Document).values(
        source_id=source_id,
        last_crawl_target_id=crawl_target_id,
        canonical_url=document.canonical_url,
        document_type=document.document_type,
        title=document.title,
        description=document.description,
        body=document.body,
        author=document.author,
        metadata_=metadata,
        content_hash=document.content_hash,
        published_at=document.published_at,
        last_seen_at=observed_at,
        is_available=True,
        updated_at=observed_at,
    )

    incoming = statement.excluded
    # Upgrade legacy rows lazily and merge atomically inside the conflict lock.
    # One entry per acquisition target records its latest observation; attempts
    # remain the history of individual fetches. Sighting-only changes do not
    # invalidate index freshness.
    legacy = func.jsonb_build_object(
        func.concat("legacy:", Document.source_id),
        func.jsonb_build_object("source_id", Document.source_id,
                               "crawl_target_id", Document.last_crawl_target_id,
                               "origin_url", func.coalesce(Document.metadata_["feed_url"].astext,
                                                           Document.metadata_["api_url"].astext,
                                                           Document.canonical_url),
                               "format", func.coalesce(Document.metadata_["ingestion_format"].astext, "html"),
                               "content_hash", Document.content_hash),
    )
    provenance = func.coalesce(Document.metadata_["acquisition_provenance"], legacy).op("||")(
        cast(metadata["acquisition_provenance"], JSONB)
    )
    merged_metadata = incoming["metadata"].op("||")(
        func.jsonb_build_object("acquisition_provenance", provenance)
    )
    def content_metadata(value):
        return value.op("-")("acquisition_provenance").op("-")("content_source_id")

    # Compare actual persisted fields, not just the hash: author/metadata/date
    # can change even when the text hash stays identical.
    changed = or_(
        Document.content_hash.is_distinct_from(incoming.content_hash),
        Document.document_type.is_distinct_from(incoming.document_type),
        Document.title.is_distinct_from(incoming.title),
        Document.description.is_distinct_from(incoming.description),
        Document.body.is_distinct_from(incoming.body),
        Document.author.is_distinct_from(incoming.author),
        Document.published_at.is_distinct_from(incoming.published_at),
        content_metadata(Document.metadata_).is_distinct_from(content_metadata(incoming["metadata"])),
    )

    # A content write sets both timestamps to the same value. An unchanged
    # observation leaves updated_at strictly earlier, even within one microsecond.
    update_observed_at = func.greatest(
        incoming.last_seen_at,
        Document.last_seen_at,
        Document.updated_at + text("interval '1 microsecond'"),
    )
    structured = is_structured_record(document.metadata)
    statement = (
        statement.on_conflict_do_update(
            index_elements=[Document.canonical_url],
            where=_structured_may_replace(
                incoming.body,
                document.metadata.get("feed_url") or document.metadata.get("api_url"),
            ) if structured else _page_may_replace(incoming.body, source_id),
            set_={
                "last_crawl_target_id": incoming.last_crawl_target_id,
                "document_type": incoming.document_type,
                "title": incoming.title,
                "description": incoming.description,
                "body": incoming.body,
                "author": incoming.author,
                Document.metadata_: merged_metadata,
                "content_hash": incoming.content_hash,
                "published_at": incoming.published_at,
                "last_seen_at": update_observed_at,
                "is_available": True,
                "unavailable_at": None,
                "unavailable_http_status": None,
                "updated_at": case(
                    (changed, update_observed_at),
                    else_=Document.updated_at,
                ),
            },
        )
        .returning(Document.id, (Document.updated_at == Document.last_seen_at).label("content_changed"))
    )

    written = (await session.execute(statement)).one_or_none()
    if written is not None:
        return DocumentWriteResult(written.id, True, written.content_changed)

    # The conflict row was kept. Removed pages stay as they were last seen.
    saved_id = await session.scalar(
        update(Document)
        .where(Document.canonical_url == document.canonical_url)
        .values(
            metadata_=Document.metadata_.op("||")(
                func.jsonb_build_object("acquisition_provenance", provenance)),
            last_seen_at=case(
                (Document.is_available.is_(True), func.clock_timestamp()),
                else_=Document.last_seen_at,
            ),
        )
        .returning(Document.id)
    )
    if saved_id is None:
        raise RuntimeError("Database did not return a document ID")
    return DocumentWriteResult(saved_id, False, False)


async def upsert_document(session: AsyncSession, document: ProcessedDocument, *,
                          source_id: int, crawl_target_id: int) -> int:
    """Compatibility API for callers that need only the canonical document ID."""
    return (await store_document(session, document, source_id=source_id,
                                 crawl_target_id=crawl_target_id)).document_id
