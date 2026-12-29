"""One crawled page with its WARC folder, for tests that need PostgreSQL.

The fixtures are loaded by tests/crawler/worker/conftest.py.
"""
import asyncio
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
import pytest_asyncio
import typer.testing
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from warcio.archiveiterator import ArchiveIterator

import crawler.policy_and_politeness.policy_coordinator as policy_module
from crawler import monitor
from crawler.frontier.repository import enqueue_targets
from crawler.policy_and_politeness.politeness_policy import PolitenessManager
from crawler.policy_and_politeness.robots_policy import RobotsDecision, RobotsPolicyResult
from crawler.worker.jobs.jobs import process_job
from crawler.writer.raw_pages import RawPageWriter
from db.models.crawl_attempt import CrawlAttempt
from db.models.crawler_frontier import CrawlTarget
from db.models.documents import Document
from db.models.source import Source
from db.schemas.crawler_frontier import CrawlTargetCreate, CrawlTargetRead
from tests.http_doubles import one_hop_response

HTML = {"Content-Type": "text/html", "ETag": '"1"'}
TEXT = "A Python generator yields one value at a time, so a long file needs little memory."


def page(text=TEXT, build=""):
    return f"<html><head><title>Generators</title></head><body><main><p>{text}</p></main><!--{build}--></body></html>".encode()


def ok(body=page(), headers=HTML):
    return one_hop_response(200, headers, body)


NOT_MODIFIED = one_hop_response(304, {})


class Site:
    """One page of one source. crawl() makes it due and runs the real job on it."""

    def __init__(self, factory, source_id, directory):
        self.factory, self.source_id, self.directory = factory, source_id, directory
        self.url = f"https://example.com/docs/{uuid4().hex}"
        self.writer = RawPageWriter(directory)
        self.sent = []

    async def crawl(self, *hops, writer=None):
        responses = iter(hops)
        self.sent.clear()

        class Fetcher:
            async def fetch_once(_, *, if_none_match=None, if_modified_since=None, **request):
                self.sent.append(if_none_match)
                response = next(responses)
                return await response() if callable(response) else response

        lease = datetime.now(timezone.utc) + timedelta(minutes=5)
        async with self.factory() as session, session.begin():
            target = await session.scalar(
                update(CrawlTarget).where(CrawlTarget.fetch_url == self.url)
                .values(state="leased", lease_until=lease).returning(CrawlTarget))
            target = CrawlTargetRead.model_validate(target)
        result = await process_job(
            target, session_factory=self.factory, fetcher=Fetcher(), raw_writer=writer or self.writer,
            politeness_manager=PolitenessManager(min_interval_seconds=0))
        async with self.factory() as session:
            return result, await session.get(CrawlAttempt, result.attempt_id), await session.get(CrawlTarget, target.id)

    async def set_target(self, **values):
        async with self.factory() as session, session.begin():
            await session.execute(update(CrawlTarget).where(CrawlTarget.fetch_url == self.url).values(**values))

    async def set_attempt(self, attempt, **values):
        async with self.factory() as session, session.begin():
            await session.execute(update(CrawlAttempt).where(CrawlAttempt.id == attempt.id).values(**values))

    def damage(self, attempt):
        """Change one byte of the record's checksum, and nothing else in the file."""
        with open(self.directory / attempt.warc_file, "r+b") as file:
            file.seek(attempt.warc_offset + attempt.warc_length - 6)
            byte = file.read(1)[0]
            file.seek(-1, os.SEEK_CUR)
            file.write(bytes([byte ^ 1]))

    async def documents(self):
        async with self.factory() as session:
            return await session.scalar(select(func.count(Document.id)).where(Document.source_id == self.source_id))

    async def rows(self):
        """Every row of every table."""
        async with self.factory() as session:
            tables = (await session.scalars(text(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"))).all()
            return {table: sorted((await session.scalars(text(f'SELECT to_jsonb(t)::text FROM "{table}" t'))).all())
                    for table in tables}

    def record(self, attempt):
        """Follow a stored pointer. warcio raises on a wrong digest."""
        with open(self.directory / attempt.warc_file, "rb") as file:
            file.seek(attempt.warc_offset)
            record = next(ArchiveIterator(file, check_digests="raise"))
            return record.rec_type, record.rec_headers, record.http_headers.headers, record.content_stream().read()

    def record_types(self):
        types = []
        for path in sorted(self.directory.glob("*")):
            with open(path, "rb") as file:
                types += [record.rec_type for record in ArchiveIterator(file, check_digests="raise")]
        return types


@pytest_asyncio.fixture
async def site(monkeypatch, tmp_path):
    raw = os.environ.get("TEST_DATABASE_URL")
    if not raw:
        pytest.skip("Set TEST_DATABASE_URL to a migrated, dedicated PostgreSQL test database")
    url = make_url(raw)
    if url.drivername != "postgresql+asyncpg" or "test" not in (url.database or "").lower():
        pytest.fail("TEST_DATABASE_URL must be PostgreSQL+asyncpg with test in the database name")

    async def resolve_dns(hostname):
        return ["93.184.215.14"]

    async def allow_robots(session, url, fetcher, *, user_agent):
        return RobotsPolicyResult(RobotsDecision.ALLOW, "Allowed by test policy", "https://example.com")

    monkeypatch.setattr(policy_module, "resolve_safe_destination", resolve_dns)
    monkeypatch.setattr(policy_module, "evaluate_robots_policy", allow_robots)
    engine = create_async_engine(raw)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session, session.begin():
        source = Source(slug=f"raw-{uuid4().hex}", name="Raw storage test", kind="website",
                        base_url="https://example.com/docs", allowed_hosts=["example.com"],
                        crawl_interval_seconds=60, is_enabled=True, config={})
        session.add(source)
        await session.flush()
        site = Site(factory, source.id, tmp_path / "warc")
        await enqueue_targets(session, [
            CrawlTargetCreate(source_id=source.id, fetch_url=site.url, normalized_url=site.url)])
    try:
        yield site
    finally:
        site.writer.close()
        async with factory() as session, session.begin():
            targets = select(CrawlTarget.id).where(CrawlTarget.source_id == site.source_id)
            await session.execute(delete(Document).where(Document.source_id == site.source_id))
            await session.execute(delete(CrawlAttempt).where(CrawlAttempt.crawl_target_id.in_(targets)))
            await session.execute(delete(CrawlTarget).where(CrawlTarget.source_id == site.source_id))
            await session.execute(delete(Source).where(Source.id == site.source_id))
        await engine.dispose()


@pytest_asyncio.fixture
async def raw_command(site, monkeypatch):
    """Run `drishti raw ...` on the test database and the site's WARC folder."""
    engine = create_async_engine(os.environ["TEST_DATABASE_URL"], poolclass=NullPool)
    monkeypatch.setattr(monitor, "engine", engine)
    monkeypatch.setattr(monitor, "SessionFactory", async_sessionmaker(engine, expire_on_commit=False))
    monkeypatch.setattr(monitor, "WARC_DIRECTORY", site.directory)

    async def run(*arguments):
        # The command starts its own event loop, which needs a thread of its own.
        return await asyncio.to_thread(typer.testing.CliRunner().invoke, monitor.app, ["raw", *arguments])

    return run
