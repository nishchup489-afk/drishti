"""claim_targets() takes a host's highest-priority due target, not its shallowest.

Needs TEST_DATABASE_URL: a migrated, dedicated PostgreSQL database with "test"
in its name; without it these tests skip. Each test uses its own source and
host and claims with source_id, so other rows in the database do not matter.
"""
import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import delete, insert
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from db.models.crawler_frontier import CrawlTarget
from db.models.source import Source
from db.schemas.crawler_frontier import CrawlTargetCreate
from crawler.frontier.repository import enqueue_targets
from crawler.scheduler.repository import claim_targets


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
                slug=f"claim-priority-{tag}", name="Claim priority test", kind="website",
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


async def add(factory, source_id, url, **values):
    past = datetime.now(timezone.utc) - timedelta(minutes=1)
    async with factory() as session, session.begin():
        return await session.scalar(insert(CrawlTarget).values(
            source_id=source_id, fetch_url=url, normalized_url=url, next_fetch_at=past, **values,
        ).returning(CrawlTarget.id))


async def claim_one(factory, source_id):
    async with factory() as session, session.begin():
        claimed = await claim_targets(session, limit=1, source_id=source_id, host_hold_seconds=0)
    return [t.id for t in claimed]


def test_deep_high_priority_target_is_claimed_before_shallow_low_priority_one():
    async def run():
        async with database() as (factory, source_id, base):
            shallow = await add(factory, source_id, f"{base}/shallow", depth=0, priority=50)
            deep = await add(factory, source_id, f"{base}/a/b/c/reference", depth=3, priority=80)
            assert await claim_one(factory, source_id) == [deep]
            assert await claim_one(factory, source_id) == [shallow]
    asyncio.run(run())


def test_depth_only_breaks_ties_between_equal_priorities():
    async def run():
        async with database() as (factory, source_id, base):
            deep = await add(factory, source_id, f"{base}/deep", depth=2, priority=50)
            shallow = await add(factory, source_id, f"{base}/shallow", depth=1, priority=50)
            assert await claim_one(factory, source_id) == [shallow]
            assert await claim_one(factory, source_id) == [deep]
    asyncio.run(run())


def test_an_inlink_boost_moves_a_target_ahead_in_the_claim_order():
    async def run():
        async with database() as (factory, source_id, base):
            parent = await add(factory, source_id, f"{base}/parent", state="blocked")
            first = await add(factory, source_id, f"{base}/first", depth=1, priority=50)
            linked = await add(factory, source_id, f"{base}/linked", depth=2, priority=50)
            async with factory() as session, session.begin():
                await enqueue_targets(session, [CrawlTargetCreate(
                    source_id=source_id, fetch_url=f"{base}/linked", normalized_url=f"{base}/linked",
                    discovered_from_id=parent)])
            assert await claim_one(factory, source_id) == [linked]
            assert await claim_one(factory, source_id) == [first]
    asyncio.run(run())
