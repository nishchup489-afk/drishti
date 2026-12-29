"""Fill the `change` table: which new versions of a page are real changes."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from itertools import batched

from sqlalchemy import select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from crawler.page_diff import compare_versions
from crawler.page_noise import NOISE_RULES_VERSION
from db.models.crawl_attempt import CrawlAttempt
from db.models.crawler_frontier import CrawlTarget
from db.models.document_version import DocumentVersion
from db.models.documents import Document
from db.models.version_change import VersionChange

logger = logging.getLogger(__name__)

# Pairs in one search, and pairs in one read with their texts and in one transaction
_KEYS = 1_000
_PAIRS = 10

_older = aliased(DocumentVersion)


async def record_changes(
    session_factory: async_sessionmaker[AsyncSession], *, shard_count: int = 1, shard_index: int = 0,
) -> int:
    """Record every pair of neighbouring versions that has no row of the current rules yet.

    Returns the number of saved rows. It can be stopped at any time, and several can run at
    once: the next call finds what is missing. With shards, a call handles only the documents
    whose ID divided by shard_count leaves shard_index.

    No transaction is open during a comparison. It never waits for a crawler or an indexer:
    a pair whose page or crawl target is locked is left to the next call.
    """
    saved = 0
    last = (0, 0)
    while keys := await _missing(session_factory, last, shard_count, shard_index):
        for part in batched(keys, _PAIRS):
            rows = []
            for old, new, target_id in await _read(session_factory, part):
                try:
                    rows.append(await asyncio.to_thread(_row, old, new, target_id))
                except Exception:
                    # One bad page must not stop the others.
                    logger.exception("Could not compare document=%s version=%s", new.document_id, new.version_no)
            if rows:
                saved += await _save(session_factory, rows)
        last = keys[-1]
    return saved


async def _missing(
    session_factory: async_sessionmaker[AsyncSession], last: tuple[int, int], shard_count: int, shard_index: int,
) -> Sequence[tuple[int, int]]:
    """Find the next pairs to record, as document ID and number of the newer version."""
    key = tuple_(DocumentVersion.document_id, DocumentVersion.version_no)
    # Rows of newer rules stay, so an old program next to a new one undoes nothing.
    recorded = select(VersionChange.document_id).where(
        VersionChange.document_id == DocumentVersion.document_id, VersionChange.to_version == DocumentVersion.version_no,
        VersionChange.rules_version >= NOISE_RULES_VERSION)
    query = (select(DocumentVersion.document_id, DocumentVersion.version_no)
             .where(DocumentVersion.version_no > 1, key > last, ~recorded.exists())
             .order_by(DocumentVersion.document_id, DocumentVersion.version_no).limit(_KEYS))
    if shard_count > 1:
        query = query.where(DocumentVersion.document_id % shard_count == shard_index)
    async with session_factory() as session:
        return [(document_id, number) for document_id, number in await session.execute(query)]


async def _read(
    session_factory: async_sessionmaker[AsyncSession], keys: Sequence[tuple[int, int]],
) -> Sequence[tuple[DocumentVersion, DocumentVersion, int | None]]:
    async with session_factory() as session:
        rows = await session.execute(
            select(_older, DocumentVersion, CrawlAttempt.crawl_target_id)
            .join(_older, (_older.document_id == DocumentVersion.document_id)
                  & (_older.version_no == DocumentVersion.version_no - 1))
            .outerjoin(CrawlAttempt, CrawlAttempt.id == DocumentVersion.crawl_attempt_id)
            .where(tuple_(DocumentVersion.document_id, DocumentVersion.version_no).in_(keys)))
        return [(old, new, target_id) for old, new, target_id in rows]


def _row(old: DocumentVersion, new: DocumentVersion, target_id: int | None) -> dict:
    comparison = compare_versions(old, new, show_all=False)
    real = [change for change in comparison.changes if not change.noise]
    if new.replayed:
        kind = "parser"
    elif not real:
        kind = "small"
    else:
        # A note says that another or an unknown parser made one of the texts.
        kind = "unsure" if comparison.note else "real"
    return dict(
        document_id=new.document_id, from_version=old.version_no, to_version=new.version_no,
        detected_at=new.fetched_at, crawl_target_id=target_id, kind=kind,
        lines_added=sum(len(change.added) for change in real),
        lines_removed=sum(len(change.removed) for change in real),
        noise=list(dict.fromkeys(name for change in comparison.changes for name in change.noise)),
        rules_version=NOISE_RULES_VERSION)


async def _save(session_factory: async_sessionmaker[AsyncSession], rows: list[dict]) -> int:
    """Save the rows whose page and target nobody else has locked or deleted."""
    async with session_factory() as session, session.begin():
        # The new rows refer to these. PostgreSQL would wait for a locked one, and a crawler
        # that holds it may be waiting for another of ours.
        pages, targets = [set(await session.scalars(
            select(model.id).where(model.id.in_({row[column] for row in rows} - {None}))
            .with_for_update(read=True, key_share=True, skip_locked=True)))
            for model, column in ((Document, "document_id"), (CrawlTarget, "crawl_target_id"))]
        rows = sorted((row for row in rows if row["document_id"] in pages
                       and (row["crawl_target_id"] is None or row["crawl_target_id"] in targets)),
                      key=lambda row: (row["document_id"], row["to_version"]))
        if not rows:
            return 0
        statement = insert(VersionChange).values(rows)
        # Another recorder may have been faster. Only a row of older rules is replaced.
        results = await session.execute(statement.on_conflict_do_update(
            index_elements=[VersionChange.document_id, VersionChange.to_version],
            set_={name: statement.excluded[name] for name in ("kind", "lines_added", "lines_removed", "noise", "rules_version")},
            where=VersionChange.rules_version < statement.excluded.rules_version,
        ).returning(VersionChange.to_version))
        return len(results.all())
