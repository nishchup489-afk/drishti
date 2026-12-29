"""Persist processed documents using a PostgreSQL upsert.

A document is uniquely identified by canonical_url. The Worker supplies a
verified source/target and owns the transaction; this module only writes SQL.
A batch of documents is written with one multi-row upsert (ADR-0056).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import ARRAY, BigInteger, Boolean, DateTime, Integer, Text, and_, bindparam, case, cast, column, func, literal, or_, select, text, true, update, values
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from db.models.document_version import DocumentVersion
from db.models.documents import Document
from crawler.processing import EXTRACTOR_VERSION, ProcessedDocument
from crawler.records import Version

# Feed entries and API records describe a page; they are not the page.
STRUCTURED_FORMATS = ("rss", "atom", "json_api")


def is_structured_record(metadata: Mapping) -> bool:
    return metadata.get("ingestion_format") in STRUCTURED_FORMATS


def page_owned():
    """SQL test for a row whose content came from fetching the page itself."""
    stored = Document.metadata_["ingestion_format"].astext
    return or_(stored.is_(None), stored.not_in(STRUCTURED_FORMATS))


def _structured_may_replace(incoming_body, origin):
    """A structured record replaces only another structured record, and never a
    removed page. Another feed must bring at least as much text."""
    stored_origin = func.coalesce(
        Document.metadata_["feed_url"].astext,
        Document.metadata_["api_url"].astext,
    )
    return and_(
        Document.is_available.is_(True),
        ~page_owned(),
        or_(stored_origin.is_not_distinct_from(origin),
            func.length(incoming_body) >= func.length(Document.body)),
    )


def _page_may_replace(incoming_body, source_id):
    """The same page producer may edit; a new producer must not lose content."""
    content_source = func.coalesce(
        Document.metadata_["content_source_id"].astext,
        cast(Document.source_id, Text),
    )
    return or_(
        and_(page_owned(), content_source == source_id),
        func.length(incoming_body) >= func.length(func.coalesce(Document.body, "")),
    )


@dataclass(frozen=True, slots=True)
class DocumentWriteResult:
    document_id: int
    content_selected: bool
    content_changed: bool


def _checked(document, source_id: int, crawl_target_id: int) -> Version:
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
    return document


async def lock_documents(session: AsyncSession, documents: Sequence[ProcessedDocument]) -> None:
    """Wait until no other transaction writes these pages or the same content, and keep others out.

    Every writer takes the locks in the same order, all in one round trip. They end with
    the transaction.
    """
    keys = sorted({key for document in documents for key in
                   ("canonical:" + document.canonical_url, "content:" + document.content_hash)})
    ordered = values(column("key", Text), column("position", Integer), name="lock_keys").data(
        [(key, position) for position, key in enumerate(keys)])
    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(ordered.c.key, 0)))
        .select_from(ordered).order_by(ordered.c.position))


def _content(document: Version) -> dict:
    """The columns that come from the page itself, and not from who acquired it or when."""
    return dict(
        document_type=document.document_type,
        title=document.title,
        description=document.description,
        body=document.body,
        author=document.author,
        content_hash=document.content_hash,
        published_at=document.published_at,
        # Preserve structured developer content in JSONB metadata.
        metadata_={
            **document.metadata_dict(),
            "headings": list(document.headings),
            "code_blocks": list(document.code_blocks),
            "tags": list(document.tags),
        },
    )


def _row(document: Version, source_id: int, crawl_target_id: int) -> dict:
    content = _content(document)
    metadata = {
        **content["metadata_"],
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
    return content | dict(
        source_id=source_id,
        last_crawl_target_id=crawl_target_id,
        canonical_url=document.canonical_url,
        metadata_=metadata,
        last_seen_at=observed_at,
        is_available=True,
        updated_at=observed_at,
    )


def _merged_provenance(incoming_provenance):
    """Existing provenance (or a legacy entry built from the row) plus this one."""
    # Upgrade legacy rows lazily and merge atomically inside the conflict lock.
    # One entry per acquisition target records its latest observation; attempts
    # remain the history of individual fetches.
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
    return func.coalesce(Document.metadata_["acquisition_provenance"], legacy).op("||")(incoming_provenance)


def _content_metadata(value):
    """Metadata of the content itself, without who acquired it."""
    return value.op("-")("acquisition_provenance").op("-")("content_source_id")


def _upsert(rows: list[dict]):
    """One multi-row INSERT ... ON CONFLICT for documents with distinct URLs.

    Each row's replacement rule reads that row's own incoming metadata, so
    pages, feed entries and API records can share one statement.
    """
    statement = insert(Document).values(rows)
    incoming = statement.excluded
    incoming_metadata = incoming["metadata"]
    provenance = _merged_provenance(incoming_metadata["acquisition_provenance"])
    merged_metadata = incoming_metadata.op("||")(
        func.jsonb_build_object("acquisition_provenance", provenance)
    )

    # Compare actual persisted fields, not just the hash: author/metadata/date
    # can change even when the text hash stays identical. Sighting-only
    # changes do not invalidate index freshness.
    changed = or_(
        Document.content_hash.is_distinct_from(incoming.content_hash),
        Document.document_type.is_distinct_from(incoming.document_type),
        Document.title.is_distinct_from(incoming.title),
        Document.description.is_distinct_from(incoming.description),
        Document.body.is_distinct_from(incoming.body),
        Document.author.is_distinct_from(incoming.author),
        Document.published_at.is_distinct_from(incoming.published_at),
        _content_metadata(Document.metadata_).is_distinct_from(_content_metadata(incoming_metadata)),
    )

    # A content write sets both timestamps to the same value. An unchanged
    # observation leaves updated_at strictly earlier, even within one microsecond.
    update_observed_at = func.greatest(
        incoming.last_seen_at,
        Document.last_seen_at,
        Document.updated_at + text("interval '1 microsecond'"),
    )
    structured = incoming_metadata["ingestion_format"].astext.in_(STRUCTURED_FORMATS)
    origin = func.coalesce(
        func.nullif(incoming_metadata["feed_url"].astext, ""),
        func.nullif(incoming_metadata["api_url"].astext, ""),
    )
    may_replace = case(
        (structured, _structured_may_replace(incoming.body, origin)),
        else_=_page_may_replace(incoming.body, incoming_metadata["content_source_id"].astext),
    )
    return (
        statement.on_conflict_do_update(
            index_elements=[Document.canonical_url],
            where=may_replace,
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
        .returning(Document.id, Document.canonical_url,
                   (Document.updated_at == Document.last_seen_at).label("content_changed"))
    )


def _record_kept(rows: list[dict]):
    """Record provenance and a sighting on rows whose content was kept, in one UPDATE."""
    kept = values(column("canonical_url", Text), column("provenance", JSONB), name="kept").data([
        (row["canonical_url"], row["metadata_"]["acquisition_provenance"]) for row in rows
    ])
    # Removed pages stay as they were last seen.
    return (
        update(Document)
        .where(Document.canonical_url == kept.c.canonical_url)
        .values(
            metadata_=Document.metadata_.op("||")(
                func.jsonb_build_object("acquisition_provenance", _merged_provenance(kept.c.provenance))),
            last_seen_at=case(
                (Document.is_available.is_(True), func.clock_timestamp()),
                else_=Document.last_seen_at,
            ),
        )
        .returning(Document.id, Document.canonical_url)
    )


def _add_versions():
    """Copy each document that has a new text into document_version.

    Run it after the upsert, as a statement of its own. The upsert holds the row
    locks until commit, and a new statement sees what earlier writers committed, so
    two writers never get the same number. A document whose newest version has the
    same hash is skipped: only its author, a date or other metadata changed.
    """
    written = func.unnest(
        bindparam("document_ids", type_=ARRAY(BigInteger)),
        bindparam("fetch_times", type_=ARRAY(DateTime(timezone=True))),
    ).table_valued(column("document_id", BigInteger), column("fetched_at", DateTime(timezone=True)),
                   name="written").render_derived()
    newest = (select(DocumentVersion.version_no, DocumentVersion.content_hash)
              .where(DocumentVersion.document_id == Document.id)
              .order_by(DocumentVersion.version_no.desc()).limit(1).lateral("newest"))
    # The plain table, because a session treats the parameters of a mapped insert as rows.
    return insert(DocumentVersion.metadata.tables["document_version"]).from_select(
        ["document_id", "version_no", "fetched_at", "content_hash", "title", "description", "body",
         "metadata", "extractor_version", "crawl_attempt_id", "replayed"],
        select(Document.id, func.coalesce(newest.c.version_no, 0) + 1, written.c.fetched_at,
               Document.content_hash, Document.title, Document.description, Document.body,
               _content_metadata(Document.metadata_), literal(EXTRACTOR_VERSION),
               bindparam("attempt_id", type_=BigInteger), bindparam("replayed", type_=Boolean))
        .select_from(written)
        .join(Document, Document.id == written.c.document_id)
        .outerjoin(newest, true())
        .where(newest.c.content_hash.is_distinct_from(Document.content_hash)),
    )


# Built once, because building it for every page takes longer than running it.
_ADD_VERSIONS = _add_versions()


async def store_documents(
    session: AsyncSession,
    documents: Sequence[Version | ProcessedDocument],
    *,
    source_id: int,
    crawl_target_id: int,
    crawl_attempt_id: int | None = None,
) -> list[DocumentWriteResult]:
    """Insert new documents, or refresh existing ones with the same URL.

    Results are in input order. One upsert, plus one UPDATE if any content was
    kept, writes every document with a distinct URL. A URL repeated in the batch
    is written in a later round, so it sees the earlier write as before. A round
    that changed something takes one more statement, which saves the new versions.
    crawl_attempt_id is the visit that brought these documents, if known.

    - last_seen_at is refreshed on every successful observation.
    - updated_at changes only if stored document data actually changed.
    - source_id retains first acquisition ownership. content_source_id identifies
      the current content producer; acquisition_provenance retains each observed
      source/target's latest format, origin, and hash, even when content is kept.
    """
    checked = [_checked(document, source_id, crawl_target_id) for document in documents]
    results: list[DocumentWriteResult | None] = [None] * len(checked)
    remaining = list(range(len(checked)))
    while remaining:
        seen: set[str] = set()
        current, later = [], []
        for index in remaining:
            url = checked[index].canonical_url
            (later if url in seen else current).append(index)
            seen.add(url)
        remaining = later

        rows = {checked[index].canonical_url: _row(checked[index], source_id, crawl_target_id)
                for index in current}
        written = {row.canonical_url: row for row in await session.execute(_upsert(list(rows.values())))}
        changed = [(written[url].id, checked[index].fetched_at) for index in current
                   if (url := checked[index].canonical_url) in written and written[url].content_changed]
        if changed:
            document_ids, fetch_times = zip(*changed)
            await session.execute(_ADD_VERSIONS, {
                "document_ids": document_ids, "fetch_times": fetch_times, "attempt_id": crawl_attempt_id,
                "replayed": False})
        kept_rows = [row for url, row in rows.items() if url not in written]
        kept = {}
        if kept_rows:
            kept = {row.canonical_url: row.id for row in await session.execute(_record_kept(kept_rows))}
        for index in current:
            url = checked[index].canonical_url
            if url in written:
                results[index] = DocumentWriteResult(written[url].id, True, written[url].content_changed)
            elif url in kept:
                results[index] = DocumentWriteResult(kept[url], False, False)
            else:
                raise RuntimeError("Database did not return a document ID")
    return results  # type: ignore[return-value]


async def save_replayed(
    session: AsyncSession, document: ProcessedDocument, *, fetched_at: datetime, crawl_attempt_id: int,
) -> None:
    """Give a stored page the text that today's parser reads from its original, as a new version.

    The caller holds the locks of lock_documents() and has checked that the stored text
    came from this original, which crawl_attempt_id downloaded at fetched_at.

    Nobody saw the page again. So last_seen_at, the availability and who acquired the
    page stay as they are. updated_at changes, because the text must be indexed again.
    """
    content = _content(Version.model_validate(document))
    # Both are missing in documents from before they were recorded.
    acquisition = [case((Document.metadata_.has_key(key), func.jsonb_build_object(key, Document.metadata_[key])),
                        else_=cast({}, JSONB))
                   for key in ("acquisition_provenance", "content_source_id")]
    content["metadata_"] = cast(content["metadata_"], JSONB).op("||")(acquisition[0]).op("||")(acquisition[1])
    # Not the start of the statement: an indexer may have held the row until now.
    content["updated_at"] = func.greatest(
        func.clock_timestamp(), Document.updated_at + text("interval '1 microsecond'"))
    document_id = (await session.scalars(
        update(Document).where(Document.canonical_url == document.canonical_url).values(content)
        .returning(Document.id).execution_options(synchronize_session=False))).one()
    await session.execute(_ADD_VERSIONS, {
        "document_ids": [document_id], "fetch_times": [fetched_at], "attempt_id": crawl_attempt_id, "replayed": True})


async def confirm_versions(session: AsyncSession, version_ids: Sequence[int]) -> None:
    """Record that today's parser reads the same text from the originals of these versions."""
    await session.execute(
        update(DocumentVersion).where(DocumentVersion.id.in_(version_ids))
        .values(confirmed_extractor_version=EXTRACTOR_VERSION).execution_options(synchronize_session=False))


async def store_document(
    session: AsyncSession,
    document: Version | ProcessedDocument,
    *,
    source_id: int,
    crawl_target_id: int,
) -> DocumentWriteResult:
    """Write one document; see store_documents()."""
    return (await store_documents(session, [document], source_id=source_id,
                                  crawl_target_id=crawl_target_id))[0]


async def upsert_document(session: AsyncSession, document: ProcessedDocument, *,
                          source_id: int, crawl_target_id: int) -> int:
    """Compatibility API for callers that need only the canonical document ID."""
    return (await store_document(session, document, source_id=source_id,
                                 crawl_target_id=crawl_target_id)).document_id
