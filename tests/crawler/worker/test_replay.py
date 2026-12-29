"""`drishti replay` on pages crawled by the real job (PostgreSQL).

Needs TEST_DATABASE_URL: a migrated, dedicated database with "test" in its name.
"""
import asyncio
import io
import os
import re
import sys
from contextlib import contextmanager
from dataclasses import replace

import pytest
import typer.testing
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from crawler import monitor, raw_clean, replay as replay_module
from crawler.frontier.repository import enqueue_targets
from crawler.parser import parser as page_parser
from crawler.processing import EXTRACTOR_VERSION
from db.models.crawl_attempt import CrawlAttempt
from db.models.crawler_frontier import CrawlTarget
from db.models.document_version import DocumentVersion
from db.models.documents import Document
from db.schemas.crawler_frontier import CrawlTargetCreate
from tests.http_doubles import one_hop_response
from tests.raw_site import NOT_MODIFIED, ok, page

SAME = "Nothing would change. Today's parser reads the same text from the original of "
PREVIEW = "This was a preview. Nothing was saved."
FEED = (b"<rss><channel><item><link>https://example.com/docs/entry</link><title>Entry</title>"
        b"<description>A summary about Python generators.</description></item></channel></rss>")
NOINDEX = {"Content-Type": "text/html", "X-Robots-Tag": "noindex"}


def linked(html, canonical):
    return html.replace(b"</title>", f'</title><link rel="canonical" href="{canonical}">'.encode())


@pytest.fixture
def replay_command(site, raw_command):
    """Run `drishti replay` on the test database and the site's WARC folder.

    It uses one core, because a changed parser is not known in other processes.
    """
    async def run(*arguments, charset="utf-8"):
        runner = typer.testing.CliRunner(charset=charset)
        return await asyncio.to_thread(runner.invoke, monitor.app, ["replay", "--cores", "1", *arguments])

    return run


@pytest.fixture
def replay_all(site, replay_command):
    """Replay every page and return the counts by name, and the whole output."""
    async def run():
        result = await replay_command()
        assert (result.exit_code, result.stderr) == (0, ""), result.output
        assert result.stdout.endswith(f"\n\n{PREVIEW}\n")
        counts = {name.strip(): int(count.replace(",", ""))
                  for count, name in re.findall(r"^ +([\d,]+)  (.*)$", result.stdout, re.M)}
        counts |= {name: int(count) for name, count in re.findall(r"^(\S.*): (\d+)$", result.stdout, re.M)}
        return counts, result.stdout

    return run


@pytest.fixture
def parser_change(monkeypatch):
    """Make today's parser differ from the one that crawled the pages."""
    def change(function="extract_main_content", edit=None, patch=monkeypatch, **values):
        real = getattr(page_parser, function)

        def changed(*args, **kwargs):
            extracted = real(*args, **kwargs)
            return replace(extracted, **(edit(extracted) if edit else values))

        patch.setattr(page_parser, function, changed)

    return change


@contextmanager
def other_page(site, kind="page"):
    """Let site.crawl() work on another address."""
    first, site.url = site.url, f"{site.url}-{kind}-2"
    try:
        yield site.url
    finally:
        site.url = first


async def crawl_other(site, *hops, kind="page"):
    with other_page(site, kind) as url:
        async with site.factory() as session, session.begin():
            await enqueue_targets(session, [CrawlTargetCreate(
                source_id=site.source_id, kind=kind, fetch_url=url, normalized_url=url)])
        await site.crawl(*hops)
        return url


async def one(replay_command, url):
    result = await replay_command(url)
    assert result.exit_code == 0 and result.stdout.endswith(f"\n{PREVIEW}\n"), result.output
    return result.stdout.removesuffix(f"\n{PREVIEW}\n")


async def fails(replay_command, url, message):
    result = await replay_command(url)
    assert (result.exit_code, result.stdout) == (1, "") and result.stderr.startswith("Error: ")
    assert message in result.stderr, result.stderr


GERMAN = "<html><head><title>Käse</title></head><body><main><p>Über Python</p></main></body></html>"


@pytest.mark.parametrize("hops", [
    [ok()],
    [ok(), NOT_MODIFIED],
    [ok(), ok()],
    [ok(page("First text.")), ok(page("Second text."))],
    [one_hop_response(302, {"Location": "/docs/moved"}), ok()],
    [ok(headers=[("Content-Type", "text/html"), ("Set-Cookie", "a=1"), ("Set-Cookie", "b=2")])],
    [ok(GERMAN.encode("cp1252"), {"Content-Type": "text/html; charset=windows-1252"})],
    # The same bytes read with another charset give another text, so the newest headers count.
    [ok(GERMAN.encode("cp1252"), {"Content-Type": "text/html; charset=windows-1252"}),
     ok(GERMAN.encode("cp1252"), {"Content-Type": "text/html; charset=koi8-r"})],
    # The body was decompressed while downloading.
    [ok(headers={"Content-Type": "text/html", "Content-Encoding": "gzip", "Content-Length": "9",
                 "Transfer-Encoding": "chunked"})],
    [ok(headers={"Content-Type": "text/html", "X-Robots-Tag": "nofollow, googlebot: noindex"})],
    [ok(page().replace(b"<title>Generators</title>", b""))],
    [ok(page("Python \N{ROCKET}\u2028&#27;[31m &amp;amp; <b>bold</b>text"))],
], ids=["plain", "304", "identical-200", "changed", "redirect", "repeated-headers", "charset", "new-charset",
        "compressed", "x-robots", "no-title", "strange-text"])
async def test_a_crawled_page_reads_the_same_again(site, replay_command, replay_all, hops):
    if hops[0].status_code == 302:
        await site.crawl(*hops)
    else:
        for hop in hops: await site.crawl(hop)
    async with site.factory() as session:
        url = await session.scalar(select(Document.canonical_url).where(Document.source_id == site.source_id))
        visits = select(CrawlAttempt).order_by(CrawlAttempt.id.desc())
        visit = next(visit for visit in await session.scalars(visits) if visit.http_status == 200)
    expected = f"URL: {url}\n\n{SAME}{monitor.utc_text(visit.started_at)}."
    # Both the address and the canonical URL lead to the page.
    assert await one(replay_command, site.url) == await one(replay_command, url) == expected
    counts, _ = await replay_all()
    assert (counts["Pages read again"], counts["same text"], counts["would change"]) == (1, 1, 0)


async def test_removed_page_is_still_replayed(site, replay_command):
    await site.crawl(ok())
    await site.crawl(one_hop_response(404, {}))
    assert SAME in await one(replay_command, site.url)


async def test_text_that_today_s_parser_reads_differently(site, replay_command, replay_all, parser_change):
    await site.crawl(ok())
    parser_change(edit=lambda old: {"body": old.body.replace("one value", "two values")})
    output = await one(replay_command, site.url)
    head, note, change, end = output.strip().split("\n\n")
    assert head.splitlines()[0] == f"URL:  {site.url}"
    assert re.fullmatch(r"From: version 1, \S+Z", head.splitlines()[1])
    assert re.fullmatch(r"To:   today's parser, original of \S+Z", head.splitlines()[2])
    assert note.splitlines() == [
        "Note: the original is the same. Every difference comes from how Drishti reads it.",
        f"The parser version is still {EXTRACTOR_VERSION}, so no difference was expected."]
    assert "\n- A Python generator yields one value" in change and "\n+ A Python generator yields two values" in change
    assert end == "This page would change."

    counts, output = await replay_all()
    assert (counts["same text"], counts["would change"]) == (0, 1)
    assert f"\n\nWould change:\n  {site.url}\n" in output
    # Nothing in the output depends on the time or on an earlier run.
    assert await replay_all() == (counts, output)


async def test_no_doubt_about_a_new_parser_version(site, replay_command, parser_change, monkeypatch):
    await site.crawl(ok())
    parser_change(body="Another text")
    monkeypatch.setattr(replay_module, "EXTRACTOR_VERSION", EXTRACTOR_VERSION + 1)
    output = await one(replay_command, site.url)
    assert "comes from how Drishti reads it.\n\n" in output and "still" not in output


async def test_title_alone_is_a_change(site, replay_command, replay_all, parser_change):
    await site.crawl(ok())
    parser_change("extract_metadata", title="Yield")
    assert "\nTitle\n- Generators\n+ Yield\n" in await one(replay_command, site.url)
    assert (await replay_all())[0]["would change"] == 1


async def test_noise_is_a_change_and_is_shown(site, replay_command, replay_all, parser_change):
    await site.crawl(ok(page("Python text.</p><p>Updated 3 May 2026")))
    parser_change(edit=lambda old: {"body": old.body.replace("3 May", "4 May")})
    output = await one(replay_command, site.url)
    assert "\nText\n- Updated 3 May 2026\n+ Updated 4 May 2026\n" in output
    assert "small change" not in output and "No changed lines" not in output
    assert (await replay_all())[0]["would change"] == 1


async def test_change_that_is_in_no_line(site, replay_command, replay_all, parser_change):
    await site.crawl(ok())
    parser_change(headings=("Hidden",))
    output = await one(replay_command, site.url)
    assert "No changed lines.\nDrishti also saved another list of headings" in output
    assert output.endswith("\nThis page would change.")
    assert (await replay_all())[0]["would change"] == 1


async def test_a_change_that_the_writer_does_not_version_is_not_counted(site, replay_all, parser_change):
    await site.crawl(ok())
    parser_change("extract_metadata", author="Ana")
    assert (await replay_all())[0]["same text"] == 1


async def test_another_canonical_url_is_a_change(site, replay_command, replay_all, parser_change):
    await site.crawl(ok())
    parser_change("extract_metadata", canonical_url_hint=f"{site.url}-new")
    output = await one(replay_command, site.url)
    assert "No changed lines." in output and output.endswith(f"This page would change: would be saved as {site.url}-new.")
    counts, output = await replay_all()
    assert counts["would change"] == 1 and "Could not be replayed: 0" in output


async def test_page_with_another_canonical_url(site, replay_command, replay_all):
    canonical = f"{site.url}-canonical"
    await site.crawl(ok(linked(page(), canonical)))
    assert (await one(replay_command, site.url)).startswith(f"URL: {canonical}\n\n{SAME}")
    assert (await replay_all())[0]["same text"] == 1


async def test_two_addresses_of_one_page(site, replay_command, replay_all):
    canonical = f"{site.url}-canonical"
    await site.crawl(ok(linked(page("The first text."), canonical)))
    await crawl_other(site, ok(linked(page("The second text."), canonical)))
    # The second address wrote the saved text, so the first one is not compared with it.
    counts, output = await replay_all()
    assert (counts["same text"], counts["would change"]) == (1, 0)
    assert counts["not compared, because the saved text came from another address of the page"] == 1
    assert SAME in await one(replay_command, site.url)
    assert SAME in await one(replay_command, canonical)


async def test_address_that_brings_another_page_now(site, replay_command, replay_all):
    await site.crawl(ok())
    await site.crawl(ok(linked(page("Another page."), f"{site.url}-new")))
    counts, output = await replay_all()
    assert counts["same text"] == counts["its address now brings another page"] == 1 and counts["would change"] == 0
    assert f"  {site.url} (now {site.url}-new)\n" in output
    await fails(replay_command, site.url, f"Its address now brings another page: now {site.url}-new")
    assert SAME in await one(replay_command, f"{site.url}-new")


@pytest.mark.parametrize("hops, reason", [
    ([ok(headers=NOINDEX)], "Page contains a robots noindex directive"),
    ([ok(page(""))], "No readable body or code content to index"),
    # The body is the same, so only the newest answer says that the page left the index.
    ([ok(headers={"Content-Type": "text/html"}), ok(headers=NOINDEX)], "Page contains a robots noindex directive"),
], ids=["noindex", "empty", "noindex-later"])
async def test_page_without_text_stays_without(site, replay_command, replay_all, hops, reason):
    for hop in hops: await site.crawl(hop)
    counts, _ = await replay_all()
    assert (counts["same text"], counts["would change"], counts["Could not be replayed"]) == (0, 0, 0)
    assert counts["no text to save, as when it was crawled"] == 1
    await fails(replay_command, site.url, reason)


async def crawl_unread(site, parser_change, monkeypatch, *hops):
    """Crawl while the parser finds no text, as after a new layout of the page."""
    with monkeypatch.context() as patch:
        parser_change(body="", headings=(), code_blocks=(), patch=patch)
        await site.crawl(*hops)


async def test_text_that_the_newest_visit_did_not_find(site, replay_command, replay_all, parser_change, monkeypatch):
    await site.crawl(ok())
    await crawl_unread(site, parser_change, monkeypatch, ok(page(build="new layout")))
    assert SAME in await one(replay_command, site.url)
    counts, _ = await replay_all()
    assert (counts["same text"], counts["would change"]) == (1, 0)


async def test_other_text_that_the_newest_visit_did_not_find(site, replay_command, replay_all, parser_change, monkeypatch):
    await site.crawl(ok(page("The first text.")))
    await crawl_unread(site, parser_change, monkeypatch, ok(page("The second text.")))
    output = await one(replay_command, site.url)
    assert "\n- The first text.\n+ The second text.\n" in output
    assert "Note: the saved text is from an earlier original. A difference may come from the page" in output
    assert "original is the same" not in output and "no difference was expected" not in output
    assert "\nThis page would change: the saved text is from an earlier original." in output
    _, output = await replay_all()
    assert f"Would change:\n  {site.url} (the saved text is from an earlier original)\n" in output


async def test_text_in_a_page_that_had_none(site, replay_command, replay_all, parser_change):
    await site.crawl(ok(page("")))
    parser_change(body="Python \N{ROCKET}")
    output = await one(replay_command, site.url)
    assert "This page would change: has no saved text." in output
    assert "reads 8 characters of text with the title: Generators" in output
    counts, output = await replay_all()
    assert counts["would change"] == 1 and f"  {site.url} (has no saved text)\n" in output


async def test_every_reason_is_counted_and_a_bad_page_stops_nothing(site, replay_command, replay_all, monkeypatch):
    monkeypatch.setattr(replay_module, "_BATCH", 2)
    urls = [site.url]
    _, attempt, _ = await site.crawl(ok())
    site.damage(attempt)
    first = site.url
    attempts = {}
    for name in ("rejected", "good", "deleted", "missing", "old"):
        site.url = f"{first}-{name}"
        async with site.factory() as session, session.begin():
            await enqueue_targets(session, [CrawlTargetCreate(
                source_id=site.source_id, fetch_url=site.url, normalized_url=site.url)])
        if name == "missing":
            site.writer.close()
        attempts[name] = (await site.crawl(ok(page(f"The {name} page."))))[1]
        urls.append(site.url)
    site.writer.close()
    (site.directory / attempts["missing"].warc_file).unlink()
    # As `drishti raw clean` leaves it.
    await site.set_attempt(attempts["deleted"], warc_file=None, warc_offset=None, warc_length=None)
    await site.set_target(raw_attempt_id=None)
    real = page_parser.extract_main_content

    def broken(soup):
        if "The rejected page." in soup.get_text(): raise RecursionError("too deep")
        return real(soup)

    monkeypatch.setattr(page_parser, "extract_main_content", broken)
    counts, output = await replay_all()
    assert counts == {
        "Pages read again": 1, "same text": 1, "would change": 0,
        "Could not be replayed": 5, "original damaged": 1, "rejected by today's parser": 1,
        "original deleted or missing": 2, "no original, because they were crawled before Drishti kept them": 1,
        "Skipped": 0}
    assert f"  {first}-rejected (RecursionError: too deep)\n" in output
    assert f"  {first}-deleted (its original was deleted)\n" in output
    for url, message in zip(urls, ("Original damaged: ", "Rejected by today's parser: RecursionError", None,
                                   "Original deleted or missing: its original was deleted", "does not exist",
                                   "crawled before Drishti kept them")):
        if message is None:
            assert SAME in await one(replay_command, url)
        else:
            await fails(replay_command, url, message)


async def test_page_that_is_empty_for_today_s_parser_is_rejected(site, replay_command, replay_all, parser_change):
    await site.crawl(ok())
    parser_change(body="", headings=(), code_blocks=())
    counts, _ = await replay_all()
    assert (counts["Pages read again"], counts["rejected by today's parser"]) == (0, 1)
    await fails(replay_command, site.url, "Rejected by today's parser: No readable body")


async def test_long_lists_are_cut(site, replay_all, parser_change, monkeypatch):
    monkeypatch.setattr(replay_module, "_MAX_LISTED", 1)
    await site.crawl(ok())
    other = await crawl_other(site, ok())
    parser_change(body="Another text")
    _, output = await replay_all()
    assert f"Would change:\n  {site.url}\n  and 1 more\n" in output and other not in output


async def test_feeds_sitemaps_and_api_answers_are_skipped(site, replay_command, replay_all):
    urls = [
        await crawl_other(site, ok(FEED, {"Content-Type": "application/rss+xml"}), kind="rss"),
        await crawl_other(site, ok(b"<urlset xmlns='http://www.sitemaps.org/schemas/sitemap/0.9'><url><loc>"
                                   b"https://example.com/docs/listed</loc></url></urlset>",
                                   {"Content-Type": "application/xml"}), kind="sitemap"),
        await crawl_other(site, ok(b'[{"url": "https://example.com/docs/answer", "title": "Answer", "body": "Text."}]',
                                   {"Content-Type": "application/json"}), kind="api"),
    ]
    counts, _ = await replay_all()
    assert (counts["Pages read again"], counts["Could not be replayed"], counts["Skipped"]) == (0, 0, 5)
    assert (counts["feeds, sitemaps and API answers"], counts["text came from a feed or an API"]) == (3, 2)
    for url in urls:
        await fails(replay_command, url, "This is a feed, a sitemap or an API address")
    await fails(replay_command, "https://example.com/docs/entry", "The text of this page came from a feed or an API")


async def test_page_whose_text_came_from_a_feed_is_counted_once(site, replay_command, replay_all):
    # The page brought less text than the feed entry, so the writer kept the entry.
    await site.crawl(ok(page("Short.")))
    async with site.factory() as session, session.begin():
        await session.execute(update(Document).where(Document.canonical_url == site.url).values(
            metadata_={"ingestion_format": "rss"}, body="A much longer text", content_hash="other"))
    counts, _ = await replay_all()
    assert (counts["Pages read again"], counts["Skipped"], counts["text came from a feed or an API"]) == (0, 1, 1)
    await fails(replay_command, site.url, "The text of this page came from a feed or an API")


async def test_document_of_a_deleted_address_has_no_original(site, replay_command, replay_all):
    await site.crawl(ok())
    async with site.factory() as session, session.begin():
        await session.execute(update(Document).where(Document.source_id == site.source_id).values(last_crawl_target_id=None))
        await session.execute(update(CrawlTarget).where(CrawlTarget.source_id == site.source_id).values(raw_attempt_id=None))
    assert (await replay_all())[0]["Could not be replayed"] == 1
    await fails(replay_command, site.url, "crawled before Drishti kept them")


async def test_nothing_crawled_yet(site, replay_command, replay_all):
    counts, _ = await replay_all()
    assert counts == {"Pages read again": 0, "same text": 0, "would change": 0, "Could not be replayed": 0, "Skipped": 0}
    await fails(replay_command, site.url, "This URL is queued but no page was downloaded yet")
    await fails(replay_command, "https://example.com/unknown", "Drishti does not know this URL")
    assert (await replay_command("not a url")).exit_code == 2


async def test_database_error(site, replay_command, monkeypatch):
    def refuse():
        raise OperationalError("SELECT", {}, OSError("refused"))

    monkeypatch.setattr(monitor, "SessionFactory", refuse)
    for arguments in ((), (site.url,)):
        result = await replay_command(*arguments)
        assert result.exit_code == 1 and result.stderr.startswith("Error: Database read failed")


async def rows(site):
    """Every row of every table."""
    async with site.factory() as session:
        tables = (await session.scalars(text(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"))).all()
        return {table: sorted((await session.scalars(text(f'SELECT to_jsonb(t)::text FROM "{table}" t'))).all())
                for table in tables}


_connections: list | None = None


def _watch(event, arguments):
    if _connections is not None and event in ("socket.connect", "socket.getaddrinfo", "socket.sendto"):
        _connections.append((event, arguments))


# An audit hook sees every connection of the process, whatever library opens it. It cannot be removed.
sys.addaudithook(_watch)


async def test_no_network_and_nothing_is_written(site, replay_command, parser_change):
    await site.crawl(ok())
    await crawl_other(site, ok(page("Another.")))
    parser_change(edit=lambda old: {"body": f"{old.body} More."})
    files = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in site.directory.iterdir()}
    before = await rows(site)
    assert {"document", "document_version", "crawl_target", "crawl_attempt", "crawl_event"} <= set(before)

    global _connections
    _connections = seen = []
    try:
        for arguments in ((), (site.url,)):
            assert "would change" in (await replay_command(*arguments)).stdout
    finally:
        _connections = None
    # On Windows, every event loop also connects to itself on 127.0.0.1.
    local = {make_url(os.environ["TEST_DATABASE_URL"]).host, "localhost", "127.0.0.1", "::1"}
    assert seen and {arguments[0] if event == "socket.getaddrinfo" else arguments[1][0]
                     for event, arguments in seen} <= local

    assert await rows(site) == before
    assert {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in site.directory.iterdir()} == files


async def test_the_database_refuses_a_write(raw_command):
    # `raw_command` points the monitor at the test database.
    async with monitor.SessionFactory() as session:
        assert await session.scalar(select(func.count(DocumentVersion.id))) is not None
    with pytest.raises(Exception, match="read-only transaction"):
        async with monitor.read_only_session() as session:
            await session.execute(delete(DocumentVersion))


async def test_page_that_is_crawled_during_the_replay(site, replay_command, replay_all, monkeypatch):
    await site.crawl(ok(page("The first text.")))
    loop, real, reads = asyncio.get_running_loop(), replay_module._read_again, []

    def read_then_crawl(directory, stored):
        result = real(directory, stored)
        reads.append(stored.source.id)
        if len(reads) == 1:
            asyncio.run_coroutine_threadsafe(site.crawl(ok(page("The second text."))), loop).result(30)
        return result

    monkeypatch.setattr(replay_module, "_read_again", read_then_crawl)
    counts, _ = await replay_all()
    assert (counts["same text"], counts["would change"]) == (1, 0) and len(set(reads)) == 2


async def test_address_that_is_deleted_during_the_replay(site, replay_command, monkeypatch):
    await site.crawl(ok())
    loop, real = asyncio.get_running_loop(), replay_module._read_again

    def read_then_delete(directory, stored):
        asyncio.run_coroutine_threadsafe(site.set_target(raw_attempt_id=None), loop).result(30)
        return real(directory, stored)

    monkeypatch.setattr(replay_module, "_read_again", read_then_delete)
    await fails(replay_command, site.url, "deleted a moment ago")


async def test_no_transaction_is_open_while_pages_are_parsed(site, replay_all, monkeypatch):
    await site.crawl(ok())
    real_session, real_read, open_sessions, during = monitor.read_only_session, replay_module._read_again, [], []

    @monitor.asynccontextmanager
    async def counted():
        async with real_session() as session:
            open_sessions.append(session)
            yield session
        open_sessions.pop()

    def read(*args):
        during.append(len(open_sessions))
        return real_read(*args)

    monkeypatch.setattr(monitor, "read_only_session", counted)
    monkeypatch.setattr(replay_module, "_read_again", read)
    await replay_all()
    assert during == [0]


HOSTILE = "Python &#27;[2J&#27;]0;owned&#7; &#x202e;[red]text[/red] \N{ROCKET}"


async def test_hostile_text_and_emoji_in_a_pipe(site, replay_command, parser_change):
    await site.crawl(ok(page(HOSTILE).replace(b"Generators", "Gen \N{ROCKET}".encode())))
    assert (await replay_command(site.url, charset="cp1252")).exit_code == 0
    parser_change(edit=lambda old: {"body": f"{old.body} more"})
    for arguments in ((site.url,), ()):
        result = await replay_command(*arguments, charset="cp1252")
        assert result.exit_code == 0 and not set(b"\x1b\x07") & set(result.stdout_bytes)
    result = await replay_command(site.url, charset="cp1252")
    assert "\N{ROCKET}".encode() in result.stdout_bytes and rb"\u202e" in result.stdout_bytes
    assert b"\r\r\n" not in result.stdout_bytes


async def test_hostile_reason_is_made_harmless_and_short(site, replay_command, monkeypatch):
    await site.crawl(ok())

    def fail(soup):
        raise ValueError("\x1b[2J\n" + "x" * 500)

    monkeypatch.setattr(page_parser, "extract_main_content", fail)
    for arguments in ((site.url,), ()):
        result = await replay_command(*arguments)
        assert "\x1b" not in result.output and r"\x1b[2J xxx" in result.output and "x" * 201 not in result.output


class Terminal(io.TextIOWrapper):
    def isatty(self):
        return True


async def test_view_in_a_terminal(site, raw_command, monkeypatch, parser_change):
    await site.crawl(ok(page("Python text number 1 \N{ROCKET}.")))
    parser_change(edit=lambda old: {"body": old.body.replace("1", "2")})
    monkeypatch.setattr("rich.console.detect_legacy_windows", lambda: False)
    for name in ("FORCE_COLOR", "NO_COLOR", "TTY_COMPATIBLE"): monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("COLUMNS", "100")
    screen, errors = (Terminal(io.BytesIO(), encoding="cp1252") for _ in range(2))
    monkeypatch.setattr(sys, "stdout", screen)
    monkeypatch.setattr(sys, "stderr", errors)

    async def shown(*arguments):
        screen.seek(0)
        screen.truncate()
        await asyncio.to_thread(monitor.app, ["replay", *arguments], standalone_mode=False)
        screen.flush()
        return screen.buffer.getvalue().decode("cp1252")

    output = await shown(site.url)
    assert "\x1b[31m" in output
    rows = re.sub(r"\x1b\[[\d;]*m", "", output).splitlines()
    assert rows[:2] == ["Generators", site.url] and rows[2].startswith("From version 1, ")
    assert rows[3].startswith("To   today's parser, original of ") and rows[4].startswith("1 change  +1 -1 lines")
    assert rows[-5:] == [r"  - Python text number 1 \U0001f680.", r"  + Python text number 2 \U0001f680.",
                         "", "This page would change.", PREVIEW]
    assert "Pages read again: 1\n" in (await shown()).replace("\r", "")
    errors.flush()
    assert b"Reading pages" in errors.buffer.getvalue() and b" of 1 pages" in errors.buffer.getvalue()


async def test_replay_after_a_cleanup_moved_the_original(site, replay_command, replay_all, monkeypatch):
    await site.crawl(ok(page("x" * 5000)))
    _, attempt, _ = await site.crawl(ok())
    site.writer.close()
    monkeypatch.setattr(raw_clean, "REPLACED_ORIGINAL_PERIOD", raw_clean.timedelta(0))
    monkeypatch.setattr(raw_clean, "_MARGIN", raw_clean.timedelta(0))
    monkeypatch.setattr(raw_clean, "_MIN_SHARE", 0)
    results = [result async for result in raw_clean.clean(site.factory, site.directory, apply=True)]
    assert [(result.name, result.skipped) for result in results] == [(attempt.warc_file, None)]
    assert SAME in await one(replay_command, site.url)
