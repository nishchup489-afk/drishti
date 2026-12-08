"""Crawl priority for discovered links and the inlink boost on enqueue.

The offline tests need nothing. The database tests need TEST_DATABASE_URL: a
migrated, dedicated PostgreSQL database with "test" in its name; without it
they skip. They commit their own rows and delete them afterwards.
"""
import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import delete, insert, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from db.models.crawler_frontier import CrawlTarget
from db.models.source import Source
from db.schemas.crawler_frontier import CrawlTargetCreate
from crawler.frontier.repository import INLINK_PRIORITY_BOOST, enqueue_targets
from crawler.frontier.scope import CrawlScope
from crawler.parser.schemas import DiscoveredLink, ParseResult
from crawler.worker.jobs.utility import _create_discovered_targets


def discover(*links, target_kind="page"):
    parsed = ParseResult(source_url="https://example.com/docs", content_type="text/html", documents=(),
                         discovered_links=tuple(links))
    return _create_discovered_targets(parsed, target_id=7, source_id=1, allowed_hosts=("example.com",),
                                      max_links=100, parent_depth=1, scope=CrawlScope(max_depth=5),
                                      target_kind=target_kind)


# ---------------------------------------------------------------- offline

def test_discovered_links_get_calculated_priority_not_the_default():
    targets = discover(
        DiscoveredLink(url="https://example.com/docs/api/os"),
        DiscoveredLink(url="https://example.com/docs/tutorial/intro"),
        DiscoveredLink(url="https://example.com/docs/whatsnew"),
        DiscoveredLink(url="https://example.com/sitemap.xml", kind="sitemap"),
        DiscoveredLink(url="https://example.com/feed.xml", kind="rss"),
    )
    assert [(t.normalized_url.rsplit("/", 1)[-1], t.priority) for t in targets] == [
        ("os", 80), ("intro", 70), ("whatsnew", 50), ("sitemap.xml", 90), ("feed.xml", 60)]
    assert all(t.priority > 0 for t in targets)


def test_sitemap_listed_pages_are_ranked_by_path_not_as_seeds():
    # A sitemap's pages restart at depth 0, but they are not source seeds.
    pages = discover(DiscoveredLink(url="https://example.com/docs/a"),
                     DiscoveredLink(url="https://example.com/docs/reference/b"), target_kind="sitemap")
    assert [(t.depth, t.priority) for t in pages] == [(0, 50), (0, 80)]


def test_enqueue_upsert_only_boosts_priority_of_queued_rows():
    statements = []

    class Session:
        async def execute(self, statement):
            statements.append(statement)
            if str(statement).startswith("INSERT"):
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [True]))
        async def scalar(self, statement):
            return {} if "source.config" in str(statement) else 0
        async def scalars(self, statement):
            return SimpleNamespace(all=lambda: [])

    target = CrawlTargetCreate(source_id=1, fetch_url="https://example.com/a",
                               normalized_url="https://example.com/a", priority=50)
    assert asyncio.run(enqueue_targets(Session(), [target])) == 1
    upsert = statements[-1]
    sql = " ".join(str(upsert.compile(dialect=postgresql.dialect())).split())
    assert "ON CONFLICT (source_id, normalized_url) DO UPDATE SET priority = (crawl_target.priority + %(priority_1)s" in sql
    # Nothing but priority is set, so state, schedule and lease cannot change.
    set_clause, where_clause = sql.split("DO UPDATE SET", 1)[1].split("WHERE", 1)
    assert set_clause.count("=") == 1
    assert "crawl_target.state = %(state_1)s" in where_clause
    assert "AND crawl_target.id IS DISTINCT FROM excluded.discovered_from_id" in where_clause
    assert "RETURNING crawl_target.xmax = 0" in sql
    params = upsert.compile(dialect=postgresql.dialect()).params
    assert params["priority_1"] == INLINK_PRIORITY_BOOST and params["state_1"] == "queued"
    assert len([s for s in statements if str(s).startswith("INSERT")]) == 1


def test_known_urls_reach_the_upsert_even_when_the_source_is_full():
    inserted = []

    class Session:
        async def execute(self, statement):
            if str(statement).startswith("INSERT"):
                inserted.extend(v for k, v in statement.compile().params.items() if k.startswith("normalized_url"))
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [False]))
        async def scalar(self, statement):
            return {"max_pages": 10} if "source.config" in str(statement) else 10
        async def scalars(self, statement):
            return SimpleNamespace(all=lambda: ["https://example.com/known"])

    targets = [CrawlTargetCreate(source_id=1, fetch_url=u, normalized_url=u)
               for u in ("https://example.com/known", "https://example.com/new")]
    assert asyncio.run(enqueue_targets(Session(), targets, max_pages=10)) == 0
    assert inserted == ["https://example.com/known"]


# ---------------------------------------------------------------- database

@asynccontextmanager
async def database():
    raw = os.environ.get("TEST_DATABASE_URL")
    if not raw:
        pytest.skip("Set TEST_DATABASE_URL to a migrated, dedicated PostgreSQL test database")
    url = make_url(raw)
    if url.drivername != "postgresql+asyncpg" or not url.database or "test" not in url.database.lower():
        pytest.fail("TEST_DATABASE_URL must be PostgreSQL+asyncpg with test in the database name")
    engine = create_async_engine(raw, connect_args={
        "timeout": 5, "command_timeout": 15, "server_settings": {"lock_timeout": "5000"}})
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tag = uuid4().hex
    source_id = None
    try:
        async with factory() as session, session.begin():
            source_id = await session.scalar(insert(Source).values(
                slug=f"priority-{tag}", name="Crawl priority test", kind="website",
                base_url=f"https://{tag}.example.com/", allowed_hosts=[f"{tag}.example.com"],
                crawl_interval_seconds=3600, is_enabled=True, config={},
            ).returning(Source.id))
        yield factory, source_id, f"https://{tag}.example.com"
    finally:
        async with factory() as session, session.begin():
            if source_id is not None:
                await session.execute(delete(CrawlTarget).where(CrawlTarget.source_id == source_id))
                await session.execute(delete(Source).where(Source.id == source_id))
        await engine.dispose()


async def add_target(factory, source_id, url, **values):
    async with factory() as session, session.begin():
        return await session.scalar(insert(CrawlTarget).values(
            source_id=source_id, fetch_url=url, normalized_url=url, **values).returning(CrawlTarget.id))


async def row(factory, target_id):
    async with factory() as session:
        return await session.get(CrawlTarget, target_id)


def test_discovered_url_is_stored_with_calculated_priority():
    async def run():
        async with database() as (factory, source_id, base):
            parent = await add_target(factory, source_id, f"{base}/docs")
            parsed = ParseResult(source_url=f"{base}/docs", content_type="text/html", documents=(),
                                 discovered_links=(DiscoveredLink(url=f"{base}/docs/reference/a"),))
            targets = _create_discovered_targets(parsed, target_id=parent, source_id=source_id,
                                                 allowed_hosts=(base.split("//")[1],), max_links=10)
            async with factory() as session, session.begin():
                assert await enqueue_targets(session, targets) == 1
            async with factory() as session:
                stored = await session.scalar(select(CrawlTarget.priority).where(
                    CrawlTarget.normalized_url == f"{base}/docs/reference/a"))
            assert stored == 80
    asyncio.run(run())


def test_repeat_discovery_raises_queued_priority_by_k_and_changes_nothing_else():
    async def run():
        async with database() as (factory, source_id, base):
            parent = await add_target(factory, source_id, f"{base}/parent")
            later = datetime.now(timezone.utc) + timedelta(days=1)
            known = await add_target(factory, source_id, f"{base}/known", priority=50,
                                     next_fetch_at=later, failure_count=2)
            before = await row(factory, known)
            again = CrawlTargetCreate(source_id=source_id, fetch_url=f"{base}/known",
                                      normalized_url=f"{base}/known", priority=50, depth=9,
                                      discovered_from_id=parent)
            for expected in (50 + INLINK_PRIORITY_BOOST, 50 + 2 * INLINK_PRIORITY_BOOST):
                async with factory() as session, session.begin():
                    assert await enqueue_targets(session, [again]) == 0
                after = await row(factory, known)
                assert after.priority == expected
            assert (after.state, after.next_fetch_at, after.failure_count, after.depth, after.lease_until,
                    after.discovered_from_id) == (
                    "queued", before.next_fetch_at, 2, before.depth, None, None)
    asyncio.run(run())


@pytest.mark.parametrize("state", ["leased", "blocked", "disabled"])
def test_boost_leaves_leased_and_finished_targets_alone(state):
    async def run():
        async with database() as (factory, source_id, base):
            parent = await add_target(factory, source_id, f"{base}/parent")
            lease = datetime.now(timezone.utc) + timedelta(minutes=5) if state == "leased" else None
            target = await add_target(factory, source_id, f"{base}/t", priority=50, state=state, lease_until=lease)
            before = await row(factory, target)
            async with factory() as session, session.begin():
                assert await enqueue_targets(session, [CrawlTargetCreate(
                    source_id=source_id, fetch_url=f"{base}/t", normalized_url=f"{base}/t",
                    discovered_from_id=parent)]) == 0
            after = await row(factory, target)
            assert (after.priority, after.state, after.lease_until, after.next_fetch_at) == (
                50, state, before.lease_until, before.next_fetch_at)
    asyncio.run(run())


def test_page_linking_to_itself_does_not_boost_itself():
    async def run():
        async with database() as (factory, source_id, base):
            page = await add_target(factory, source_id, f"{base}/self", priority=50)
            async with factory() as session, session.begin():
                await enqueue_targets(session, [CrawlTargetCreate(
                    source_id=source_id, fetch_url=f"{base}/self", normalized_url=f"{base}/self",
                    discovered_from_id=page)])
            assert (await row(factory, page)).priority == 50
    asyncio.run(run())
