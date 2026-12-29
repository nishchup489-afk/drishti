"""The migrations of document_version keep the texts that exist (PostgreSQL).

Needs TEST_DATABASE_URL. The test makes and drops its own database on that server,
because it migrates down.
"""
import asyncio
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import insert, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import defer
from sqlalchemy.pool import NullPool

from crawler.change_recorder import record_changes
from crawler.processing import ProcessedDocument
from crawler.writer.documents import store_document
from db.models import CrawlAttempt, CrawlTarget, Document, Source
from db.models.document_version import DocumentVersion
from db.models.version_change import VersionChange

BEFORE, REVISION, REPLAYED, CHANGE = "b7d2c9e41f06", "c5e8a13b7d24", "d3f6b8c02e95", "e7a4c1d90b36"
START = datetime(2026, 1, 1, tzinfo=timezone.utc)
UPDATED = START + timedelta(days=100)
LOOP_FACTORY = asyncio.SelectorEventLoop if sys.platform == "win32" else None


def day(number):
    return START + timedelta(days=number)


@pytest.fixture
def database(monkeypatch):
    """An empty database of its own. Returns a function that runs a coroutine on it."""
    raw = os.environ.get("TEST_DATABASE_URL")
    if not raw:
        pytest.skip("Set TEST_DATABASE_URL to a migrated, dedicated PostgreSQL test database")
    server = make_url(raw)
    if server.drivername != "postgresql+asyncpg" or "test" not in (server.database or "").lower():
        pytest.fail("TEST_DATABASE_URL must be PostgreSQL+asyncpg with test in the database name")
    name = f"version_migration_test_{uuid4().hex}"
    url = server.set(database=name)

    def run(operation, target=url, **options):
        async def main():
            engine = create_async_engine(target, poolclass=NullPool, **options)
            try:
                async with engine.connect() as connection, AsyncSession(connection, expire_on_commit=False) as session:
                    result = await operation(session)
                    await session.commit()
                    return result
            finally:
                await engine.dispose()

        return asyncio.run(main(), loop_factory=LOOP_FACTORY)

    run(lambda session: session.execute(text(f'CREATE DATABASE "{name}"')), server, isolation_level="AUTOCOMMIT")
    monkeypatch.setenv("DATABASE_URL", url.render_as_string(hide_password=False))
    try:
        yield run
    finally:
        run(lambda session: session.execute(text(f'DROP DATABASE "{name}"')), server, isolation_level="AUTOCOMMIT")


@pytest.fixture
def alembic():
    return Config(str(Path(__file__).resolve().parents[3] / "alembic.ini"))


# Per document: the hash changes its visits recorded, as (day, previous hash, new hash),
# and the day of the visit that brought the stored text "now", or None if that is unknown.
HISTORIES = {
    "stored once": ([(1, None, "now")], 1),
    "changed": ([(1, None, "old"), (2, "old", "now")], 2),
    "changed back": ([(1, None, "now"), (2, "now", "old"), (3, "old", "now")], 3),
    "only metadata changed later": ([(1, None, "now"), (2, "now", "now")], 1),
    "never recorded": ([], None),
    "only another text recorded": ([(1, None, "old")], None),
    "only a metadata change recorded": ([(1, "now", "now")], None),
}


async def fill(session):
    """Store all documents, and one feed visit per day that brought all changes of that day."""
    source_id = await session.scalar(insert(Source).values(
        slug="migration", name="Migration", kind="website", base_url="https://example.com/",
        allowed_hosts=["example.com"], crawl_interval_seconds=60, is_enabled=True, config={}).returning(Source.id))
    target_id = await session.scalar(insert(CrawlTarget).values(
        source_id=source_id, fetch_url="https://example.com/feed", normalized_url="https://example.com/feed",
        next_fetch_at=START).returning(CrawlTarget.id))
    ids = {}
    for name in HISTORIES:
        ids[name] = await session.scalar(insert(Document).values(
            source_id=source_id, canonical_url=f"https://example.com/{name.replace(' ', '-')}", document_type="article",
            title=name, description="About", body="Text", content_hash="now", updated_at=UPDATED,
            metadata_={"headings": ["H"], "code_blocks": ["x = 1"], "content_source_id": source_id,
                       "acquisition_provenance": {"1:1": {}}}).returning(Document.id))
    for number in (1, 2, 3):
        documents = [{"id": 0, "decision": "unchanged"}]
        for name, (changes, _) in HISTORIES.items():
            for on, previous, new in changes:
                if on == number:
                    change = {"document_id": ids[name], "content_hash": new, "kind": "updated"}
                    documents.append({"id": ids[name], "change": change | (
                        {"previous_content_hash": previous} if previous else {})})
        await session.execute(insert(CrawlAttempt).values(
            crawl_target_id=target_id, started_at=day(number), finished_at=day(number) + timedelta(minutes=1),
            outcome="success", telemetry={"fetch_finished_at": day(number).isoformat(), "documents": documents}))
    # Attempts from before telemetry existed, and one that failed.
    await session.execute(insert(CrawlAttempt).values([
        {"crawl_target_id": target_id, "outcome": outcome, "started_at": START, "finished_at": START}
        for outcome in ("success", "failed")]))


async def versions(session):
    rows = await session.execute(
        select(Document.title, DocumentVersion, CrawlAttempt.started_at)
        .join(DocumentVersion, DocumentVersion.document_id == Document.id)
        .outerjoin(CrawlAttempt, CrawlAttempt.id == DocumentVersion.crawl_attempt_id)
        # These came with a later migration.
        .options(defer(DocumentVersion.replayed), defer(DocumentVersion.confirmed_extractor_version))
        .order_by(Document.id, DocumentVersion.version_no))
    return {name: (version, started_at) for name, version, started_at in rows}


def test_existing_documents_become_version_1_and_the_migration_runs_both_ways(database, alembic):
    command.upgrade(alembic, BEFORE)
    database(fill)
    for step in ("first", "again"):
        command.upgrade(alembic, REVISION)
        copied = database(versions)
        assert list(copied) == list(HISTORIES)
        for name, (version, visited_at) in copied.items():
            origin = HISTORIES[name][1]
            assert visited_at == (origin and day(origin)), name
            assert version.fetched_at == (day(origin) if origin else UPDATED), name
            assert (version.version_no, version.content_hash, version.extractor_version) == (1, "now", None)
            assert (version.title, version.description, version.body) == (name, "About", "Text")
            assert version.metadata_ == {"headings": ["H"], "code_blocks": ["x = 1"]}
        if step == "first":
            command.downgrade(alembic, BEFORE)

    command.upgrade(alembic, "head")
    command.check(alembic)

    async def revisit(session, content_hash):
        stored = await session.scalar(select(Document).order_by(Document.id).limit(1))
        await store_document(session, ProcessedDocument(
            url=stored.canonical_url, canonical_url=stored.canonical_url, document_type="article", title="New title",
            description=None, body="Text", author=None, content_hash=content_hash,
        ), source_id=stored.source_id, crawl_target_id=await session.scalar(select(CrawlTarget.id)))
        return list(await session.scalars(select(DocumentVersion.version_no).where(
            DocumentVersion.document_id == stored.id).order_by(DocumentVersion.version_no)))

    # The crawler goes on from the copied version.
    assert database(lambda session: revisit(session, "now")) == [1]
    assert database(lambda session: revisit(session, "next")) == [1, 2]


def test_existing_versions_are_no_replays_and_the_migration_runs_both_ways(database, alembic):
    async def stored(session):
        return (await session.execute(text("SELECT * FROM document_version ORDER BY id"))).mappings().all()

    command.upgrade(alembic, BEFORE)
    database(fill)
    command.upgrade(alembic, REVISION)
    before = database(stored)
    assert len(before) == len(HISTORIES)
    for _ in range(2):
        command.upgrade(alembic, REPLAYED)
        assert database(stored) == [
            {**row, "replayed": False, "confirmed_extractor_version": None} for row in before]
        command.downgrade(alembic, REVISION)
        assert database(stored) == before


def test_changes_of_existing_versions_are_recorded_and_the_migration_runs_both_ways(database, alembic):
    async def record(session):
        await session.commit()
        saved = await record_changes(async_sessionmaker(session.bind.engine))
        rows = await session.execute(select(VersionChange.to_version, VersionChange.kind, VersionChange.detected_at))
        return saved, [tuple(row) for row in rows]

    async def add_version(session):
        document_id = await session.scalar(select(Document.id).order_by(Document.id).limit(1))
        await session.execute(insert(DocumentVersion).values(
            document_id=document_id, version_no=2, fetched_at=UPDATED, content_hash="next", title="stored once",
            body="Another text", metadata_={}, extractor_version=1))

    command.upgrade(alembic, BEFORE)
    database(fill)
    command.upgrade(alembic, REPLAYED)
    database(add_version)
    for _ in range(2):
        command.upgrade(alembic, CHANGE)
        # The copied first version has no parser version.
        assert database(record) == (1, [(2, "unsure", UPDATED)])
        assert database(record)[0] == 0
        command.downgrade(alembic, REPLAYED)


def test_migration_of_an_empty_database(database, alembic):
    command.upgrade(alembic, "head")
    assert database(versions) == {}
    command.check(alembic)
