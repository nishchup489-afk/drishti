"""Every text of a page is kept, and `drishti versions` lists them (PostgreSQL).

Needs TEST_DATABASE_URL: a migrated, dedicated database with "test" in its name.
"""
import asyncio
import os
import re
from datetime import datetime, timedelta, timezone

import pytest
import typer.testing
from sqlalchemy import delete, func, insert, select
from sqlalchemy.exc import DBAPIError

from crawler import monitor, raw_clean
from crawler.processing import EXTRACTOR_VERSION, ProcessedDocument
from crawler.records import Version
from crawler.worker.jobs import utility
from crawler.writer.documents import store_documents
from db.models.crawl_attempt import CrawlAttempt
from db.models.crawler_frontier import CrawlTarget
from db.models.document_version import DocumentVersion
from db.models.documents import Document
from tests.http_doubles import one_hop_response
from tests.raw_site import HTML, NOT_MODIFIED, ok, page

A, B = page("First text about Python generators."), page("Second text about Python generators.")


async def saved(site, url=None):
    """All versions of one page, oldest first."""
    async with site.factory() as session:
        return list(await session.scalars(
            select(DocumentVersion).join(Document, Document.id == DocumentVersion.document_id)
            .where(Document.canonical_url == (url or site.url)).order_by(DocumentVersion.version_no)))


def bodies(versions):
    return [(version.version_no, version.body) for version in versions]


def document(site, body, **fields):
    return ProcessedDocument(**{
        "url": site.url, "canonical_url": site.url, "document_type": "article", "title": "Title",
        "description": None, "body": body, "author": None, "content_hash": f"hash-{body}", **fields})


async def write(site, *documents, **options):
    """Store one batch in a transaction of its own."""
    async with site.factory() as session, session.begin():
        target_id = await session.scalar(select(CrawlTarget.id).where(CrawlTarget.source_id == site.source_id))
        return await store_documents(session, documents, source_id=site.source_id, crawl_target_id=target_id, **options)


async def test_new_page_is_version_1_with_its_visit(site):
    html = (b'<html><head><title>Generators</title><meta name="description" content="About yield"></head><body><main>'
            b"<h1>Generators</h1><p>A generator yields values.</p><pre><code>yield 1</code></pre></main></body></html>")
    _, attempt, _ = await site.crawl(ok(html))
    [version] = await saved(site)
    async with site.factory() as session:
        stored = await session.get(Document, version.document_id)
    assert (version.version_no, version.crawl_attempt_id, version.extractor_version) == (1, attempt.id, EXTRACTOR_VERSION)
    assert version.fetched_at == datetime.fromisoformat(attempt.telemetry["fetch_finished_at"])
    for name in ("content_hash", "title", "description", "body"):
        assert getattr(version, name) == getattr(stored, name) is not None
    assert version.metadata_["headings"] == ["Generators"] and "yield 1" in version.metadata_["code_blocks"][0]
    # All that describes the content is kept, but not who acquired it.
    assert set(stored.metadata_) - set(version.metadata_) == {"acquisition_provenance", "content_source_id"}


async def test_page_that_changes_and_changes_back_has_three_versions(site):
    for html in (A, B, A):
        await site.crawl(ok(html))
    versions = await saved(site)
    assert [version.version_no for version in versions] == [1, 2, 3]
    assert versions[0].content_hash == versions[2].content_hash != versions[1].content_hash
    assert versions[0].body == versions[2].body and "Second text" in versions[1].body
    assert versions[0].fetched_at < versions[1].fetched_at < versions[2].fetched_at


@pytest.mark.parametrize("second", [
    pytest.param(ok(A), id="same bytes"),
    pytest.param(ok(A.replace(b"<!---->", b"<!--build 2-->")), id="other bytes, same text"),
    pytest.param(ok(A.replace(b"</title>", b'</title><meta name="author" content="Ada">')), id="only the author"),
    pytest.param(NOT_MODIFIED, id="304"),
    pytest.param(one_hop_response(500, {}), id="server error"),
])
async def test_visit_without_a_new_text_adds_no_version(site, second):
    await site.crawl(ok(A))
    await site.crawl(second)
    assert len(await saved(site)) == 1


@pytest.mark.parametrize("fields", [
    {"author": "Ada"}, {"tags": ("python",)}, {"published_at": datetime(2026, 1, 1, tzinfo=timezone.utc)},
    {"metadata": {"section": "guide"}}, {"document_type": "documentation"},
], ids=lambda fields: next(iter(fields)))
async def test_change_of_other_data_is_stored_but_adds_no_version(site, fields):
    await write(site, document(site, "text"))
    [result] = await write(site, document(site, "text", **fields))
    assert result.content_changed and len(await saved(site)) == 1


async def test_poorer_text_that_is_not_stored_adds_no_version(site):
    await write(site, document(site, "The whole page"))
    [result] = await write(site, document(site, "A summary", metadata={"ingestion_format": "rss"}))
    assert not result.content_selected and bodies(await saved(site)) == [(1, "The whole page")]


@pytest.mark.parametrize("status", [404, 410])
@pytest.mark.parametrize("returns, count", [(A, 1), (B, 2)], ids=["same text", "new text"])
async def test_page_that_goes_and_returns(site, status, returns, count):
    await site.crawl(ok(A))
    await site.crawl(one_hop_response(status, {}))
    assert len(await saved(site)) == 1
    await site.crawl(ok(returns))
    async with site.factory() as session:
        assert await session.scalar(select(Document.is_available).where(Document.canonical_url == site.url))
    assert len(await saved(site)) == count


def feed(site, *entries):
    items = "".join(f"<item><link>{site.url}/{name}</link><title>Python {name}</title>"
                    f"<description>{text}</description></item>" for name, text in entries)
    return one_hop_response(200, {"Content-Type": "application/xml"}, f"<rss><channel>{items}</channel></rss>".encode())


async def test_feed_adds_versions_only_for_the_entries_that_changed(site):
    await site.set_target(kind="rss")
    _, first, _ = await site.crawl(feed(site, ("a", "Python one."), ("b", "Python two."), ("c", "Python three.")))
    _, second, _ = await site.crawl(feed(site, ("a", "Python one."), ("b", "Python two, changed."), ("d", "Python four.")))
    found = {name: [version.crawl_attempt_id for version in await saved(site, f"{site.url}/{name}")] for name in "abcd"}
    assert found == {"a": [first.id], "b": [first.id, second.id], "c": [first.id], "d": [second.id]}


async def test_url_repeated_in_one_batch(site):
    other = f"{site.url}/other"
    await write(site, document(site, "one"), document(site, "other", canonical_url=other), document(site, "two"),
                document(site, "two"), document(site, "one"))
    assert bodies(await saved(site)) == [(1, "one"), (2, "two"), (3, "one")]
    assert bodies(await saved(site, other)) == [(1, "other")]


async def test_each_document_keeps_its_own_fetch_time_and_an_unknown_visit_stays_empty(site):
    times = [datetime(2026, 1, day, tzinfo=timezone.utc) for day in (1, 2)]
    urls = [site.url, f"{site.url}/other"]
    await write(site, *(Version.model_validate(document(site, "text", canonical_url=url))
                        .model_copy(update={"fetched_at": time}) for url, time in zip(urls, times)))
    found = [(await saved(site, url))[0] for url in urls]
    assert [version.fetched_at for version in found] == times
    assert {version.crawl_attempt_id for version in found} == {None}


@pytest.mark.parametrize("exists", [True, False], ids=["known page", "new page"])
@pytest.mark.parametrize("texts, expected", [(("x", "y"), ["x", "y"]), (("x", "x"), ["x"])], ids=["two texts", "one text"])
async def test_second_writer_waits_and_takes_the_next_number(site, exists, texts, expected):
    if exists:
        await write(site, document(site, "start"))
        expected = ["start", *expected]
    async with site.factory() as first, site.factory() as second, site.factory() as watcher:
        target_id = await first.scalar(select(CrawlTarget.id).where(CrawlTarget.source_id == site.source_id))
        pid = await second.scalar(select(func.pg_backend_pid()))

        async def store(session, text):
            await store_documents(session, [document(site, text)], source_id=site.source_id, crawl_target_id=target_id)

        await store(first, texts[0])
        waiting = asyncio.create_task(store(second, texts[1]))
        async with asyncio.timeout(10):
            while not await watcher.scalar(select(func.cardinality(func.pg_blocking_pids(pid)))):
                await asyncio.sleep(0.01)
        await first.commit()
        await waiting
        await second.commit()
    assert bodies(await saved(site)) == list(enumerate(expected, 1))


async def test_many_writers_at_once_leave_no_gap(site):
    await asyncio.gather(*(write(site, document(site, f"text {number}")) for number in range(12)))
    versions = await saved(site)
    assert [version.version_no for version in versions] == list(range(1, 13))
    async with site.factory() as session:
        assert await session.scalar(select(Document.body).where(Document.canonical_url == site.url)) == versions[-1].body


def failing_finish(monkeypatch, sqlstate, times):
    """Let the last statement of finalize fail, after the document and its version were written."""
    calls, real_finish = [], utility.finish_attempt

    async def finish(*args, **kwargs):
        calls.append(1)
        if len(calls) <= times:
            failure = Exception("failed")
            failure.sqlstate = sqlstate
            raise DBAPIError("UPDATE", {}, failure)
        return await real_finish(*args, **kwargs)

    monkeypatch.setattr(utility, "finish_attempt", finish)
    return calls


async def test_replay_after_a_deadlock_saves_one_version(site, monkeypatch):
    await site.crawl(ok(A))
    calls = failing_finish(monkeypatch, "40P01", times=1)
    _, attempt, _ = await site.crawl(ok(B))
    versions = await saved(site)
    assert len(calls) == 2 and [version.version_no for version in versions] == [1, 2]
    assert versions[1].crawl_attempt_id == attempt.id


async def test_rollback_leaves_neither_document_nor_version(site, monkeypatch):
    failing_finish(monkeypatch, "23514", times=1)
    with pytest.raises(DBAPIError):
        await site.crawl(ok(A))
    assert await site.documents() == 0
    async with site.factory() as session:
        assert not await session.scalar(
            select(func.count(DocumentVersion.id)).join(CrawlAttempt, CrawlAttempt.id == DocumentVersion.crawl_attempt_id)
            .join(CrawlTarget, CrawlTarget.id == CrawlAttempt.crawl_target_id)
            .where(CrawlTarget.source_id == site.source_id))


@pytest.fixture
def versions_command(site, raw_command):
    """Run `drishti versions` on the test database, which raw_command has set up."""
    async def run(url=site.url):
        return await asyncio.to_thread(typer.testing.CliRunner().invoke, monitor.app, ["versions", url])

    return run


async def listed(versions_command, *url):
    """The rows of the list: number, date, original, title."""
    result = await versions_command(*url)
    assert result.exit_code == 0, result.output
    return [re.split("  +", line, maxsplit=3) for line in result.stdout.splitlines()[3:]]


async def test_command_lists_all_versions(site, versions_command):
    await site.crawl(ok(A))
    await site.crawl(ok(B.replace(b"Generators</title>", b"More &#27;[31mgenerators</title>")))
    result = await versions_command()
    first, second = await saved(site)
    assert result.stdout.splitlines()[:3] == [f"URL: {site.url}", "", "Version  Date (UTC)                   Original  Title"]
    rows = await listed(versions_command)
    assert [(row[0], row[2]) for row in rows] == [("1", "stored"), ("2", "stored")]
    assert [datetime.fromisoformat(row[1]) for row in rows] == [first.fetched_at, second.fetched_at]
    assert rows[0][3] == "Generators" and "\x1b" not in result.stdout


async def test_date_of_a_version_finds_its_original(site, versions_command, raw_command):
    for html in (A, B, A):
        await site.crawl(ok(html))
    shown = [(await raw_command("show", site.url, "--at", row[1])).stdout_bytes for row in await listed(versions_command)]
    assert shown == [A, B, A]


def noise(number):
    """A page that does not compress, so that a cleanup finds enough to delete."""
    return page(f"Python text {number}.", build=os.urandom(3000).hex())


async def test_original_is_found_after_a_cleanup_moved_it_and_gone_after_one_deleted_it(site, versions_command):
    old = func.now() - timedelta(days=31)
    attempts = []
    for number, finished_at in enumerate([old, old, func.now()]):
        _, attempt, _ = await site.crawl(ok(noise(number)))
        await site.set_attempt(attempt, started_at=finished_at, finished_at=finished_at)
        attempts.append(attempt)
    site.writer.close()
    for path in site.directory.glob("drishti-*"):
        os.utime(path, (path.stat().st_mtime - 2 * 86400,) * 2)
    assert [row[2] for row in await listed(versions_command)] == ["stored"] * 3

    results = [result async for result in raw_clean.clean(site.factory, site.directory, apply=True)]
    assert (1, 2) in [(result.removable, result.kept) for result in results]
    async with site.factory() as session:
        moved = await session.get(CrawlAttempt, attempts[1].id)
    assert moved.warc_file not in (None, attempts[1].warc_file)
    assert [row[2] for row in await listed(versions_command)] == ["deleted", "stored", "stored"]
    assert len(await saved(site)) == 3


@pytest.mark.parametrize("change, state", [
    ({}, "stored"),
    # The record of the visit itself stays when its original is deleted.
    ({"warc_file": None, "warc_offset": None, "warc_length": None}, "deleted"),
], ids=["original stored", "original deleted"])
async def test_version_from_a_revisit_depends_on_the_original(site, versions_command, change, state):
    _, original, _ = await site.crawl(ok(A))
    async with site.factory() as session, session.begin():
        await session.execute(delete(Document).where(Document.canonical_url == site.url))
    # The same bytes are stored as a revisit, and here they bring a new document.
    _, revisit, _ = await site.crawl(ok(A))
    assert revisit.warc_refers_to_id == original.id
    if change:
        await site.set_attempt(original, **change)
    assert [row[2] for row in await listed(versions_command)] == [state]


async def test_original_from_before_raw_storage_was_not_stored(site, versions_command):
    _, attempt, _ = await site.crawl(ok(A))
    await site.set_attempt(attempt, warc_file=None, warc_offset=None, warc_length=None, payload_digest=None)
    assert [row[2] for row in await listed(versions_command)] == ["not stored"]


async def test_original_of_an_unknown_visit_is_unknown(site, versions_command):
    await write(site, document(site, "text"))
    assert [row[2] for row in await listed(versions_command)] == ["unknown"]


async def test_url_that_names_another_canonical_url(site, versions_command):
    canonical = f"{site.url}-canonical"
    html = A.replace(b"</title>", f'</title><link rel="canonical" href="{canonical}">'.encode())
    await site.crawl(ok(html))
    await site.crawl(NOT_MODIFIED)
    result = await versions_command()
    assert result.exit_code == 0 and result.stdout.startswith(f"URL: {canonical}\n")
    assert await listed(versions_command, canonical) == await listed(versions_command)


async def _never_visited(site):
    pass


async def _missing(site):
    await site.crawl(one_hop_response(404, {}))


async def _feed_url(site):
    await site.set_target(kind="rss")
    await site.crawl(feed(site, ("a", "Python one.")))


async def _older_crawler(site):
    async with site.factory() as session, session.begin():
        await session.execute(insert(Document).values(
            source_id=site.source_id, canonical_url=site.url, document_type="article", title="Title", content_hash="hash"))


@pytest.mark.parametrize("prepare, message", [
    (_never_visited, "This URL is queued but no page was downloaded yet"),
    (_missing, "Drishti visited this URL but stored no page text for it"),
    (_feed_url, "Drishti visited this URL but stored no page text for it"),
    (_older_crawler, "This page has no saved version yet"),
])
async def test_command_says_why_there_is_nothing_to_list(site, versions_command, prepare, message):
    await prepare(site)
    result = await versions_command()
    assert result.exit_code == 1 and result.stdout == "" and message in result.stderr


@pytest.mark.parametrize("url, code, message", [
    ("https://unknown.example/page", 1, "Drishti does not know this URL"),
    ("not a url", 2, "URL"),
])
async def test_command_rejects_an_unknown_or_malformed_url(versions_command, url, code, message):
    result = await versions_command(url)
    assert result.exit_code == code and message in result.stderr


async def test_command_reports_a_database_error(versions_command, monkeypatch):
    def refuse():
        raise ConnectionRefusedError

    monkeypatch.setattr(monitor, "SessionFactory", refuse)
    result = await versions_command()
    assert result.exit_code == 1 and "Database read failed" in result.stderr


async def test_url_is_normalized_like_in_the_frontier(site, versions_command):
    await site.crawl(ok(A, HTML))
    assert await listed(versions_command, site.url.replace("https://example.com", "HTTPS://EXAMPLE.com") + "#part")
