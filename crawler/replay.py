"""Read saved originals again with today's parser, for `drishti replay`. Saves only with --apply."""
from __future__ import annotations

import asyncio
from collections import Counter, defaultdict, deque
from collections.abc import AsyncIterator, Callable, Iterator, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from contextlib import AbstractAsyncContextManager, nullcontext
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from functools import partial
from itertools import batched
from math import ceil
from pathlib import Path

import httpx
from sqlalchemy import and_, func, not_, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from crawler._worker_processes import worker_processes
from crawler.frontier.scope import CrawlScope
from crawler.page_versions import NoVersions, find_document
from crawler.parser.parser import parse
from crawler.policy_and_politeness.robots_policy import RobotsDecision
from crawler.processing import EXTRACTOR_VERSION, ProcessedDocument, ProcessingResult, process
from crawler.raw_show import read_visit
from crawler.records import FetchRecord, StoredResponse
from crawler.worker.jobs.jobs import retry_deadlocked_finalization
from crawler.worker.jobs.resources import parse_resource
from crawler.writer.documents import confirm_versions, lock_documents, page_owned, save_replayed
from crawler.writer.raw_pages import RawRecordMissing
from db.models.crawl_attempt import CrawlAttempt
from db.models.crawler_frontier import CrawlTarget
from db.models.document_version import DocumentVersion
from db.models.documents import Document

OpenSession = Callable[[], AbstractAsyncContextManager[AsyncSession]]

_BATCH = 50
# Pages in one transaction of --apply. Crawlers wait for it if they bring one of these pages.
_SAVED_TOGETHER = 10
# The summary names at most this many pages for each outcome.
_MAX_LISTED = 20


class CannotReplay(Exception):
    """There is nothing to replay for this page. The message says why."""


class Outcome(Enum):
    """What came out for one page. The value is its line in the summary."""

    SAME = "same text"
    CHANGED = "would change"
    NO_TEXT = "no text to save, as when it was crawled"
    OTHER_ADDRESS = "not compared, because the saved text came from another address of the page"
    MISSING = "original deleted or missing"
    DAMAGED = "original damaged"
    REJECTED = "rejected by today's parser"
    REPLACED = "its address now brings another page"
    STRUCTURED = "text came from a feed or an API"


# The two lines that --apply shows instead of "would change"
_SAVED = "new text saved"
_NOT_SAVED = "new text not saved"
_NOT_READ = (Outcome.MISSING, Outcome.DAMAGED, Outcome.REJECTED, Outcome.REPLACED)


@dataclass(frozen=True, slots=True)
class Result:
    """The outcome for one page."""

    url: str
    outcome: Outcome
    # The newest visit that was parsed. Its answer was read again.
    visited_at: datetime
    reason: str = ""
    # Only for a page that would change: today's text. It has no version number.
    new: DocumentVersion | None = None
    # The saved text of a page with the same text or another one, if there is one
    old: DocumentVersion | None = None
    # Whether the saved text was read from the original that was read again now.
    same_original: bool = True
    # Whether --apply writes something: a new text, or that today's parser gives the same one
    to_save: bool = False
    # Why --apply does not save the text of a page that would change
    not_saved: str = ""
    # Set after it was written
    saved: bool = False


@dataclass(frozen=True, slots=True)
class Totals:
    """How many pages have an original to read, and how much is left out from the start."""

    pages: int
    without_original: int
    structured: int
    other_kinds: int


@dataclass(frozen=True, slots=True)
class _Page:
    target_id: int
    address: str
    # The newest visit that was parsed. It gives the headers and the final URL. None
    # only if the original was deleted.
    visit: CrawlAttempt | None
    # The visit that stored the body: an earlier one if the body has not changed since.
    source: CrawlAttempt

    def position(self) -> tuple:
        """Changes if the page is crawled again or a cleanup moves its record."""
        return tuple((attempt.id, attempt.warc_file, attempt.warc_offset)
                     for attempt in (self.visit, self.source) if attempt is not None)


@dataclass(frozen=True, slots=True)
class _Stored:
    """The text that a document has now."""

    url: str
    content_hash: str
    target_id: int | None
    from_page: bool
    version: DocumentVersion | None


# What today's parser makes of an original, or why there is nothing
type _Replayed = ProcessingResult | tuple[Outcome, str]


async def count_pages(session: AsyncSession) -> Totals:
    """Count what replay_all() will read, and what it cannot or should not read."""
    has_original = CrawlTarget.raw_attempt_id.is_not(None)
    return Totals(*(await session.execute(select(
        select(func.count(CrawlTarget.id)).where(CrawlTarget.kind == "page", has_original).scalar_subquery(),
        select(func.count(Document.id))
        .outerjoin(CrawlTarget, CrawlTarget.id == Document.last_crawl_target_id)
        .where(page_owned(), CrawlTarget.raw_attempt_id.is_(None)).scalar_subquery(),
        select(func.count(Document.id)).where(not_(page_owned())).scalar_subquery(),
        select(func.count(CrawlTarget.id)).where(CrawlTarget.kind != "page", has_original).scalar_subquery(),
    ))).one())


async def replay_one(
    open_session: OpenSession, directory: Path, normalized_url: str, *, save_session: OpenSession | None = None,
) -> Result:
    """Replay the newest original of one page. Raises NoVersions or CannotReplay.

    With save_session, the result is saved as in replay_all().
    """
    async with open_session() as session:
        target_id, canonical_url = await _find_target(session, normalized_url)
    async for results in _replay(open_session, directory, target_id, save_session=save_session):
        # An address that brings another page now also has a result for the page it brought before.
        return next((result for result in results if result.url == canonical_url), results[0])
    raise CannotReplay("This page was deleted a moment ago")


async def replay_all(
    open_session: OpenSession, directory: Path, *, cores: int, save_session: OpenSession | None = None,
) -> AsyncIterator[list[Result]]:
    """Replay the newest original of every page and yield the results, one page at a time.

    With more than one core, as many other processes read and parse the pages. The
    results and their order stay the same. A batch of pages has no session open while
    it is read and parsed. Raises BrokenProcessPool if one of the processes dies.

    With save_session, which opens a transaction that can write, results with to_save are
    saved before they are yielded. A few pages share a transaction, and a page is saved
    completely or not at all.
    """
    async for results in _replay(open_session, directory, cores=cores, save_session=save_session):
        yield results


async def _find_target(session: AsyncSession, normalized_url: str) -> tuple[int, str | None]:
    """Return the address that the text of a page came from, and the canonical URL of the page."""
    try:
        document_id, canonical_url = await find_document(session, normalized_url)
    except NoVersions:
        # A page without text can have an original too, and today's parser may find text in it.
        found = (await session.execute(
            select(CrawlTarget.id, CrawlTarget.kind)
            .where(CrawlTarget.normalized_url == normalized_url, CrawlTarget.raw_attempt_id.is_not(None))
            .order_by(CrawlTarget.kind != "page", CrawlTarget.id).limit(1))).one_or_none()
        if found is None:
            raise
        if found.kind != "page":
            raise CannotReplay("This is a feed, a sitemap or an API address. Only web pages are replayed") from None
        return found.id, None
    target_id, original_id, from_page = (await session.execute(
        select(CrawlTarget.id, CrawlTarget.raw_attempt_id, page_owned()).select_from(Document)
        .outerjoin(CrawlTarget, CrawlTarget.id == Document.last_crawl_target_id)
        .where(Document.id == document_id))).one()
    if not from_page:
        raise CannotReplay("The text of this page came from a feed or an API. Only web pages are replayed")
    if target_id is None or original_id is None:
        raise CannotReplay("This page has no original, because it was crawled before Drishti kept them")
    return target_id, canonical_url


async def _replay(
    open_session: OpenSession, directory: Path, target_id: int | None = None, *, cores: int = 1,
    save_session: OpenSession | None,
) -> AsyncIterator[list[Result]]:
    # With one batch at a time, most cores would be idle at its end. The limit also
    # bounds how many pages are in memory.
    at_once = 1 if cores == 1 else 2 + ceil(2 * cores / _BATCH)
    batches: deque[asyncio.Task[list[list[Result]]]] = deque()
    only = true() if target_id is None else CrawlTarget.id == target_id
    more = True
    with nullcontext() if cores == 1 else worker_processes(cores) as pool:
        try:
            while more or batches:
                if more and len(batches) < at_once:
                    async with open_session() as session:
                        pages = await _load_pages(session, only)
                    more = len(pages) == _BATCH
                    if pages:
                        only = CrawlTarget.id > pages[-1].target_id
                        batches.append(asyncio.create_task(
                            _replay_batch(open_session, save_session, directory, pages, pool)))
                    continue
                # On Windows, Ctrl+C is noticed only when something wakes the event loop.
                while not batches[0].done():
                    await asyncio.wait([batches[0]], timeout=0.2)
                for results in batches.popleft().result(): yield results
        finally:
            for batch in batches: batch.cancel()
            await asyncio.gather(*batches, return_exceptions=True)


async def _replay_batch(
    open_session: OpenSession, save_session: OpenSession | None, directory: Path, pages: Sequence[_Page],
    pool: ProcessPoolExecutor | None,
) -> list[list[Result]]:
    results = []
    while pages:
        replayed = await _read_pages(directory, pages, pool)
        async with open_session() as session:
            compared, moved = await _compare_pages(session, pages, replayed)
        if save_session is not None:
            to_save = [page for page in pages if any(result.to_save for result in compared.get(page.target_id, ()))]
            for group in batched(to_save, _SAVED_TOGETHER):
                saved, moved_later = await retry_deadlocked_finalization(partial(_save, save_session, group, replayed))
                moved += moved_later
                for page in group:
                    if page.target_id in saved:
                        compared[page.target_id] = saved[page.target_id]
                    else:
                        del compared[page.target_id]
        results += compared.values()
        # Crawled or moved since the first look, so the text and the original may not belong together.
        pages = moved
    return results


async def _compare_pages(
    session: AsyncSession, pages: Sequence[_Page], replayed: Mapping[int, _Replayed],
) -> tuple[dict[int, list[Result]], list[_Page]]:
    """Return the results by target ID, and the pages that must be read again."""
    before = {page.target_id: page.position() for page in pages}
    now = await _load_pages(session, CrawlTarget.id.in_(list(before)))
    steady = [page for page in now if page.position() == before[page.target_id]]
    documents = await _load_documents(session, steady, replayed)
    return ({page.target_id: list(_compare(page, replayed[page.target_id], documents)) for page in steady},
            [page for page in now if page.position() != before[page.target_id]])


async def _save(
    save_session: OpenSession, pages: Sequence[_Page], replayed: Mapping[int, _Replayed],
) -> tuple[dict[int, list[Result]], list[_Page]]:
    """Compare the pages again while no other writer can change them, and save what is still to save."""
    documents = {(page.target_id, document.canonical_url): document for page in pages
                 if isinstance(result := replayed[page.target_id], ProcessingResult) for document in result.documents}
    async with save_session() as session:
        await lock_documents(session, list(documents.values()))
        compared, moved = await _compare_pages(session, pages, replayed)
        confirmed = []
        for page in pages:
            results = compared.get(page.target_id, [])
            for number, result in enumerate(results):
                if not result.to_save:
                    continue
                assert result.old is not None and page.visit is not None
                if result.outcome is Outcome.SAME:
                    confirmed.append(result.old.id)
                else:
                    await save_replayed(
                        session, documents[page.target_id, result.url], crawl_attempt_id=page.visit.id,
                        # The date of a text from before versions existed can be later than its visit.
                        fetched_at=max(_downloaded_at(page.visit), result.old.fetched_at))
                results[number] = replace(result, saved=True)
        if confirmed:
            await confirm_versions(session, confirmed)
    return compared, moved


def _downloaded_at(visit: CrawlAttempt) -> datetime:
    finished = (visit.telemetry or {}).get("fetch_finished_at")
    return datetime.fromisoformat(finished) if finished else visit.started_at


async def _read_pages(
    directory: Path, pages: Sequence[_Page], pool: ProcessPoolExecutor | None,
) -> dict[int, _Replayed]:
    if pool is not None:
        loop = asyncio.get_running_loop()
        return dict(zip([page.target_id for page in pages], await asyncio.gather(
            *(loop.run_in_executor(pool, _read_again, directory, page) for page in pages))))
    replayed = {}
    for page in pages:
        replayed[page.target_id] = _read_again(directory, page)
        # Ctrl+C takes effect here.
        await asyncio.sleep(0)
    return replayed


async def _load_pages(session: AsyncSession, only) -> list[_Page]:
    source, visit, candidate = aliased(CrawlAttempt), aliased(CrawlAttempt), aliased(CrawlAttempt)
    # A 304 was never parsed. A 200 with the same body was parsed again, with its own headers.
    newest = (
        select(candidate.id)
        .where(candidate.crawl_target_id == CrawlTarget.id, candidate.http_status == 200,
               candidate.warc_file.is_not(None),
               or_(candidate.id == CrawlTarget.raw_attempt_id,
                   candidate.warc_refers_to_id == CrawlTarget.raw_attempt_id))
        .order_by(candidate.started_at.desc(), candidate.id.desc())
        .limit(1).correlate(CrawlTarget).scalar_subquery()
    )
    return [_Page(*row) for row in await session.execute(
        select(CrawlTarget.id, CrawlTarget.normalized_url, visit, source)
        .join(source, source.id == CrawlTarget.raw_attempt_id)
        .outerjoin(visit, visit.id == newest)
        .where(CrawlTarget.kind == "page", only)
        .order_by(CrawlTarget.id).limit(_BATCH))]


def _read_again(directory: Path, page: _Page) -> _Replayed:
    """Do with the stored answer what the crawler does with a downloaded one, or say why not."""
    if page.visit is None or page.source.warc_file is None:
        return Outcome.MISSING, "its original was deleted"
    # One bad page must not stop the others, so every error becomes a result.
    try:
        answer, body = read_visit(directory, page.visit, page.source)
    except RawRecordMissing as error:
        return Outcome.MISSING, str(error)
    except Exception as error:
        return Outcome.DAMAGED, str(error)
    try:
        fetched = _as_fetched(answer, body)
        return process(parse_resource(
            parser=parse, kind="page", fetched=fetched, content_type=fetched.headers.get("content-type", ""),
            # These only choose the links and feed entries to follow.
            allowed_hosts=(), scope=CrawlScope(), api_options={}, follow_entry_links=False, discover_sitemaps=False))
    except Exception as error:
        return Outcome.REJECTED, f"{type(error).__name__}: {error}"


def _as_fetched(answer: StoredResponse, body: bytes) -> FetchRecord:
    lines = (line.partition(b": ") for line in answer.head.split(b"\r\n")[1:])
    headers = [(name, value) for name, _, value in lines]
    return FetchRecord(
        decision=RobotsDecision.ALLOW, reason="", requested_url=answer.url, final_url=answer.url, status_code=200,
        # HTTPX joins repeated names and decodes the values, as it did for the crawler.
        headers=dict(httpx.Headers(headers)), body=body)


async def _load_documents(
    session: AsyncSession, pages: Sequence[_Page], replayed: Mapping[int, _Replayed],
) -> dict[str, _Stored]:
    """Return the documents that the pages would write or have written, by canonical URL."""
    urls = {url for page in pages for url in _saved_as(page)}
    urls |= {document.canonical_url for page in pages
             if isinstance(result := replayed[page.target_id], ProcessingResult) for document in result.documents}
    newest = (select(func.max(DocumentVersion.version_no)).where(DocumentVersion.document_id == Document.id)
              .correlate(Document).scalar_subquery())
    return {row[0]: _Stored(*row) for row in await session.execute(
        select(Document.canonical_url, Document.content_hash, Document.last_crawl_target_id, page_owned(),
               DocumentVersion)
        .outerjoin(DocumentVersion, and_(DocumentVersion.document_id == Document.id,
                                         DocumentVersion.version_no == newest))
        .where(or_(Document.canonical_url.in_(urls),
                   Document.last_crawl_target_id.in_([page.target_id for page in pages])))
        .order_by(Document.id))}


def _telemetry(page: _Page) -> dict:
    return (page.visit.telemetry if page.visit else None) or {}


def _saved_as(page: _Page) -> list[str]:
    """The canonical URLs under which the visit offered its text to the writer."""
    return [document["canonical_url"] for document in _telemetry(page).get("documents", ())]


def _compare(
    page: _Page, replayed: _Replayed, documents: Mapping[str, _Stored],
) -> Iterator[Result]:
    visited_at = (page.visit or page.source).started_at
    if not isinstance(replayed, ProcessingResult):
        outcome, reason = replayed
        yield Result(page.address, outcome, visited_at, reason)
        return
    saved_as = _saved_as(page)
    for skipped in replayed.skipped:
        outcome = Outcome.REJECTED if saved_as else Outcome.NO_TEXT
        yield Result(page.address, outcome, visited_at, skipped.details or str(skipped.reason))
    if not replayed.documents:
        return
    results = [_compare_document(document, page, saved_as, documents, visited_at) for document in replayed.documents]
    yield from results
    current = {result.url for result in results}
    for stored in documents.values():
        if stored.target_id == page.target_id and stored.from_page and stored.url not in current:
            yield Result(stored.url, Outcome.REPLACED, visited_at, f"now {results[0].url}")


def _compare_document(
    document: ProcessedDocument, page: _Page, saved_as: list[str], documents: Mapping[str, _Stored],
    visited_at: datetime,
) -> Result:
    url = document.canonical_url
    stored = documents.get(url)
    moved = False
    if stored is None and saved_as and url not in saved_as:
        # The text would get a new URL. It is compared with the text at the old one.
        url, stored, moved = saved_as[0], documents.get(saved_as[0]), True
    if stored is not None and not stored.from_page:
        return Result(url, Outcome.STRUCTURED, visited_at)
    own = stored is not None and stored.target_id == page.target_id
    # The crawl may have found no text in the newest original, or saved it under another URL.
    same_original = url in saved_as
    if stored is not None and not moved:
        # The writer adds a version under the same condition.
        if stored.content_hash == document.content_hash:
            version = stored.version
            return Result(url, Outcome.SAME, visited_at, old=version, to_save=(
                own and same_original and version is not None and _newest_parser(version) < EXTRACTOR_VERSION))
        # The saved text belongs to this address only if it was the last one to write it.
        if not own:
            return Result(url, Outcome.OTHER_ADDRESS, visited_at)
    old = stored.version if stored is not None and own else None
    reason = not_saved = ""
    if moved:
        reason, not_saved = f"would be saved as {document.canonical_url}", "its canonical URL is another one now"
    elif old is None:
        reason = not_saved = "has no saved text"
    elif not same_original:
        reason = not_saved = "the saved text is from an earlier original"
    elif _newest_parser(old) == EXTRACTOR_VERSION:
        not_saved = f"the text differs although the parser version is still {EXTRACTOR_VERSION}"
    elif _newest_parser(old) > EXTRACTOR_VERSION:
        not_saved = f"a newer parser than version {EXTRACTOR_VERSION} made the saved text"
    new = DocumentVersion(
        fetched_at=visited_at, content_hash=document.content_hash, title=document.title,
        description=document.description, body=document.body, extractor_version=EXTRACTOR_VERSION,
        metadata_={"headings": document.headings, "code_blocks": document.code_blocks})
    return Result(url, Outcome.CHANGED, visited_at, reason, new, old, same_original,
                  to_save=not not_saved, not_saved=not_saved)


def _newest_parser(version: DocumentVersion) -> int:
    """The newest parser version that is known to give this text, or 0."""
    return max(version.extractor_version or 0, version.confirmed_extractor_version or 0)


class Summary:
    """Counts the results of all pages and names some of them.

    With apply, it says what was saved. Without, it says what --apply would leave out.
    """

    def __init__(self, totals: Totals, *, apply: bool = False) -> None:
        self._totals = totals
        self._apply = apply
        self._counts: Counter[str] = Counter()
        self._not_saved: Counter[str] = Counter()
        self._listed: defaultdict[str, list[str]] = defaultdict(list)
        # Pages with the same text for which that was recorded
        self._confirmed = 0

    def add(self, result: Result) -> None:
        name, reason = result.outcome.value, result.reason
        if result.outcome is Outcome.SAME:
            self._confirmed += result.saved
        elif result.outcome is Outcome.CHANGED:
            if result.not_saved:
                self._not_saved[result.not_saved] += 1
            if self._apply:
                name, reason = (_SAVED, "") if result.saved else (_NOT_SAVED, reason or result.not_saved)
        self._counts[name] += 1
        listed = self._listed[name]
        if len(listed) < _MAX_LISTED:
            listed.append(result.url + (f" ({short(reason)})" if reason else ""))

    def text(self) -> str:
        """Write the counts, then the pages that changed or could not be replayed."""
        counts, totals = self._counts, self._totals
        # The first two numbers are shown even if they are zero.
        main = [Outcome.SAME.value, _SAVED if self._apply else Outcome.CHANGED.value]
        changed = [main[1], _NOT_SAVED] if self._apply else [main[1]]
        read = [(counts[name], name)
                for name in (main[0], *changed, Outcome.NO_TEXT.value, Outcome.OTHER_ADDRESS.value)]
        not_read = [(totals.without_original, "no original, because they were crawled before Drishti kept them"),
                    *((counts[outcome.value], outcome.value) for outcome in _NOT_READ)]
        skipped = [(totals.other_kinds, "feeds, sitemaps and API answers"),
                   (totals.structured, Outcome.STRUCTURED.value)]
        parts = [("Pages read again", read), ("Could not be replayed", not_read), ("Skipped", skipped)]
        if self._not_saved:
            title = "New text not saved, left to the next crawl" if self._apply else "New text that --apply would not save"
            parts.append((title, [(count, reason) for reason, count in self._not_saved.most_common()]))
        lines = []
        for title, rows in parts:
            lines.append(f"{title}: {sum(count for count, _ in rows):,}")
            lines += [f"{count:>9,}  {name}" for count, name in rows if count or name in main]
        for name in (*changed, *(outcome.value for outcome in _NOT_READ)):
            if listed := self._listed[name]:
                lines += ["", f"{name.capitalize()}:", *(f"  {line}" for line in listed)]
                if more := counts[name] - len(listed):
                    lines.append(f"  and {more:,} more")
        return "\n".join([*lines, "", self._closing()])

    def _closing(self) -> str:
        if not self._apply:
            return "This was a preview. Nothing was saved."
        saved, sentences = self._counts[_SAVED], []
        if saved:
            sentences.append(f"Saved a new version of {_pages(saved)}. The older versions are kept.")
        if self._confirmed:
            sentences.append(f"Noted for {_pages(self._confirmed)} that parser version {EXTRACTOR_VERSION} reads the same text.")
        return " ".join(sentences) or "Nothing had to be saved."


def _pages(count: int) -> str:
    return f"{count:,} page{'' if count == 1 else 's'}"


def short(reason: str) -> str:
    """Bound a reason, which can contain text of the page, to part of a line."""
    line = " ".join(reason.split())
    return line if len(line) <= 200 else line[:200] + "..."
