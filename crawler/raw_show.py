"""Find and read the stored response of a page for `drishti raw show`."""
from __future__ import annotations

from datetime import date, datetime, time, timezone
from pathlib import Path

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from crawler.records import RawRecord, StoredResponse
from crawler.writer.raw_pages import RawRecordError, read_raw_record
from db.models.crawl_attempt import CrawlAttempt
from db.models.crawler_frontier import CrawlTarget
from db.models.source import Source


class NoStoredPage(Exception):
    """The database has no stored response for this URL and time."""


def parse_at(value: str) -> datetime:
    """Read a date, which includes that whole day, or a timestamp. Both are UTC unless a zone is given."""
    try:
        moment = datetime.combine(date.fromisoformat(value), time.max)
    except ValueError:
        moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _utc_text(moment: datetime) -> str:
    """Write a time in full, so that it can be passed back to --at."""
    return moment.astimezone(timezone.utc).replace(tzinfo=None).isoformat() + "Z"


async def find_visit(
    session: AsyncSession, normalized_url: str, at: datetime | None = None,
) -> tuple[CrawlAttempt, CrawlAttempt]:
    """Return the newest visit to a URL, not later than at, and the visit that stored its body.

    Both are the same attempt unless the visit found the page unchanged. Raises
    NoStoredPage when there is nothing to read.
    """
    # The unique index on targets starts with the source, so go through the sources.
    visits = (
        select(CrawlAttempt)
        .join(CrawlTarget, CrawlTarget.id == CrawlAttempt.crawl_target_id)
        .join(Source, Source.id == CrawlTarget.source_id)
        .where(CrawlTarget.normalized_url == normalized_url)
        .order_by(CrawlAttempt.started_at.desc(), CrawlAttempt.id.desc())
        .limit(1)
    )
    until = visits if at is None else visits.where(CrawlAttempt.started_at <= at)
    visit = await session.scalar(until)
    if visit is None:
        targets, first = (await session.execute(
            select(func.count(CrawlTarget.id), func.min(CrawlAttempt.started_at))
            .select_from(Source)
            .join(CrawlTarget, CrawlTarget.source_id == Source.id)
            .outerjoin(CrawlAttempt, CrawlAttempt.crawl_target_id == CrawlTarget.id)
            .where(CrawlTarget.normalized_url == normalized_url)
        )).one()
        if not targets:
            raise NoStoredPage(f"Drishti does not know this URL: {normalized_url}")
        if first is None:
            raise NoStoredPage(f"This URL is queued but was never visited: {normalized_url}")
        raise NoStoredPage(f"No visit at or before that time. The first one was at {_utc_text(first)}")

    if visit.warc_file is None:
        result = visit.outcome or "not finished"
        if visit.http_status is not None:
            result += f", HTTP {visit.http_status}"
        original = aliased(CrawlAttempt)
        older = await session.scalar(
            until.outerjoin(original, original.id == CrawlAttempt.warc_refers_to_id)
            .where(CrawlAttempt.warc_file.is_not(None),
                   or_(CrawlAttempt.warc_refers_to_id.is_(None), original.warc_file.is_not(None))))
        hint = f"Try --at {_utc_text(older.started_at)}" if older else "No earlier visit has one either"
        # Only a cleanup clears the pointer and leaves the digest.
        state = "has no stored copy" if visit.payload_digest is None else "had a copy that is no longer stored"
        raise NoStoredPage(f"The visit at {_utc_text(visit.started_at)} ({result}) {state}. {hint}")

    if visit.warc_refers_to_id is None:
        return visit, visit
    source = await session.get(CrawlAttempt, visit.warc_refers_to_id)
    if source is None or source.warc_file is None:
        raise NoStoredPage(
            f"The visit at {_utc_text(visit.started_at)} found the page unchanged, "
            "but the earlier copy it refers to is no longer stored"
        )
    return visit, source


def read_visit(directory: Path, visit: CrawlAttempt, source: CrawlAttempt) -> tuple[StoredResponse, bytes]:
    """Return the response of a visit and its body, which comes from source. Raises RawRecordError."""
    digest = visit.payload_digest or ""
    answer = _read(directory, visit, digest, revisit=visit is not source)
    return answer, answer.body if visit is source else _read(directory, source, digest, revisit=False).body


def _read(directory: Path, attempt: CrawlAttempt, digest: str, *, revisit: bool) -> StoredResponse:
    stored = read_raw_record(directory, RawRecord.model_validate({
        "warc_file": attempt.warc_file, "warc_offset": attempt.warc_offset,
        "warc_length": attempt.warc_length, "payload_digest": digest, "revisit": revisit,
    }))
    # Two visits can have the same body, so the digest alone does not prove that
    # this is the record of this visit. Its URL and time do.
    fetched = attempt.telemetry or {}
    if (
        fetched.get("final_url", stored.url) != stored.url
        or datetime.fromisoformat(fetched.get("fetch_finished_at", stored.warc_date))
        != datetime.fromisoformat(stored.warc_date)
    ):
        raise RawRecordError(f"{attempt.warc_file} holds the record of another visit at this position")
    return stored


def terminal_text(content: bytes) -> str:
    """Make untrusted bytes safe to print: control and invisible characters become escapes."""
    text = content.decode("utf-8", "backslashreplace").replace("\r\n", "\n")
    return "".join(
        char if char.isprintable() or char in "\n\t\xa0" else char.encode("unicode_escape").decode("ascii")
        for char in text
    )


def describe(answer: StoredResponse, body: bytes, visit: CrawlAttempt, source: CrawlAttempt) -> str:
    """Say which visit is shown, where its body comes from, and what the server answered."""
    origin = "this visit"
    if visit is not source:
        origin = f"the visit at {_utc_text(source.started_at)} (attempt {source.id}); the page had not changed"
    return terminal_text("\n".join([
        f"URL:    {answer.url}",
        f"Visit:  {_utc_text(visit.started_at)} (attempt {visit.id})",
        f"Body:   {len(body):,} bytes from {origin}",
        f"Record: {visit.warc_file}, byte {visit.warc_offset}",
        "",
    ]).encode() + b"\n" + answer.head)
