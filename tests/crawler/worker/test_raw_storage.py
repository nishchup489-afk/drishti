"""Follow a stored page back to its exact response, through the real job and PostgreSQL.

Needs TEST_DATABASE_URL: a migrated, dedicated database with "test" in its name.
"""
import asyncio
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
import typer.testing
from warcio.archiveiterator import ArchiveIterator

import crawler.policy_and_politeness.policy_coordinator as policy_module
from crawler import monitor
from crawler.frontier.repository import enqueue_targets
from crawler.policy_and_politeness.politeness_policy import PolitenessManager
from crawler.policy_and_politeness.robots_policy import RobotsDecision, RobotsPolicyResult
from crawler.worker.jobs import utility
from crawler.worker.jobs.jobs import process_job
from crawler.writer.raw_pages import RawPageWriter
from db.models.crawl_attempt import CrawlAttempt
from db.models.crawler_frontier import CrawlTarget
from db.models.documents import Document
from db.models.source import Source
from db.schemas.crawler_frontier import CrawlTargetCreate, CrawlTargetRead
from tests.http_doubles import fetch_result, one_hop_response

HTML = {"Content-Type": "text/html", "ETag": '"1"'}
TEXT = "A Python generator yields one value at a time, so a long file needs little memory."
FULL_PERIOD = timedelta(days=15)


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


async def test_pointer_leads_to_the_exact_body_and_repeated_headers(site):
    headers = [("Content-Type", "text/html"), ("Set-Cookie", "a=1"), ("Set-Cookie", "b=2")]
    result, attempt, target = await site.crawl(ok(headers=headers))
    assert result.documents_saved == 1
    kind, warc, http, body = site.record(attempt)
    assert (kind, http, body) == ("response", headers, page())
    assert warc["WARC-Target-URI"] == site.url and warc["WARC-Payload-Digest"] == attempt.payload_digest
    assert target.raw_attempt_id == attempt.id and target.last_full_fetch_at == target.last_fetched_at
    assert attempt.warc_refers_to_id is None


@pytest.mark.parametrize(("second", "outcome", "restarts_period"), [
    (NOT_MODIFIED, "not_modified", False), (ok(), "success", True),
], ids=["304", "identical-200"])
async def test_same_content_stores_a_revisit_that_leads_to_the_original(site, second, outcome, restarts_period):
    _, original, before = await site.crawl(ok())
    result, attempt, target = await site.crawl(second)
    assert site.sent == ['"1"'] and result.outcome == outcome
    assert site.record(attempt)[0] == "revisit"
    assert attempt.warc_refers_to_id == target.raw_attempt_id == original.id
    assert site.record(original)[3] == page()
    assert (target.last_full_fetch_at > before.last_full_fetch_at) == restarts_period


async def test_changed_bytes_with_the_same_text_are_a_new_original(site):
    _, first, _ = await site.crawl(ok())
    result, attempt, target = await site.crawl(ok(page(build="2")))
    assert attempt.telemetry["documents"][0]["decision"] == "unchanged"
    assert target.raw_attempt_id == attempt.id != first.id
    assert site.record(attempt)[3] == page(build="2")


@pytest.mark.parametrize(("age", "sent"), [
    (FULL_PERIOD, None), (FULL_PERIOD - timedelta(minutes=1), '"1"'),
], ids=["15-days", "just-under"])
async def test_a_304_does_not_extend_the_period(site, age, sent):
    await site.crawl(ok())
    await site.set_target(last_full_fetch_at=func.clock_timestamp() - age + timedelta(minutes=2))
    await site.crawl(NOT_MODIFIED)
    assert site.sent == ['"1"']
    # Two minutes pass.
    await site.set_target(last_full_fetch_at=CrawlTarget.last_full_fetch_at - timedelta(minutes=2))
    await site.crawl(ok())
    assert site.sent == [sent]


@pytest.mark.parametrize("missing", ["raw_attempt_id", "last_full_fetch_at"])
async def test_validators_are_withheld_without_a_full_copy(site, missing):
    await site.crawl(ok())
    await site.set_target(**{missing: None})
    await site.crawl(ok())
    assert site.sent == [None]


@pytest.mark.parametrize("missing", [True, False], ids=["missing", "damaged"])
@pytest.mark.parametrize("body", [page(), page(build="2")], ids=["same-bytes", "new-bytes"])
async def test_page_with_an_unusable_original_is_downloaded_in_full(site, missing, body):
    _, original, _ = await site.crawl(ok())
    site.writer.close()
    if missing:
        (site.directory / original.warc_file).unlink()
    else:
        site.damage(original)

    result, attempt, target = await site.crawl(ok(body))
    assert site.sent == [None] and result.outcome == "success"
    assert target.raw_attempt_id == attempt.id and attempt.warc_refers_to_id is None
    assert site.record(attempt)[3] == body

    # The new copy is good, so validators are sent again.
    await site.crawl(NOT_MODIFIED)
    assert site.sent == ['"1"']


async def test_304_whose_original_disappeared_meanwhile_leads_to_a_full_download(site):
    _, original, _ = await site.crawl(ok())
    site.writer.close()

    async def lose_the_file():
        (site.directory / original.warc_file).unlink()
        return NOT_MODIFIED

    result, attempt, target = await site.crawl(lose_the_file)
    assert site.sent == ['"1"']
    assert result.outcome == "not_modified" and attempt.warc_file is None
    assert target.last_full_fetch_at is None

    _, attempt, target = await site.crawl(ok())
    assert site.sent == [None]
    assert target.raw_attempt_id == attempt.id and site.record(attempt)[3] == page()


async def test_failed_write_stores_no_document_and_retries_later(site, tmp_path):
    blocked = tmp_path / "not-a-folder"
    blocked.write_bytes(b"")
    result, attempt, target = await site.crawl(ok(), writer=RawPageWriter(blocked))
    assert result.outcome == attempt.outcome == "failed"
    assert attempt.telemetry["error_category"] == "persistence" and attempt.warc_file is None
    assert (target.state, target.failure_count, target.raw_attempt_id, target.etag) == ("queued", 1, None, None)
    assert target.next_fetch_at > datetime.now(timezone.utc) and await site.documents() == 0

    result, _, target = await site.crawl(ok())
    assert result.documents_saved == 1 and target.failure_count == 0


async def test_replayed_finalize_fetches_and_writes_once(site, monkeypatch):
    calls, real_finish = [], utility.finish_attempt

    async def deadlock_once(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            deadlock = Exception("deadlock detected")
            deadlock.sqlstate = "40P01"
            raise DBAPIError("UPDATE", {}, deadlock)
        return await real_finish(*args, **kwargs)

    monkeypatch.setattr(utility, "finish_attempt", deadlock_once)
    result, attempt, target = await site.crawl(ok())
    assert len(calls) == 2 and len(site.sent) == 1 and result.documents_saved == 1
    assert site.record_types() == ["response", "request"]
    assert target.raw_attempt_id == attempt.id and site.record(attempt)[3] == page()


@pytest.mark.parametrize("status", [403, 404, 429, 500])
async def test_error_answers_are_not_stored_and_keep_the_newest_copy(site, status):
    _, original, _ = await site.crawl(ok())
    _, attempt, target = await site.crawl(one_hop_response(status, {}))
    assert attempt.warc_file is None and target.raw_attempt_id == original.id
    assert site.record_types() == ["response", "request"]


async def test_only_the_last_hop_of_a_redirect_is_stored(site):
    _, attempt, _ = await site.crawl(one_hop_response(302, {"Location": "/docs/moved"}), ok())
    assert site.record_types() == ["response", "request"]
    assert site.record(attempt)[1]["WARC-Target-URI"] == "https://example.com/docs/moved"


async def test_source_disabled_during_the_fetch_saves_no_pointer(site):
    async def disable_then_answer():
        async with site.factory() as session, session.begin():
            await session.execute(update(Source).where(Source.id == site.source_id).values(is_enabled=False))
        return ok()

    _, attempt, target = await site.crawl(disable_then_answer)
    assert target.state == "disabled"
    assert attempt.warc_file is None and target.raw_attempt_id is None


async def test_attempt_with_the_newest_copy_cannot_be_deleted(site):
    _, original, _ = await site.crawl(ok())
    with pytest.raises(IntegrityError):
        async with site.factory() as session, session.begin():
            await session.execute(delete(CrawlAttempt).where(CrawlAttempt.id == original.id))


@pytest.mark.parametrize(("age", "sent"), [
    (FULL_PERIOD, None), (FULL_PERIOD - timedelta(microseconds=1), '"1"'),
], ids=["exactly-15-days", "one-microsecond-less"])
async def test_exact_end_of_the_period(monkeypatch, tmp_path, age, sent):
    """PostgreSQL's clock cannot be stopped, so a double answers the claim check."""
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock

    from crawler.worker.jobs import jobs

    now = datetime.now(timezone.utc)
    writer = RawPageWriter(tmp_path)
    original = writer.write(fetch_result(
        RobotsDecision.ALLOW, "Fetched", "https://example.com/docs", "https://example.com/docs",
        status_code=200, headers=HTML, body=page()), None)
    writer.close()
    target = SimpleNamespace(
        id=1, source_id=1, fetch_url="https://example.com/docs", state="leased", kind="page", depth=0,
        lease_until=now + timedelta(minutes=5), last_fetched_at=now, etag='"1"', last_modified_at=None,
        last_full_fetch_at=now - age)

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False
        @asynccontextmanager
        async def begin(self): yield self
        async def execute(self, query):
            return SimpleNamespace(one_or_none=lambda: (
                target, now, original.warc_file, original.warc_offset, original.warc_length, original.payload_digest))
        def add(self, item): pass
        async def get(self, model, key):
            return SimpleNamespace(is_enabled=True, allowed_hosts=["example.com"], crawl_interval_seconds=60, config={})

    fetch = AsyncMock(side_effect=RuntimeError("stop after the request"))
    monkeypatch.setattr(jobs.PolicyCoordinator, "fetch", fetch)
    for name in ("checkpoint_batch", "_finalize"):
        monkeypatch.setattr(jobs, name, AsyncMock())
    monkeypatch.setattr(jobs, "start_attempt", AsyncMock(return_value=1))
    await jobs.process_job(target, politeness_manager=object(), session_factory=Session, raw_writer=writer)
    assert fetch.call_args.kwargs["if_none_match"] == sent


@pytest_asyncio.fixture
async def show(site, monkeypatch):
    """Run `drishti raw show` on the test database and the site's WARC folder."""
    engine = create_async_engine(os.environ["TEST_DATABASE_URL"], poolclass=NullPool)
    monkeypatch.setattr(monitor, "engine", engine)
    monkeypatch.setattr(monitor, "SessionFactory", async_sessionmaker(engine, expire_on_commit=False))
    monkeypatch.setattr(monitor, "WARC_DIRECTORY", site.directory)

    async def run(*options, url=site.url):
        # The command starts its own event loop, which needs a thread of its own.
        return await asyncio.to_thread(typer.testing.CliRunner().invoke, monitor.app, ["raw", "show", url, *options])

    return run


def utc(moment):
    return moment.astimezone(timezone.utc).isoformat()


async def test_show_prints_only_the_body_to_stdout(site, show):
    body = page(build="\r\n\x00\x1b[2J") + b"\xff\r\n"
    _, attempt, _ = await site.crawl(ok(body, [("Content-Type", "text/html"), ("Set-Cookie", "a=1"),
                                               ("Set-Cookie", "b=\x1b[2J")]))
    # The frontier's normalization ignores the host's case, the default port and the fragment.
    result = await show(url=site.url.replace("example.com", "EXAMPLE.com:443") + "#part")
    assert result.exit_code == 0 and result.stdout_bytes == body
    assert f"attempt {attempt.id}" in result.stderr and "bytes from this visit" in result.stderr
    assert "Set-Cookie: a=1\nSet-Cookie: b=\\x1b[2J\n" in result.stderr and "\x1b" not in result.stderr


async def test_show_output_saves_the_exact_body_to_a_new_file_only(site, show, tmp_path):
    await site.crawl(ok(page(build="\r\n")))
    file = tmp_path / "page.html"
    result = await show("--output", str(file))
    assert result.exit_code == 0 and result.stdout_bytes == b"" and file.read_bytes() == page(build="\r\n")
    file.write_bytes(b"mine")
    result = await show("--output", str(file))
    assert result.exit_code == 1 and "Cannot write" in result.stderr and file.read_bytes() == b"mine"


async def test_show_escapes_control_characters_on_a_terminal(site, show, monkeypatch):
    await site.crawl(ok("<p>caf\u00e9\ttab\u00a0\r\nred\x1b[31m\x9b2J\u202e\r\x07</p>".encode() + b"\xff"))
    monkeypatch.setattr(typer.testing._NamedTextIOWrapper, "isatty", lambda self: True, raising=False)
    result = await show()
    assert result.stdout_bytes.decode().replace("\r\n", "\n") == (
        "<p>caf\u00e9\ttab\u00a0\nred\\x1b[31m\\x9b2J\\u202e\\r\\x07</p>\\xff\n")


@pytest.mark.parametrize("second", [NOT_MODIFIED, ok()], ids=["304", "identical-200"])
async def test_show_follows_a_revisit_and_names_the_visit_with_the_body(site, show, second):
    _, original, _ = await site.crawl(ok())
    _, attempt, _ = await site.crawl(second)
    result = await show()
    assert result.exit_code == 0 and result.stdout_bytes == page()
    assert f"(attempt {attempt.id})" in result.stderr
    assert f"(attempt {original.id}); the page had not changed" in result.stderr


async def test_show_at_selects_the_newest_visit_up_to_that_time(site, show):
    days = [datetime(2026, 1, day, 12, tzinfo=timezone.utc) for day in (1, 3)]
    for number, day in enumerate(days):
        _, attempt, _ = await site.crawl(ok(page(build=str(number))))
        await site.set_attempt(attempt, started_at=day)
    for at, build in (
        ("2026-01-01", "0"), ("2026-01-02", "0"), ("2026-01-03T11:59:59", "0"), ("2026-01-03T12:00:00Z", "1"),
        ("2026-01-03T12:30:00+01:00", "0"), ("2026-01-03", "1"),
    ):
        assert (await show("--at", at)).stdout_bytes == page(build=build), at
    result = await show("--at", "2025-12-31")
    assert result.exit_code == 1 and result.stdout_bytes == b""
    assert "No visit at or before that time. The first one was at 2026-01-01T12:00:00Z" in result.stderr


async def test_show_explains_a_visit_without_a_copy(site, show):
    result = await show()
    assert result.exit_code == 1 and "queued but was never visited" in result.stderr
    result = await show(url=site.url + "/unknown")
    assert result.exit_code == 1 and "does not know this URL" in result.stderr

    _, failed, _ = await site.crawl(one_hop_response(500, {}))
    result = await show()
    assert result.exit_code == 1 and "HTTP 500) has no stored copy. No earlier visit" in result.stderr

    _, stored, _ = await site.crawl(ok())
    await site.crawl(one_hop_response(500, {}))
    result = await show()
    hint = result.stderr.split("Try --at ")[1].strip()
    assert result.exit_code == 1 and datetime.fromisoformat(hint) == stored.started_at
    assert (await show("--at", hint)).stdout_bytes == page()


@pytest.mark.parametrize(("arguments", "message"), [
    (["--at", "yesterday"], "Use a date like"), (["--at", "0001-01-01T00:00:00+10:00"], "Use a date like"),
])
async def test_show_rejects_an_unclear_time(show, arguments, message):
    result = await show(*arguments)
    assert result.exit_code == 2 and message in result.stderr


async def test_show_rejects_a_malformed_url(show):
    result = await show(url="ftp://example.com/docs")
    assert result.exit_code == 2 and "Only HTTP and HTTPS" in result.stderr


async def test_show_never_prints_a_damaged_page_but_still_reads_its_neighbour(site, show):
    _, first, _ = await site.crawl(ok())
    _, second, _ = await site.crawl(ok(page(build="2")))
    assert first.warc_file == second.warc_file
    site.writer.close()
    site.damage(first)
    result = await show("--at", utc(first.started_at))
    assert result.exit_code == 1 and result.stdout_bytes == b"" and "is damaged" in result.stderr
    assert (await show()).stdout_bytes == page(build="2")


async def test_show_refuses_the_record_of_another_visit_with_the_same_body(site, show):
    _, first, _ = await site.crawl(ok())
    await site.set_target(raw_attempt_id=None)
    _, second, _ = await site.crawl(ok())
    assert first.payload_digest == second.payload_digest and second.warc_refers_to_id is None
    await site.set_attempt(second, warc_offset=first.warc_offset, warc_length=first.warc_length)
    result = await show()
    assert result.exit_code == 1 and result.stdout_bytes == b"" and "record of another visit" in result.stderr


async def test_show_refuses_an_original_with_another_body_than_the_revisit(site, show):
    _, first, _ = await site.crawl(ok())
    _, second, _ = await site.crawl(ok(page(build="2")))
    _, revisit, _ = await site.crawl(NOT_MODIFIED)
    assert revisit.warc_refers_to_id == second.id
    await site.set_attempt(revisit, warc_refers_to_id=first.id)
    result = await show()
    assert result.exit_code == 1 and result.stdout_bytes == b"" and "another record" in result.stderr


async def test_show_reports_a_revisit_whose_original_was_deleted(site, show):
    _, original, _ = await site.crawl(ok())
    await site.crawl(NOT_MODIFIED)
    await site.set_attempt(original, warc_file=None, warc_offset=None, warc_length=None)
    result = await show()
    assert result.exit_code == 1 and "no longer stored" in result.stderr


async def test_show_reports_a_database_error(show, monkeypatch):
    def refuse():
        raise ConnectionRefusedError

    monkeypatch.setattr(monitor, "SessionFactory", refuse)
    result = await show()
    assert result.exit_code == 1 and "Database read failed" in result.stderr
