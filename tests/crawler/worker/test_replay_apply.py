"""`drishti replay --apply` on pages crawled by the real job (PostgreSQL).

Needs TEST_DATABASE_URL: a migrated, dedicated database with "test" in its name.
"""
import asyncio
import json
import re
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from datetime import timedelta

import pytest
import typer.testing
from sqlalchemy import func, select, text, update

from config.indexer import IndexerConfig
from crawler import monitor
from crawler.parser import parser as page_parser
from crawler.parser.html.extractor import ExtractedContent
from crawler.processing import EXTRACTOR_VERSION
from crawler.replay import Outcome, replay_all
from db.models.document_version import DocumentVersion
from db.models.documents import Document
from indexer.selector import select_index_candidates
from indexer.service import index_candidate
from tests.http_doubles import one_hop_response
from tests.raw_site import NOT_MODIFIED, TEXT, ok, page
from tests.replay_program import add_pages

SAVED = "Saved as a new version. The older versions are kept."
NOTED = "Noted that this parser version reads the same text."
NOTHING = "Nothing had to be saved."
RICH = (b"<html lang='en'><head><title>Generators</title><meta name='description' content='About generators'>"
        b"<meta name='author' content='Ana'><meta property='article:published_time' content='2025-03-04T05:06:07Z'>"
        b"<meta property='article:tag' content='python'></head><body><main><h1>Generators</h1>"
        b"<p>A generator yields one value at a time.</p><pre><code>yield 1</code></pre></main></body></html>")


@pytest.fixture
def command(site, raw_command):
    """Run a command of drishti on the test database and the site's WARC folder."""
    async def run(*arguments):
        return await asyncio.to_thread(typer.testing.CliRunner().invoke, monitor.app, list(arguments))

    return run


@pytest.fixture
def apply(command):
    """Run `drishti replay --apply` with one core, because other processes do not know a changed parser."""
    async def run(*url):
        result = await command("replay", "--apply", "--cores", "1", *url)
        assert (result.exit_code, result.stderr) == (0, ""), result.output
        return result.stdout

    return run


@contextmanager
def older_parser():
    """A parser that adds a line to every text. Today's parser does not."""
    real = page_parser.extract_main_content

    def extract(soup):
        found = real(soup)
        return replace(found, body=f"{found.body}\n\nA line of the older parser.", headings=("Older",), code_blocks=())

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(page_parser, "extract_main_content", extract)
        yield


async def set_versions(site, **values):
    async with site.factory.begin() as session:
        documents = select(Document.id).where(Document.source_id == site.source_id)
        await session.execute(update(DocumentVersion).where(DocumentVersion.document_id.in_(documents)).values(**values))


async def crawl_before(site, *hops, same_text=False):
    """Crawl the page with the parser version before today's."""
    with nullcontext() if same_text else older_parser():
        visited = await site.crawl(*hops)
    await set_versions(site, extractor_version=EXTRACTOR_VERSION - 1)
    return visited[1]


async def stored(site):
    """The document of the site's address, and its versions."""
    async with site.factory() as session:
        document = await session.scalar(select(Document).where(Document.canonical_url == site.url))
        return document, list(await session.scalars(
            select(DocumentVersion).where(DocumentVersion.document_id == document.id).order_by(DocumentVersion.version_no)))


def by_id(rows):
    return {row["id"]: row for row in map(json.loads, rows)}


@pytest.mark.parametrize("one_page", [True, False], ids=["one page", "all pages"])
async def test_new_text_becomes_a_new_version(site, apply, one_page):
    visit = await crawl_before(site, ok(RICH))
    before, files = await site.rows(), {path: path.read_bytes() for path in site.directory.iterdir()}
    old, _ = await stored(site)
    output = await apply(*([site.url] if one_page else []))
    if one_page:
        assert output.startswith("URL:  ") and "\n- A line of the older parser.\n" in output and "would" not in output
        assert output.endswith(f"\n\n{SAVED}\n")
    else:
        assert "Pages read again: 1\n        0  same text\n        1  new text saved\n" in output
        assert output.endswith(f"\n\nNew text saved:\n  {site.url}\n\n"
                               "Saved a new version of 1 page. The older versions are kept.\n")

    document, (first, second) = await stored(site)
    assert (document.title, document.description) == ("Generators", "About generators")
    assert "yields one value" in document.body and "older parser" not in document.body and "older parser" in first.body
    assert document.metadata_["headings"] == ["Generators"] and document.metadata_["code_blocks"] == ["yield 1"]
    assert document.author == old.author == "Ana" and document.published_at == old.published_at is not None
    for key in ("acquisition_provenance", "content_source_id"):
        assert document.metadata_[key] == old.metadata_[key] and key not in second.metadata_
    assert document.updated_at > old.updated_at
    assert (second.version_no, second.replayed, second.extractor_version, second.confirmed_extractor_version) == (
        2, True, EXTRACTOR_VERSION, None)
    assert (second.crawl_attempt_id, second.fetched_at) == (visit.id, first.fetched_at)
    assert (second.title, second.description, second.body, second.content_hash) == (
        document.title, document.description, document.body, document.content_hash)
    assert (first.replayed, first.extractor_version) == (False, EXTRACTOR_VERSION - 1)

    after = await site.rows()
    assert {table for table in after if after[table] != before[table]} == {"document", "document_version"}
    rows_before, rows_after = by_id(before["document"]), by_id(after["document"])
    assert {key for key, value in rows_after[document.id].items() if value != rows_before[document.id][key]} == {
        "body", "content_hash", "metadata", "updated_at"}
    assert {path: path.read_bytes() for path in site.directory.iterdir()} == files


@pytest.mark.parametrize("older", [EXTRACTOR_VERSION - 1, None], ids=["older parser", "unknown parser"])
@pytest.mark.parametrize("one_page", [True, False], ids=["one page", "all pages"])
async def test_same_text_is_only_noted(site, apply, one_page, older):
    await crawl_before(site, ok(), same_text=True)
    await set_versions(site, extractor_version=older)
    before = await site.rows()
    output = await apply(*([site.url] if one_page else []))
    if one_page:
        assert "\n\nNothing changed. Today's parser reads the same text from the original of " in output
        assert output.endswith(f"\n{NOTED}\n")
    else:
        assert output.endswith(f"\n\nNoted for 1 page that parser version {EXTRACTOR_VERSION} reads the same text.\n")
    _, (version,) = await stored(site)
    assert (version.extractor_version, version.confirmed_extractor_version) == (older, EXTRACTOR_VERSION)
    after = await site.rows()
    assert {table for table in after if after[table] != before[table]} == {"document_version"}


@pytest.mark.parametrize("same_text", [True, False], ids=["same text", "new text"])
async def test_second_run_saves_nothing(site, apply, same_text):
    await crawl_before(site, ok(), same_text=same_text)
    await apply()
    before = await site.rows()
    assert (await apply()).endswith(f"\n\n{NOTHING}\n")
    assert (await apply(site.url)).endswith(f"\n{NOTHING}\n")
    assert await site.rows() == before


def linked(html, canonical):
    return html.replace(b"</title>", f'</title><link rel="canonical" href="{canonical}">'.encode())


async def same_version(site, monkeypatch):
    await crawl_before(site, ok())
    await set_versions(site, extractor_version=EXTRACTOR_VERSION)


async def newer_version(site, monkeypatch):
    await crawl_before(site, ok())
    await set_versions(site, extractor_version=EXTRACTOR_VERSION + 1)


async def canonical_moved(site, monkeypatch):
    real = page_parser.extract_metadata
    with monkeypatch.context() as patch:
        patch.setattr(page_parser, "extract_metadata", lambda *args, **kwargs: replace(
            real(*args, **kwargs), canonical_url_hint=None))
        await crawl_before(site, ok(linked(page(), f"{site.url}-new")))


async def no_saved_text(site, monkeypatch):
    with monkeypatch.context() as patch:
        real = page_parser.extract_main_content
        patch.setattr(page_parser, "extract_main_content", lambda soup: replace(
            real(soup), body="", headings=(), code_blocks=()))
        await site.crawl(ok())


async def earlier_original(site, monkeypatch):
    await crawl_before(site, ok(page("First.")))
    await no_saved_text(site, monkeypatch)


NOT_SAVED = {
    same_version: f"the text differs although the parser version is still {EXTRACTOR_VERSION}",
    newer_version: f"a newer parser than version {EXTRACTOR_VERSION} made the saved text",
    canonical_moved: "its canonical URL is another one now",
    no_saved_text: "has no saved text",
    earlier_original: "the saved text is from an earlier original",
}


@pytest.mark.parametrize("history", NOT_SAVED, ids=lambda history: history.__name__)
async def test_text_that_is_left_to_the_next_crawl(site, command, apply, monkeypatch, history):
    await history(site, monkeypatch)
    before, reason = await site.rows(), NOT_SAVED[history]
    preview = (await command("replay", "--cores", "1")).stdout
    assert f"\nNew text that --apply would not save: 1\n        1  {reason}\n" in preview
    assert f"\n--apply would not save it: {reason}.\n" in (await command("replay", site.url)).stdout

    output = await apply()
    assert "        0  new text saved\n        1  new text not saved\n" in output
    assert f"\nNew text not saved, left to the next crawl: 1\n        1  {reason}\n" in output
    assert f"\n\nNew text not saved:\n  {site.url} (" in output and output.endswith(f"\n\n{NOTHING}\n")
    result = await command("replay", "--apply", site.url)
    assert result.exit_code == 1 and result.stderr == f"Error: The new text was not saved: {reason}\n"
    assert await site.rows() == before


async def test_rejected_page_is_left_alone(site, apply, monkeypatch):
    await crawl_before(site, ok())
    before = await site.rows()
    monkeypatch.setattr(page_parser, "extract_main_content", lambda soup: 1 / 0)
    assert "1  rejected" in (output := await apply()) and output.endswith(f"\n\n{NOTHING}\n")
    assert await site.rows() == before


async def test_date_of_the_version(site, apply):
    # A visit from before the time of the download was noted, and a text with a later date
    visit = await crawl_before(site, ok())
    await site.set_attempt(visit, telemetry={
        key: value for key, value in visit.telemetry.items() if key != "fetch_finished_at"})
    await set_versions(site, fetched_at=visit.started_at - timedelta(days=1))
    await apply()
    assert (await stored(site))[1][1].fetched_at == visit.started_at

    later = visit.started_at + timedelta(days=1)
    async with site.factory.begin() as session:
        await session.execute(update(DocumentVersion).where(DocumentVersion.replayed).values(
            fetched_at=later, extractor_version=0, content_hash="other"))
        await session.execute(update(Document).where(Document.canonical_url == site.url).values(content_hash="other"))
    await apply()
    assert [version.fetched_at for version in (await stored(site))[1][1:]] == [later, later]


async def test_document_from_before_acquisition_was_recorded(site, apply):
    await crawl_before(site, ok())
    async with site.factory.begin() as session:
        await session.execute(update(Document).where(Document.canonical_url == site.url).values(
            {Document.metadata_: Document.metadata_.op("-")("acquisition_provenance").op("-")("content_source_id")}))
    await apply()
    document, versions = await stored(site)
    assert len(versions) == 2 and document.metadata_ == versions[1].metadata_


async def test_version_belongs_to_the_newest_visit_with_this_original(site, apply):
    first = await crawl_before(site, ok())
    second = await crawl_before(site, ok())
    await site.crawl(NOT_MODIFIED)
    await apply()
    _, versions = await stored(site)
    assert [version.crawl_attempt_id for version in versions] == [first.id, second.id]


async def test_table_rows_that_version_1_split_over_lines(site, command, monkeypatch):
    """The first real change of the parser, from the preview to the next crawl."""
    html = page().replace(b"<p>", b"<table><tr><th>Name</th><th>Use</th></tr><tr><td><p>next()</p></td><td><p>one value</p></td></tr></table><p>")
    with monkeypatch.context() as patch:
        patch.setattr(page_parser, "extract_main_content", lambda soup: ExtractedContent(
            f"Name\n| Use\nnext()\n|\none value\n{TEXT}", (), ()))
        await site.crawl(ok(html))
    await set_versions(site, extractor_version=1)

    before = await site.rows()
    preview = (await command("replay", site.url)).stdout
    assert "\n- Name\n- | Use\n- next()\n- |\n- one value\n+ Name | Use\n+ next() | one value\n" in preview and "--apply would not" not in preview
    assert await site.rows() == before
    assert (await command("replay", "--apply", site.url)).stdout.endswith(f"\n{SAVED}\n")
    document, (first, second) = await stored(site)
    assert document.body == second.body == f"Name | Use\nnext() | one value\n{TEXT}"
    assert (first.extractor_version, second.extractor_version, second.replayed) == (1, EXTRACTOR_VERSION, True)

    changes = (await command("changes")).stdout
    assert site.url not in changes and "1 pair came from a replay" in changes
    await site.crawl(ok(html.replace(b"</body>", b"<!--new markup--></body>")))
    after, versions = await stored(site)
    assert len(versions) == 2 and after.updated_at == document.updated_at


async def index(site):
    """Run the real indexer once and return the IDs of the documents that it had to index."""
    async with site.factory() as session:
        own = set(await session.scalars(select(Document.id).where(Document.source_id == site.source_id)))
        candidates = [candidate for candidate in await select_index_candidates(
            session, config=IndexerConfig(), after_document_id=min(own) - 1) if candidate.document_id in own]
    for candidate in candidates:
        await index_candidate(site.factory, candidate, config=IndexerConfig())
    return {candidate.document_id for candidate in candidates}


async def test_indexer_picks_up_a_new_text_and_nothing_else(site, apply):
    await add_pages(site, [ok(), ok(page("Another page."))])
    # Only the first page has a text that today's parser does not give.
    await crawl_before(site, ok(page("Changed.")))
    changed = (await stored(site))[0].id
    assert len(await index(site)) == 2 and await index(site) == set()
    await apply()
    assert await index(site) == {changed} and await index(site) == set()


async def test_removed_page_stays_removed(site, apply):
    await crawl_before(site, ok())
    await index(site)
    await site.crawl(one_hop_response(404, {}))
    before, _ = await stored(site)
    assert not before.is_available
    await apply()
    after, versions = await stored(site)
    assert len(versions) == 2 and after.content_hash != before.content_hash
    for name in ("is_available", "unavailable_at", "unavailable_http_status", "last_seen_at"):
        assert getattr(after, name) == getattr(before, name)
    assert await index(site) == set()


@pytest.mark.parametrize("answer", [ok(), ok(page(build="2")), NOT_MODIFIED], ids=["same", "new markup", "304"])
async def test_crawl_after_the_replay_adds_nothing(site, apply, answer):
    await crawl_before(site, ok())
    await apply()
    before, versions = await stored(site)
    await site.crawl(answer)
    after, now = await stored(site)
    assert after.updated_at == before.updated_at and len(now) == len(versions) == 2


MAYBE_PARSER = "the way Drishti reads pages changed between these two versions"


async def test_real_change_after_a_same_text_replay_is_not_doubted(site, command, apply):
    await crawl_before(site, ok(page("One.")), same_text=True)
    await crawl_before(site, ok(page("Two.")), same_text=True)
    await apply()
    await site.crawl(ok(page("Three.")))
    # Both pairs are read by one parser: the older one, then today's.
    for older, newer in (("1", "2"), ("2", "3")):
        output = (await command("diff", site.url, "--from", older, "--to", newer)).stdout
        assert MAYBE_PARSER not in output and "\n+ " in output
    assert MAYBE_PARSER in (await command("diff", site.url, "--from", "1", "--to", "3")).stdout
    assert "parser" not in (await command("changes")).stdout


@pytest.mark.parametrize("older", [EXTRACTOR_VERSION - 1, None], ids=["older parser", "unknown parser"])
async def test_replayed_version_in_the_other_commands(site, command, apply, older):
    await crawl_before(site, ok(page("One.")))
    await set_versions(site, extractor_version=older)
    await apply()
    listed = (await command("versions", site.url)).stdout.splitlines()
    assert [line.split("  ")[0] for line in listed[3:]] == ["1", "2 (replay)"]
    difference = (await command("diff", site.url)).stdout
    assert "Note: the original is the same. Every difference comes from how Drishti reads it." in difference
    assert "still" not in difference and "\n- A line of the older parser.\n" in difference

    closing = "1 pair came from a replay: only Drishti's parser changed, not the page."
    normal = (await command("changes")).stdout
    assert site.url not in normal and closing in " ".join(normal.split()) and "--all" in normal
    everything = (await command("changes", "--all")).stdout
    assert "  Only Drishti's parser changed here. The page is the same.\n" in everything
    assert f"drishti diff {site.url} --from 1 --to 2" in everything

    # The next change of the page is an ordinary one.
    await site.crawl(ok(page("Two.")))
    normal = (await command("changes")).stdout
    assert f"drishti diff {site.url} --from 2 --to 3" in normal and "Only Drishti's parser changed here" not in normal


class Held:
    """Holds the lock that every writer of a page takes, so that writers wait at a known point."""

    def __init__(self, site, url):
        self._site, self._url = site, url

    async def __aenter__(self):
        self._session = self._site.factory()
        await self._session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"canonical:{self._url}", 0))))
        return self

    async def __aexit__(self, *error):
        await self._session.close()

    async def waiting(self, count):
        """Wait until that many writers wait for the lock, and return their processes."""
        async with asyncio.timeout(50):
            while True:
                async with self._site.factory() as session:
                    pids = (await session.scalars(text(
                        "SELECT pid FROM pg_locks WHERE locktype = 'advisory' AND NOT granted "
                        "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"))).all()
                if len(pids) == count: return pids
                await asyncio.sleep(0.05)


async def saved_results(site):
    return [result async for results in replay_all(
        site.factory, site.directory, cores=1, save_session=site.factory.begin) for result in results]


@pytest.mark.parametrize("same_text", [True, False], ids=["same text", "new text"])
async def test_two_replays_at_the_same_time(site, same_text):
    await crawl_before(site, ok(), same_text=same_text)
    async with Held(site, site.url) as held:
        runs = [asyncio.create_task(saved_results(site)) for _ in range(2)]
        await held.waiting(2)
    results = [result for run in runs for result in await run]
    assert sorted(result.saved for result in results) == [False, True]
    _, versions = await stored(site)
    assert len(versions) == (1 if same_text else 2)


@pytest.mark.parametrize("crawl_first", [True, False], ids=["crawl first", "replay first"])
async def test_crawl_between_reading_and_saving(site, crawl_first):
    await crawl_before(site, ok(page("One.")))
    async with Held(site, site.url) as held:
        # Those who wait get the lock in the order in which they came.
        starts = [lambda: site.crawl(ok(page("Two."))), lambda: saved_results(site)]
        tasks = []
        for number, start in enumerate(starts if crawl_first else reversed(starts), 1):
            tasks.append(asyncio.create_task(start()))
            await held.waiting(number)
    done = [await task for task in tasks]
    document, versions = await stored(site)
    assert document.body == "Two." and versions[-1].content_hash == document.content_hash
    (result,) = done[1] if crawl_first else done[0]
    if crawl_first:
        # The replay read the new original again and found nothing to do.
        assert (result.outcome, result.saved) == (Outcome.SAME, False)
        assert [version.replayed for version in versions] == [False, False]
    else:
        assert (result.outcome, result.saved) == (Outcome.CHANGED, True)
        assert [version.replayed for version in versions] == [False, True, False]


async def test_deadlock_is_tried_again(site, monkeypatch):
    with older_parser():
        pages = await add_pages(site, [ok(page(f"Page {number}.")) for number in range(2)])
    await set_versions(site, extractor_version=EXTRACTOR_VERSION - 1)
    lock = select(Document.id).with_for_update()
    async with site.factory.begin() as session:
        # The replay notices the deadlock first and gives up its transaction.
        await session.execute(text("SET LOCAL deadlock_timeout = '40s'"))
        await session.execute(lock.where(Document.canonical_url == pages[1][0]))
        run = asyncio.create_task(saved_results(site))
        async with asyncio.timeout(30):
            while not await session.scalar(text(
                    "SELECT count(*) FROM pg_locks WHERE locktype = 'transactionid' AND NOT granted")):
                await asyncio.sleep(0.05)
        await session.execute(lock.where(Document.canonical_url == pages[0][0]))
    assert [result.saved for result in await run] == [True, True]
    async with site.factory() as session:
        assert await session.scalar(select(func.count()).where(DocumentVersion.replayed)) == 2


async def replayed_pages(site):
    async with site.factory() as session:
        return set(await session.scalars(select(Document.canonical_url).join(
            DocumentVersion, DocumentVersion.document_id == Document.id).where(DocumentVersion.replayed)))


@pytest.mark.parametrize("ending", ["die:go:1", "ctrl-c:go:1", ""], ids=["killed", "ctrl-c", "connection lost"])
async def test_run_that_ends_in_the_middle(site, program, ending):
    """Ten pages are saved together. The lock of the last page stops the second group."""
    with older_parser():
        pages = await add_pages(site, [ok(page(f"Page {number}.")) for number in range(12)])
    await set_versions(site, extractor_version=EXTRACTOR_VERSION - 1)
    urls = [url for url, _ in pages]
    async with Held(site, urls[-1]) as held:
        run = asyncio.create_task(program(1, "--apply", action=ending))
        (pid,) = await held.waiting(1)
        if ending:
            program.act()
        else:
            async with site.factory.begin() as session:
                await session.execute(select(func.pg_terminate_backend(pid)))
        result, _, _ = await run
        assert result.returncode == {"die": 9, "ctrl": 130, "": 1}[re.match("[a-z]*", ending)[0]], result.stderr
        if not ending:
            assert result.stderr.startswith("Error: What was saved so far stays, and another run saves the rest. ")
        assert await replayed_pages(site) == set(urls[:10])

    result, _, _ = await program(1, "--apply")
    assert result.returncode == 0 and "Saved a new version of 2 pages." in result.stdout, result.stderr
    assert await replayed_pages(site) == set(urls)
    async with site.factory() as session:
        assert await session.scalar(select(func.count(DocumentVersion.id))) == 24


async def test_output_is_the_same_for_several_cores(site, program):
    with older_parser():
        await add_pages(site, [ok(page(f"Page {number}.")) for number in range(3)])
    await set_versions(site, extractor_version=EXTRACTOR_VERSION - 1)
    result, workers, _ = await program(2, "--apply")
    assert (result.returncode, workers) == (0, 2), result.stderr
    assert "        3  new text saved\n" in result.stdout and len(await replayed_pages(site)) == 3
