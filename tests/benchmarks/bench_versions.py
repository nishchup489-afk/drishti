"""Measure what page versions cost: finalize time, statements and disk space. Sends nothing to the network.

Usage (from the repository root), with folders of saved HTML pages:
    BENCH_DATABASE_URL=postgresql+asyncpg://.../name_with_test \
    python tests/benchmarks/bench_versions.py path/to/pages [more folders]

Each page is stored as new, and then visited again: unchanged, with one sentence
changed, and with only a "last updated" date changed. The database must be migrated,
disposable, and have "test" in its name. Only rows of the source bench-versions are
created, and removed by the next run. Sizes are the growth of the table and its
indexes, so take them from a fresh database.
"""
import argparse
import asyncio
import json
import os
import statistics
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from bench_safety import benchmark_database_url


def insert_text(html: bytes, text: str) -> bytes:
    """Put a paragraph at the end of the body, where a page's footer date would be."""
    head, end, tail = html.rpartition(b"</body>")
    return head + f"<p>{text}</p>".encode() + end + tail


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folders", type=Path, nargs="+")
    parser.add_argument("--pages", type=int, default=140, help="Use at most this many pages, spread over the folders")
    parser.add_argument("--rounds", type=int, default=4, help="Repeat each kind of later visit this many times")
    args = parser.parse_args()
    os.environ["DATABASE_URL"] = benchmark_database_url(os.environ["BENCH_DATABASE_URL"])
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

    from sqlalchemy import delete, event, insert, select, text, update
    from crawler.parser.parser import parse
    from crawler.processing import process
    from crawler.worker.jobs.utility import _finalize
    from db.core.session import SessionFactory, engine
    from db.models import CrawlAttempt, CrawlEvent, CrawlTarget, Document, Source

    lease = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(hours=1)
    async with SessionFactory() as session, session.begin():
        old = select(Source.id).where(Source.slug == "bench-versions")
        targets = select(CrawlTarget.id).where(CrawlTarget.source_id.in_(old))
        attempts = select(CrawlAttempt.id).where(CrawlAttempt.crawl_target_id.in_(targets))
        await session.execute(delete(CrawlEvent).where(CrawlEvent.attempt_id.in_(attempts)))
        await session.execute(delete(Document).where(Document.source_id.in_(old)))
        await session.execute(delete(CrawlAttempt).where(CrawlAttempt.id.in_(attempts)))
        await session.execute(delete(CrawlTarget).where(CrawlTarget.id.in_(targets)))
        await session.execute(delete(Source).where(Source.slug == "bench-versions"))
        source_id = await session.scalar(insert(Source).values(
            slug="bench-versions", name="Versions benchmark", kind="website", base_url="https://docs.example/",
            allowed_hosts=["docs.example"], crawl_interval_seconds=3600, is_enabled=True, config={},
        ).returning(Source.id))

    def read(number, html):
        parsed = parse(url=f"https://docs.example/{number}", content=html, content_type="text/html")
        return parsed, process(parsed)

    pages = []
    paths = sorted(path for folder in args.folders for path in folder.rglob("*.html"))
    for path in paths[::max(1, len(paths) // args.pages)][:args.pages]:
        html = path.read_bytes()
        if b"</body>" in html and len(read(len(pages), html)[1].documents) == 1:
            pages.append(html)
    async with SessionFactory() as session, session.begin():
        target_ids = list(await session.scalars(insert(CrawlTarget).values([
            {"source_id": source_id, "fetch_url": f"https://docs.example/{number}",
             "normalized_url": f"https://docs.example/{number}", "next_fetch_at": lease}
            for number in range(len(pages))]).returning(CrawlTarget.id)))

    statements = 0

    def count(*_):
        nonlocal statements
        statements += 1

    event.listen(engine.sync_engine, "before_cursor_execute", count)

    async def sizes():
        async with SessionFactory() as session, session.begin():
            exists = await session.scalar(text("SELECT to_regclass('document_version') IS NOT NULL"))
            if not exists:
                return 0, 0
            return (await session.execute(text(
                "SELECT pg_total_relation_size('document_version'), (SELECT count(*) FROM document_version)"))).one()

    report = {}

    async def visit(kind, change):
        """Finalize one visit of every page. Everything before finalize is prepared, not timed."""
        nonlocal statements
        async with SessionFactory() as session, session.begin():
            await session.execute(update(CrawlTarget).where(CrawlTarget.source_id == source_id)
                                  .values(state="leased", lease_until=lease))
            attempt_ids = list(await session.scalars(insert(CrawlAttempt).values(
                [{"crawl_target_id": id, "lease_until": lease} for id in target_ids]).returning(CrawlAttempt.id)))
        before = await sizes()
        row = report.setdefault(kind, {"ms": [], "statements": [], "bytes": 0, "versions": 0})
        for number, html in enumerate(pages):
            parsed, processed = read(number, change(html))
            statements, started = 0, time.perf_counter()
            result = await _finalize(
                session_factory=SessionFactory, target_id=target_ids[number], source_id=source_id,
                expected_lease_until=lease, attempt_id=attempt_ids[number], action="complete", outcome="success",
                message="Parsed", http_status=200, body_bytes=len(html), retry_after_seconds=None,
                interval_seconds=3600, parsed=parsed, processed=processed, targets=[], elapsed=0,
                fetched_at=datetime.now(timezone.utc))
            row["ms"].append((time.perf_counter() - started) * 1000)
            row["statements"].append(statements)
            assert result.documents_saved == 1
        after = await sizes()
        row["bytes"] += after[0] - before[0]
        row["versions"] += after[1] - before[1]

    # The first finalize also opens the connection and fills SQLAlchemy's caches.
    await visit("warm-up", lambda html: html)
    async with SessionFactory() as session, session.begin():
        await session.execute(delete(Document).where(Document.source_id == source_id))
    await visit("new", lambda html: html)
    for number in range(args.rounds):
        await visit("unchanged", lambda html: html if not number else insert_text(html, f"Sentence {number}."))
        await visit("changed", lambda html: insert_text(html, f"Sentence {number + 1}."))
    for number in range(args.rounds):
        moment = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(hours=7 * number)
        await visit("only a date changed", lambda html: insert_text(html, f"Last updated {moment:%d %B %Y %H:%M}"))

    async with SessionFactory() as session, session.begin():
        text_bytes = await session.scalar(text(
            "SELECT avg(octet_length(body)) FROM document WHERE source_id = :id"), {"id": source_id})
    await engine.dispose()
    del report["warm-up"]
    for row in report.values():
        times = sorted(row.pop("ms"))
        counts = row.pop("statements")
        size, versions = row.pop("bytes"), row["versions"]
        row.update(visits=len(times), ms_median=round(statistics.median(times), 2), ms_mean=round(statistics.mean(times), 2),
                   ms_p95=round(times[int(len(times) * 0.95)], 2), statements=sorted(set(counts)),
                   bytes_per_version=round(size / versions) if versions else None)
    print(json.dumps({"pages": len(pages), "body_text_bytes_per_page": round(text_bytes), **report}, indent=1))


if __name__ == "__main__":
    asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None)
