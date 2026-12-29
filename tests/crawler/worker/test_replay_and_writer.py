"""`drishti replay`, with and without --apply, against what the real writer would save (PostgreSQL).

Needs TEST_DATABASE_URL: a migrated, dedicated database with "test" in its name.
"""
from contextlib import contextmanager, nullcontext
from dataclasses import replace

import pytest
from sqlalchemy import func, select, update

from crawler import replay as replay_module
from crawler.frontier.repository import enqueue_targets
from crawler.parser import parser as page_parser
from crawler.replay import Outcome, replay_all
from crawler.writer.documents import store_documents
from db.models.document_version import DocumentVersion
from db.models.documents import Document
from db.schemas.crawler_frontier import CrawlTargetCreate
from tests.http_doubles import one_hop_response
from tests.raw_site import NOT_MODIFIED, ok, page

LONG = "A long text about Python generators. " * 9
NOINDEX = {"Content-Type": "text/html", "X-Robots-Tag": "noindex"}


class Pages:
    """Crawls the addresses of one source, each time with a parser of that time."""

    def __init__(self, site):
        self.site = site
        self.first = site.url
        self.known = {self.first}

    def address(self, name=""):
        return self.first + name

    def html(self, text, canonical=None):
        link = f'<link rel="canonical" href="{self.address(canonical)}">' if canonical else ""
        return ok(page(text).replace(b"</title>", f"</title>{link}".encode()))

    @contextmanager
    def parser(self, function, **values):
        """Make the parser give other values."""
        real = getattr(page_parser, function)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(page_parser, function, lambda *args, **kwargs: replace(real(*args, **kwargs), **values))
            yield

    def blind(self):
        return self.parser("extract_main_content", body="", headings=(), code_blocks=())

    async def crawl(self, answer, name="", *, kind="page", parser=nullcontext()):
        self.site.url = self.address(name)
        if self.site.url not in self.known:
            self.known.add(self.site.url)
            async with self.site.factory() as session, session.begin():
                await enqueue_targets(session, [CrawlTargetCreate(
                    source_id=self.site.source_id, kind=kind, fetch_url=self.site.url, normalized_url=self.site.url)])
        with parser:
            await self.site.crawl(answer)

    async def feed(self, text):
        await self.crawl(ok(
            f"<rss><channel><item><link>{self.first}</link><title>Entry</title><description>{text}</description>"
            "</item></channel></rss>".encode(), {"Content-Type": "application/rss+xml"}), "-feed", kind="rss")


async def text_once(pages):
    await pages.crawl(pages.html("One."))


async def not_modified(pages):
    await pages.crawl(pages.html("One."))
    await pages.crawl(NOT_MODIFIED)


async def text_changed_back(pages):
    for text in ("One.", "Two.", "One."): await pages.crawl(pages.html(text))


async def never_read(pages):
    await pages.crawl(pages.html("One."), parser=pages.blind())


async def same_text_not_read_later(pages):
    await pages.crawl(pages.html("One."))
    await pages.crawl(ok(page("One.", "new layout")), parser=pages.blind())


async def other_text_not_read_later(pages):
    await pages.crawl(pages.html("One."))
    await pages.crawl(pages.html("Two."), parser=pages.blind())


async def noindex_later(pages):
    await pages.crawl(pages.html("One."))
    await pages.crawl(ok(page("One."), NOINDEX))


async def removed(pages):
    await pages.crawl(pages.html("One."))
    await pages.crawl(one_hop_response(404, {}))


async def canonical_moved(pages):
    await pages.crawl(pages.html("One."))
    await pages.crawl(pages.html("One.", "-new"))


async def canonical_moved_back(pages):
    await pages.crawl(pages.html("One.", "-new"))
    await pages.crawl(pages.html("Two."))


async def canonical_moved_but_not_read(pages):
    await pages.crawl(pages.html("One."))
    await pages.crawl(pages.html("One.", "-new"), parser=pages.blind())


async def two_addresses_with_one_text(pages):
    await pages.crawl(pages.html("One.", "-new"))
    await pages.crawl(pages.html("One.", "-new"), "-2")


async def two_addresses_with_two_texts(pages):
    await pages.crawl(pages.html("One.", "-new"))
    await pages.crawl(pages.html("Two.", "-new"), "-2")


async def second_address_not_read(pages):
    await pages.crawl(pages.html("One.", "-new"))
    await pages.crawl(pages.html("One.", "-new"), "-2", parser=pages.blind())
    await pages.crawl(pages.html("Two.", "-new"), "-3", parser=pages.blind())


async def another_address_has_the_new_url(pages):
    await pages.crawl(pages.html("One."))
    await pages.crawl(pages.html("One."), "-new")


async def long_feed_entry(pages):
    await pages.feed(LONG)
    await pages.crawl(pages.html("One."))


async def short_feed_entry(pages):
    await pages.feed("Entry.")
    await pages.crawl(pages.html(LONG))


async def feed_entry_and_page_not_read(pages):
    await pages.feed("Entry.")
    await pages.crawl(pages.html(LONG), parser=pages.blind())


HISTORIES = (text_once, not_modified, text_changed_back, never_read, same_text_not_read_later, other_text_not_read_later,
             noindex_later, removed, canonical_moved, canonical_moved_back, canonical_moved_but_not_read,
             two_addresses_with_one_text, two_addresses_with_two_texts, second_address_not_read,
             another_address_has_the_new_url, long_feed_entry, short_feed_entry, feed_entry_and_page_not_read)
PARSERS = {
    "same parser": lambda pages: nullcontext(),
    "other text": lambda pages: pages.parser("extract_main_content", body="Other."),
    "other title": lambda pages: pages.parser("extract_metadata", title="Other"),
    "other author": lambda pages: pages.parser("extract_metadata", author="Ana"),
    "other canonical URL": lambda pages: pages.parser("extract_metadata", canonical_url_hint=pages.address("-new")),
    "no text": lambda pages: pages.blind(),
}


@pytest.mark.parametrize("today", PARSERS)
@pytest.mark.parametrize("history", HISTORIES, ids=lambda history: history.__name__)
async def test_preview_says_what_the_writer_would_save(site, monkeypatch, history, today):
    pages = Pages(site)
    await history(pages)
    replayed, read = {}, replay_module._read_again

    def noted(directory, stored):
        replayed[stored.target_id] = read(directory, stored)
        return replayed[stored.target_id]

    monkeypatch.setattr(replay_module, "_read_again", noted)
    with PARSERS[today](pages):
        # One list for each address, in the order of the addresses.
        previews = [results async for results in replay_all(site.factory, site.directory, cores=1)]
    assert len(previews) == len(replayed) > 0

    for results, (target_id, processed) in zip(previews, sorted(replayed.items())):
        outcomes = [result.outcome for result in results]
        async with site.factory() as session:
            count = select(func.count(DocumentVersion.id))
            before = await session.scalar(count)
            if processed.documents:
                await store_documents(session, processed.documents, source_id=site.source_id, crawl_target_id=target_id)
            added = await session.scalar(count) - before
            await session.rollback()
        # The writer would give the page this text. The preview leaves it to the other address or the feed.
        if {Outcome.OTHER_ADDRESS, Outcome.STRUCTURED} & set(outcomes):
            assert Outcome.CHANGED not in outcomes
        else:
            assert outcomes.count(Outcome.CHANGED) == added, results


def text_of(document):
    """What a document says, without who brought it and when."""
    metadata = {key: value for key, value in document.metadata_.items()
                if key not in ("acquisition_provenance", "content_source_id")}
    return (document.document_type, document.title, document.description, document.body, document.author,
            document.published_at, document.content_hash, metadata)


@pytest.mark.parametrize("today", PARSERS)
@pytest.mark.parametrize("history", HISTORIES, ids=lambda history: history.__name__)
async def test_apply_saves_what_the_writer_would_save(site, monkeypatch, history, today):
    pages = Pages(site)
    await history(pages)
    async with site.factory.begin() as session:
        await session.execute(update(DocumentVersion).values(extractor_version=0))
    replayed, read = {}, replay_module._read_again

    def noted(directory, stored):
        replayed[stored.target_id] = read(directory, stored)
        return replayed[stored.target_id]

    async def stored(session):
        return {document.canonical_url: document for document in await session.scalars(
            select(Document).where(Document.source_id == site.source_id).execution_options(populate_existing=True))}

    monkeypatch.setattr(replay_module, "_read_again", noted)
    with PARSERS[today](pages):
        async for _ in replay_all(site.factory, site.directory, cores=1): pass
        # What the writer would save for each address
        expected = {}
        for target_id, processed in replayed.items():
            async with site.factory() as session:
                if processed.documents:
                    await store_documents(session, processed.documents, source_id=site.source_id, crawl_target_id=target_id)
                expected[target_id] = {url: text_of(document) for url, document in (await stored(session)).items()}
                await session.rollback()
        async with site.factory() as session: before = await stored(session)
        rows = await site.rows()

        lists = [results async for results in replay_all(
            site.factory, site.directory, cores=1, save_session=site.factory.begin)]
        async with site.factory() as session: after = await stored(session)
        rows_after = await site.rows()
        again = [result async for results in replay_all(
            site.factory, site.directory, cores=1, save_session=site.factory.begin) for result in results]

    # A second run finds nothing to do.
    assert await site.rows() == rows_after and not any(result.saved for result in again)
    changed = set()
    for target_id, results in zip(sorted(replayed), lists, strict=True):
        for result in results:
            assert result.saved == result.to_save
            if result.outcome is Outcome.CHANGED: assert result.saved != bool(result.not_saved)
            if result.outcome is Outcome.CHANGED and result.saved:
                assert text_of(after[result.url]) == expected[target_id][result.url]
                changed.add(result.url)
    assert set(after) == set(before)
    for url, document in after.items():
        assert (document.updated_at > before[url].updated_at) == (url in changed)
        assert url in changed or text_of(document) == text_of(before[url])
        for name in ("last_seen_at", "is_available", "unavailable_at", "last_crawl_target_id", "source_id"):
            assert getattr(document, name) == getattr(before[url], name)
    assert len(rows_after["document_version"]) == len(rows["document_version"]) + len(changed)
    assert {table for table in rows if rows[table] != rows_after[table]} <= {"document", "document_version"}
