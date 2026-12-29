"""The `change` table for pages crawled by the real job (PostgreSQL).

Needs TEST_DATABASE_URL: a migrated, dedicated database with "test" in its name.
"""
import asyncio
import os
import subprocess
import sys
from dataclasses import replace
from datetime import datetime, timezone

import pytest
import pytest_asyncio
from sqlalchemy import delete, insert, select, text, update

from config.indexer import IndexerConfig
from crawler import change_recorder
from crawler.change_recorder import record_changes
from crawler.page_diff import compare_versions
from crawler.page_noise import NOISE_RULES_VERSION
from crawler.parser import parser as page_parser
from crawler.processing import EXTRACTOR_VERSION
from crawler.replay import replay_all
from db.models.crawler_frontier import CrawlTarget
from db.models.document_version import DocumentVersion
from db.models.documents import Document
from db.models.version_change import VersionChange
from indexer.worker.runner import record_forever
from tests.http_doubles import one_hop_response
from tests.raw_site import NOT_MODIFIED, ok, page
from tests.replay_program import ROOT, add_pages

UPDATED = "last updated date"


def dated(day, words="A Python generator yields values."):
    return page(f"{words}</p><p>Updated {day} May 2026")


@pytest_asyncio.fixture
async def pages(site):
    """The site in a database without any other version."""
    async with site.factory.begin() as session:
        await session.execute(delete(DocumentVersion))
    return site


async def crawl(site, *htmls):
    for html in htmls:
        await site.crawl(ok(html))


async def many_pages(site, count):
    """Crawl count pages that each changed once."""
    first = site.url
    await add_pages(site, [ok(page("One."))] * count)
    for number in range(count):
        site.url = f"{first}-{number}" if number else first
        await crawl(site, page("Two."))
    site.url = first


async def set_versions(site, *numbers, **values):
    async with site.factory.begin() as session:
        await session.execute(update(DocumentVersion).where(DocumentVersion.version_no.in_(numbers)).values(**values))


async def changes(site):
    async with site.factory() as session:
        return list(await session.scalars(
            select(VersionChange).order_by(VersionChange.document_id, VersionChange.to_version)))


async def kinds(site):
    return [(row.to_version, row.kind, row.lines_added, row.lines_removed, row.noise) for row in await changes(site)]


async def waiting(site, count):
    """Wait until so many sessions wait for a lock of another one."""
    async with asyncio.timeout(30):
        while True:
            async with site.factory() as session:
                if await session.scalar(text(
                        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                        "AND wait_event_type = 'Lock'")) >= count:
                    return
            await asyncio.sleep(0.05)


@pytest.mark.parametrize("old, new, expected", [
    (page("One."), page("Two."), ("real", 1, 1, [])),
    (dated(3), dated(4, "Other words.</p><p>One more line."), ("real", 2, 1, [UPDATED])),
    (dated(3), dated(4), ("small", 0, 0, [UPDATED])),
    # Bold text inside a heading changes the saved heading but no line.
    (page("</p><h2>Generators</h2><p>Text."), page("</p><h2>Gen<b>erators</b></h2><p>Text."), ("small", 0, 0, [])),
])
async def test_page_that_changed(pages, old, new, expected):
    await crawl(pages, old, new)
    assert await record_changes(pages.factory) == 1
    [row] = await changes(pages)
    assert (row.kind, row.lines_added, row.lines_removed, row.noise) == expected
    async with pages.factory() as session:
        version = await session.scalar(select(DocumentVersion).where(DocumentVersion.version_no == 2))
        target_id = await session.scalar(select(CrawlTarget.id).where(CrawlTarget.fetch_url == pages.url))
    assert (row.document_id, row.from_version, row.to_version, row.detected_at, row.crawl_target_id, row.rules_version) == (
        version.document_id, 1, 2, version.fetched_at, target_id, NOISE_RULES_VERSION)


@pytest.mark.parametrize("older, newer", [(EXTRACTOR_VERSION - 1, EXTRACTOR_VERSION), (None, EXTRACTOR_VERSION),
                                          (EXTRACTOR_VERSION, None), (None, None)])
@pytest.mark.parametrize("words, kind", [("Other words.", "unsure"), ("A Python generator yields values.", "small")])
async def test_parser_that_is_not_the_same_or_not_known(pages, older, newer, words, kind):
    await crawl(pages, dated(3), dated(4, words))
    await set_versions(pages, 1, extractor_version=older)
    await set_versions(pages, 2, extractor_version=newer)
    await record_changes(pages.factory)
    assert [row.kind for row in await changes(pages)] == [kind]


@pytest.mark.parametrize("again", [ok(page("One.")), ok(page("One.", build="2")), NOT_MODIFIED, one_hop_response(404, {})],
                         ids=["same", "new markup", "304", "removed"])
async def test_first_version_and_visit_without_a_new_text(pages, again):
    await crawl(pages, page("One."))
    await pages.crawl(again)
    assert await record_changes(pages.factory) == 0 and await changes(pages) == []


async def test_page_that_goes_back_to_an_old_text(pages):
    await crawl(pages, page("One."), page("Two."), page("One."))
    assert await record_changes(pages.factory) == 2
    assert await kinds(pages) == [(2, "real", 1, 1, []), (3, "real", 1, 1, [])]


async def test_second_run_finds_only_what_is_new(pages):
    await crawl(pages, page("One."), page("Two."))
    assert [await record_changes(pages.factory) for _ in range(2)] == [1, 0]
    await crawl(pages, page("Three."))
    assert [await record_changes(pages.factory) for _ in range(2)] == [1, 0]
    assert [row.to_version for row in await changes(pages)] == [2, 3]


@pytest.mark.parametrize("record_before", [False, True])
async def test_replay_between_two_crawls(pages, monkeypatch, record_before):
    real = page_parser.extract_main_content
    with monkeypatch.context() as patch:
        patch.setattr(page_parser, "extract_main_content", lambda soup: replace(
            found := real(soup), body=f"{found.body}\n\nUpdated 3 May 2026"))
        await crawl(pages, page("One."), page("Two."))
    await set_versions(pages, 1, 2, extractor_version=EXTRACTOR_VERSION - 1)
    if record_before: await record_changes(pages.factory)
    async for _ in replay_all(pages.factory, pages.directory, cores=1, save_session=pages.factory.begin): pass
    await crawl(pages, page("Three."))
    await record_changes(pages.factory)
    # The noise rules are not used for the parser, so its line and the blank one before it count.
    assert await kinds(pages) == [(2, "real", 1, 1, []), (3, "parser", 0, 2, []), (4, "real", 1, 1, [])]


async def test_unknown_visit_has_no_target(pages):
    await crawl(pages, page("One."), page("Two."))
    await set_versions(pages, 2, crawl_attempt_id=None)
    await record_changes(pages.factory)
    assert [row.crawl_target_id for row in await changes(pages)] == [None]


async def test_new_rules_change_the_kind_and_nothing_else(pages, monkeypatch):
    await crawl(pages, dated(3), dated(4), dated(5, "Other words."))
    await record_changes(pages.factory)
    before = await changes(pages)
    monkeypatch.setattr(change_recorder, "NOISE_RULES_VERSION", NOISE_RULES_VERSION + 1)
    # The new rules know no noise.
    monkeypatch.setattr(change_recorder, "compare_versions", lambda old, new, **options: replace(
        found := compare_versions(old, new, **options), changes=[replace(change, noise=()) for change in found.changes]))
    assert [await record_changes(pages.factory) for _ in range(2)] == [2, 0]
    after = await changes(pages)
    assert [(row.kind, row.noise, row.rules_version) for row in after] == [("real", [], NOISE_RULES_VERSION + 1)] * 2
    assert [(row.to_version, row.detected_at, row.crawl_target_id) for row in after] == [
        (row.to_version, row.detected_at, row.crawl_target_id) for row in before]
    # A program with the old rules, which still runs, does not bring them back.
    monkeypatch.undo()
    assert await record_changes(pages.factory) == 0
    assert [row.kind for row in await changes(pages)] == ["real", "real"]


async def test_old_rules_that_finish_last_change_nothing(pages, monkeypatch):
    await crawl(pages, dated(3), dated(4))
    loop, real = asyncio.get_running_loop(), change_recorder.compare_versions

    async def newer():
        async with pages.factory.begin() as session:
            [document_id] = await session.scalars(select(DocumentVersion.document_id).distinct())
            await session.execute(insert(VersionChange).values(
                document_id=document_id, from_version=1, to_version=2, detected_at=datetime.now(timezone.utc), kind="real",
                lines_added=1, lines_removed=1, rules_version=NOISE_RULES_VERSION + 1))

    def compare(*arguments, **options):
        asyncio.run_coroutine_threadsafe(newer(), loop).result(30)
        return real(*arguments, **options)

    monkeypatch.setattr(change_recorder, "compare_versions", compare)
    assert await record_changes(pages.factory) == 0
    assert [(row.kind, row.rules_version) for row in await changes(pages)] == [("real", NOISE_RULES_VERSION + 1)]


@pytest.mark.parametrize("keys, pairs", [(1, 1), (2, 1), (3, 2), (1000, 10)])
async def test_small_batches_lose_nothing(pages, monkeypatch, keys, pairs):
    monkeypatch.setattr(change_recorder, "_KEYS", keys)
    monkeypatch.setattr(change_recorder, "_PAIRS", pairs)
    await many_pages(pages, 3)
    await crawl(pages, page("Three."), page("Four."))
    assert await record_changes(pages.factory) == 5
    assert sorted(row.to_version for row in await changes(pages)) == [2, 2, 2, 3, 4]


async def test_shards_share_the_documents(pages):
    await many_pages(pages, 5)
    first = await record_changes(pages.factory, shard_count=2, shard_index=0)
    assert first in (2, 3) and {row.document_id % 2 for row in await changes(pages)} == {0}
    assert await record_changes(pages.factory, shard_count=2, shard_index=1) == 5 - first


async def hold_one_row(session):
    """Save the row of the newest page without a commit. A recorder that saves it too must wait."""
    document_id = await session.scalar(select(DocumentVersion.document_id).order_by(DocumentVersion.document_id.desc()).limit(1))
    await session.execute(insert(VersionChange).values(
        document_id=document_id, from_version=1, to_version=2, detected_at=datetime.now(timezone.utc),
        kind="small", lines_added=0, lines_removed=0, rules_version=NOISE_RULES_VERSION))


async def test_two_recorders_at_the_same_time(pages, monkeypatch):
    monkeypatch.setattr(change_recorder, "_PAIRS", 3)
    await many_pages(pages, 5)
    async with pages.factory() as session:
        await hold_one_row(session)
        runs = [asyncio.create_task(record_changes(pages.factory)) for _ in range(2)]
        # Both have compared the last pages and are saving them.
        await waiting(pages, 2)
        await session.rollback()
    assert sum(await asyncio.gather(*runs)) == 5
    assert await kinds(pages) == [(2, "real", 1, 1, [])] * 5


def indexer(*options):
    environment = {**os.environ, "DATABASE_URL": os.environ["TEST_DATABASE_URL"], "PYTHONPATH": str(ROOT)}
    return subprocess.Popen([sys.executable, "-m", "indexer.worker.runner", *options], cwd=ROOT, env=environment,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


async def test_indexer_that_is_killed_in_the_middle(pages):
    await many_pages(pages, 12)
    async with pages.factory() as session:
        await hold_one_row(session)
        program = indexer("--forever")
        try:
            await waiting(pages, 1)
            # The first transaction is saved, without the pages that the indexing has just locked.
            saved = await kinds(pages)
        finally:
            program.kill()
            await asyncio.to_thread(program.wait)
        await session.rollback()
    assert 0 < len(saved) < 12
    # The rest is found without a bookmark.
    assert await record_changes(pages.factory) == 12 - len(saved)
    assert await kinds(pages) == [(2, "real", 1, 1, [])] * 12


async def test_indexer_that_runs_once(pages):
    await many_pages(pages, 2)
    program = indexer("--once")
    try:
        assert await asyncio.to_thread(program.wait, 60) == 0
    finally:
        program.kill()
    assert await kinds(pages) == [(2, "real", 1, 1, [])] * 2


async def test_indexer_goes_on_after_an_error(pages, caplog):
    await crawl(pages, page("One."), page("Two."))
    broken = True

    def factory():
        nonlocal broken
        if broken:
            broken = False
            raise OSError("connection lost")
        return pages.factory()

    factory.begin = pages.factory.begin
    task = asyncio.create_task(record_forever(factory, config=IndexerConfig(poll_seconds=0.01)))
    try:
        async with asyncio.timeout(30):
            while not await changes(pages): await asyncio.sleep(0.02)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert "RECORDING CHANGES FAILED" in caplog.text


async def test_page_that_is_deleted_during_the_comparison(pages, monkeypatch):
    await many_pages(pages, 3)
    loop, real, done = asyncio.get_running_loop(), change_recorder.compare_versions, []

    async def remove():
        async with pages.factory.begin() as session:
            await session.execute(delete(Document).where(Document.canonical_url == pages.url))

    def compare(*arguments, **options):
        if not done:
            done.append(True)
            asyncio.run_coroutine_threadsafe(remove(), loop).result(30)
        return real(*arguments, **options)

    monkeypatch.setattr(change_recorder, "compare_versions", compare)
    assert [await record_changes(pages.factory) for _ in range(2)] == [2, 0]
    assert len(await changes(pages)) == 2


@pytest.mark.parametrize("count", [1, 3])
@pytest.mark.parametrize("model", [Document, CrawlTarget])
async def test_locked_page_is_left_to_the_next_run(pages, model, count):
    await many_pages(pages, count)
    column = Document.canonical_url if model is Document else CrawlTarget.fetch_url
    async with pages.factory.begin() as session:
        await session.execute(select(model.id).where(column == pages.url).with_for_update())
        async with asyncio.timeout(10):
            assert await record_changes(pages.factory) == count - 1
    assert await record_changes(pages.factory) == 1


async def test_crawl_during_the_comparison_does_not_wait(pages, monkeypatch):
    await crawl(pages, page("One."), page("Two."))
    loop, real = asyncio.get_running_loop(), change_recorder.compare_versions

    def compare(old, new, **options):
        if new.version_no == 2:
            asyncio.run_coroutine_threadsafe(crawl(pages, page("Three.")), loop).result(30)
        return real(old, new, **options)

    monkeypatch.setattr(change_recorder, "compare_versions", compare)
    assert await record_changes(pages.factory) + await record_changes(pages.factory) == 2
    assert await kinds(pages) == [(2, "real", 1, 1, []), (3, "real", 1, 1, [])]


async def test_page_that_cannot_be_compared_does_not_stop_the_others(pages, monkeypatch, caplog):
    await many_pages(pages, 3)
    real, calls = change_recorder.compare_versions, []

    def compare(*arguments, **options):
        calls.append(arguments)
        if len(calls) == 1: raise ValueError("strange page")
        return real(*arguments, **options)

    monkeypatch.setattr(change_recorder, "compare_versions", compare)
    assert await record_changes(pages.factory) == 2 and "Could not compare document=" in caplog.text
    assert await record_changes(pages.factory) == 1


@pytest.mark.parametrize("body, new_body, expected", [
    ("\n".join(["An equal line."] * 20_000), "\n".join(["An equal line."] * 20_001), ("real", 1, 0)),
    ("\n".join(f"Line {number}." for number in range(50_000)), "\n".join(f"New {number}." for number in range(50_000)),
     ("real", 50_000, 50_000)),
    ("word " * 1_000_000, "word " * 1_000_000 + "end", ("real", 1, 1)),
], ids=["equal lines", "all lines new", "one long line"])
async def test_very_large_page(pages, body, new_body, expected):
    await crawl(pages, page("One."), page("Two."))
    await set_versions(pages, 1, body=body)
    await set_versions(pages, 2, body=new_body)
    async with asyncio.timeout(60):
        assert await record_changes(pages.factory) == 1
    [row] = await changes(pages)
    assert (row.kind, row.lines_added, row.lines_removed) == expected
