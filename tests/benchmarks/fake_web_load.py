"""Crawl load test against a fake web. Sends nothing to the network.

Runs real crawler worker processes (claim, policy, parse, process, finalize)
against PostgreSQL, with DNS and HTTP replaced by an in-process fake. Every fake
request start and end is logged, then merged across processes to measure the
true aggregate rate and every per-host politeness violation.

Usage (from the repository root; no PYTHONPATH needed):
    BENCH_DATABASE_URL=postgresql+asyncpg://.../name_with_test \
    python tests/benchmarks/fake_web_load.py --workers 4 --concurrency 20 \
        --hosts 20 --pages 300 --gap 0.5 --latency-ms 80 --seconds 30
    python tests/benchmarks/fake_web_load.py --balanced --hosts 400 --pages 125 --latency-ms 500 --seconds 40
    python tests/benchmarks/fake_web_load.py --recrawl --hosts 40 --pages 10 --concurrency 20 --seconds 20

--recrawl makes every page due again after the first pass and crawls the same
unchanged web once more. The report then compares the body bytes of the passes.

The database must be migrated, disposable, and have "test" in its name. Only
rows of sources named fakeweb-* are created and removed.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import random
import selectors
import statistics
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from functools import partial
from pathlib import Path
from urllib.parse import urlsplit
from bench_safety import benchmark_database_url

# Mirrors config.crawler.RUN_MODES; the parser is built before the repository is importable.
RUN_MODE_NAMES = ("balanced", "low-end", "polite", "slow-sites", "focused", "max", "dev")

WORDS = ("async await python rust kernel socket buffer thread module package index query "
         "vector cache schema lexer parser token stream router client server deploy").split()


def page_html(url: str) -> bytes:
    rng = random.Random(url)
    body = " ".join(rng.choices(WORDS, k=400))
    return (f"<html lang=en><head><title>{url}</title></head><body><main><h1>{url}</h1>"
            f"<p>{body}</p></main></body></html>").encode()


class FakeFetcher:
    """One-hop fetcher that logs when each request really starts and ends."""

    def __init__(self, log_path: str, latency: float, throttle_every: int) -> None:
        self.log = open(f"{log_path}.{os.getpid()}", "w", buffering=1, encoding="utf8")
        self.latency = latency
        self.throttle_every = throttle_every
        self.count = 0

    async def fetch_once(self, *, url, approved_ips, max_body_bytes, timeout_seconds, user_agent,
                         if_none_match=None, if_modified_since=None):
        from tests.http_doubles import one_hop_response

        started = time.time()
        await asyncio.sleep(self.latency * random.uniform(0.5, 1.5))
        path = urlsplit(url).path
        self.count += 1
        if self.throttle_every and self.count % self.throttle_every == 0:
            response = one_hop_response(429, {"retry-after": "3"}, b"")
        elif path == "/robots.txt":
            response = one_hop_response(200, {"content-type": "text/plain"}, b"User-agent: *\nAllow: /\n")
        else:
            body = page_html(url)
            etag = f'"{hashlib.sha256(body).hexdigest()}"'
            response = (one_hop_response(304, {"etag": etag}) if if_none_match == etag
                        else one_hop_response(200, {"content-type": "text/html", "etag": etag}, body))
        self.log.write(json.dumps({"host": urlsplit(url).hostname, "start": started, "end": time.time(),
                                   "status": response.status_code, "bytes": len(response.body),
                                   "page": path != "/robots.txt"}) + "\n")
        return response


async def seed(args) -> None:
    from sqlalchemy import delete, select, update
    from db.core.session import SessionFactory, engine
    from db.models import Document
    from db.models.crawl_attempt import CrawlAttempt
    from db.models.crawl_monitor import CrawlEvent
    from db.models.crawler_frontier import CrawlTarget
    from db.models.source import Source
    from db.schemas.crawler_frontier import CrawlTargetCreate
    from crawler.frontier.repository import enqueue_targets

    async with SessionFactory() as session, session.begin():
        old = select(Source.id).where(Source.slug.like("fakeweb-%"))
        targets = select(CrawlTarget.id).where(CrawlTarget.source_id.in_(old))
        attempts = select(CrawlAttempt.id).where(CrawlAttempt.crawl_target_id.in_(targets))
        await session.execute(delete(CrawlEvent).where(CrawlEvent.attempt_id.in_(attempts)))
        await session.execute(delete(Document).where(Document.source_id.in_(old)))
        await session.execute(delete(CrawlAttempt).where(CrawlAttempt.id.in_(attempts)))
        await session.execute(delete(CrawlTarget).where(CrawlTarget.id.in_(targets)))
        await session.execute(delete(Source).where(Source.id.in_(old)))
        await session.execute(update(Source).values(is_enabled=False))

    for number in range(args.hosts):
        host = f"h{number}.fakeweb.example"
        async with SessionFactory() as session, session.begin():
            source = Source(slug=f"fakeweb-{number}", name=host, kind="website",
                            base_url=f"https://{host}/", allowed_hosts=[host],
                            crawl_interval_seconds=86_400, is_enabled=True,
                            config={"max_depth": 3, "max_pages": args.pages * 2,
                                    "discover_sitemaps": False})
            session.add(source)
            await session.flush()
            urls = [f"https://{host}/p/{i}" for i in range(args.pages)]
            await enqueue_targets(session, [
                CrawlTargetCreate(source_id=source.id, fetch_url=url, normalized_url=url)
                for url in urls
            ], max_pages=args.pages * 2)
    await engine.dispose()


async def make_pages_due() -> None:
    from sqlalchemy import func, select, update
    from db.core.session import SessionFactory, engine
    from db.models.crawler_frontier import CrawlTarget
    from db.models.source import Source

    async with SessionFactory() as session, session.begin():
        await session.execute(update(CrawlTarget).where(
            CrawlTarget.state == "queued",
            CrawlTarget.source_id.in_(select(Source.id).where(Source.slug.like("fakeweb-%"))),
        ).values(next_fetch_at=func.now()))
    await engine.dispose()


async def worker(args) -> int:
    import crawler.policy_and_politeness.policy_coordinator as coordinator
    from sqlalchemy import event

    from crawler.worker import runner
    from crawler.writer.raw_pages import RawPageWriter
    from db.core.session import engine

    statements = 0

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def count_statement(*_):
        nonlocal statements
        statements += 1

    async def fake_dns(self, url):
        return ["93.184.216.34"]

    coordinator.PolicyCoordinator._approved_ips = fake_dns
    fetcher = FakeFetcher(args.log, args.latency_ms / 1000, args.throttle_every)
    config = runner.RunnerConfig(batch_size=args.batch_size, concurrency=args.concurrency,
                                 forever=True, poll_seconds=args.poll_seconds)
    if hasattr(runner, "build_job_handler"):
        handler = runner.build_job_handler(min_interval_seconds=args.gap, fetcher=fetcher,
                                           raw_writer=RawPageWriter(Path(args.warc)))
    else:  # baseline: the in-process limiter
        from crawler.policy_and_politeness.politeness_policy import PolitenessManager
        manager = PolitenessManager(max_concurrent_per_host=1, min_interval_seconds=args.gap)
        handler = partial(runner.load_job_handler(), politeness_manager=manager, fetcher=fetcher)
    try:
        await asyncio.wait_for(runner.run_worker(config=config, job_handler=handler), args.seconds)
    except TimeoutError:
        pass
    finally:
        await engine.dispose()
        fetcher.log.close()
        Path(args.log).with_name(f"worker-{os.getpid()}.json").write_text(
            json.dumps({"pid": os.getpid(), "peak_rss_bytes": peak_rss_bytes(),
                        "sql_statements": statements}),
            encoding="utf-8",
        )
    return 0


def peak_rss_bytes() -> int | None:
    if sys.platform != "win32":
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return peak if sys.platform == "darwin" else peak * 1024

    import ctypes
    from ctypes import wintypes

    class ProcessMemoryCounters(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("page_faults", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in (
                "peak_working_set", "working_set", "peak_paged_pool", "paged_pool",
                "peak_nonpaged_pool", "nonpaged_pool", "pagefile", "peak_pagefile",
            )
        ]

    current_process = ctypes.windll.kernel32.GetCurrentProcess
    current_process.restype = wintypes.HANDLE
    memory_info = ctypes.windll.psapi.GetProcessMemoryInfo
    memory_info.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessMemoryCounters), wintypes.DWORD)
    memory_info.restype = wintypes.BOOL
    counters = ProcessMemoryCounters(size=ctypes.sizeof(ProcessMemoryCounters))
    if not memory_info(current_process(), ctypes.byref(counters), counters.size):
        return None
    return counters.peak_working_set


def summarize(log_path: str, args, seconds: float) -> dict:
    rows = [json.loads(line) for path in Path(log_path).parent.glob(Path(log_path).name + ".*")
            for line in path.read_text(encoding="utf8").splitlines() if line.endswith("}")]
    by_host = defaultdict(list)
    for row in rows:
        by_host[row["host"]].append(row)
    gap_violations = overlaps = 0
    tolerance = min(0.005, args.gap * 0.05)
    for host_rows in by_host.values():
        host_rows.sort(key=lambda row: row["start"])
        for earlier, later in zip(host_rows, host_rows[1:]):
            if later["start"] - earlier["start"] < args.gap - tolerance:
                gap_violations += 1
            if later["start"] < earlier["end"]:
                overlaps += 1
    starts = sorted(row["start"] for row in rows)
    active = (starts[-1] - starts[0]) if len(starts) > 1 else 0.0
    return {
        "workers": args.workers, "concurrency": args.concurrency, "hosts": args.hosts,
        "gap_seconds": args.gap, "latency_ms": args.latency_ms, "run_seconds": round(seconds, 1),
        "requests": len(rows), "requests_per_second": round(len(rows) / active, 2) if active else 0,
        "ideal_requests_per_second": round(args.hosts / args.gap, 2),
        "gap_violations": gap_violations, "overlapping_requests": overlaps,
        "comparison_tolerance_seconds": tolerance,
        "page_responses": sum(row["page"] for row in rows),
        "not_modified_304": sum(row["status"] == 304 for row in rows),
        "page_body_bytes": sum(row["bytes"] for row in rows if row["page"]),
        "throttled_429": sum(row["status"] == 429 for row in rows),
        "median_requests_per_host": statistics.median(len(v) for v in by_host.values()) if by_host else 0,
    }


async def database_snapshot():
    from sqlalchemy import text
    from db.core.session import SessionFactory, engine
    try:
        async with SessionFactory() as session:
            stats = (await session.execute(text("SELECT xact_commit, xact_rollback, tup_inserted, tup_updated FROM pg_stat_database WHERE datname=current_database()"))).mappings().one()
            summary = (await session.execute(text("SELECT count(*) AS attempts, count(*) FILTER (WHERE finished_at IS NOT NULL) AS finished FROM crawl_attempt"))).mappings().one()
            tables = (await session.execute(text("SELECT relname,n_tup_upd,n_tup_hot_upd,n_dead_tup,pg_total_relation_size(relid) AS bytes FROM pg_stat_user_tables WHERE relname IN ('crawl_target','crawl_event','crawl_attempt') ORDER BY relname"))).mappings().all()
            workload = (await session.execute(text("""
                SELECT count(*) FILTER (WHERE a.finished_at IS NOT NULL) AS finished_attempts,
                       count(*) FILTER (WHERE a.outcome IN ('success', 'not_modified')) AS successful_attempts,
                       coalesce(sum((a.telemetry->>'pages_fetched')::int), 0) AS pages_fetched,
                       coalesce(sum((a.telemetry->>'documents_stored')::int), 0) AS documents_stored
                FROM crawl_attempt a JOIN crawl_target t ON t.id = a.crawl_target_id
                JOIN source s ON s.id = t.source_id WHERE s.slug LIKE 'fakeweb-%'
            """))).mappings().one()
            storage = (await session.execute(text("""
                SELECT pg_database_size(current_database()) AS database_bytes,
                       count(*) AS document_rows
                FROM document d JOIN source s ON s.id = d.source_id WHERE s.slug LIKE 'fakeweb-%'
            """))).mappings().one()
            return {**dict(stats), **dict(summary), **dict(storage), "workload": dict(workload),
                    "tables": [dict(row) for row in tables]}
    finally:
        await engine.dispose()


def resolve_benchmark(args) -> dict:
    """Fill untyped flags from the mode (the runner's own resolver) or the benchmark defaults.

    Returns the values the workers will run with, for the report.
    """
    from crawler.worker import runner
    from db.core.session import settings

    current_pool = (settings.db_pool_size, settings.db_max_overflow)
    if args.mode is None:
        args.workers = 1 if args.workers is None else args.workers
        args.concurrency = 10 if args.concurrency is None else args.concurrency
        args.batch_size = args.concurrency if args.batch_size is None else args.batch_size
        args.poll_seconds = 0.2 if args.poll_seconds is None else args.poll_seconds
        args.gap = 0.5 if args.gap is None else args.gap
        return {"mode": "benchmark", "workers": args.workers, "concurrency": args.concurrency,
                "batch_size": args.batch_size, "min_interval_seconds": args.gap,
                "poll_seconds": args.poll_seconds, "db_pool_size": current_pool[0],
                "db_max_overflow": current_pool[1]}
    flags = argparse.Namespace(
        mode=args.mode, workers=args.workers, concurrency=args.concurrency, batch_size=args.batch_size,
        poll_seconds=args.poll_seconds, min_interval_seconds=args.gap, lease_seconds=None,
        job_timeout_seconds=None, db_pool_size=None, db_max_overflow=None, source_id=None,
        forever=True, once=False)
    resolved = runner.resolve_run(flags, cpu_count=os.cpu_count() or 1, current_pool=current_pool)
    args.workers, args.concurrency = resolved.workers, resolved.config.concurrency
    args.batch_size, args.poll_seconds = resolved.config.batch_size, resolved.config.poll_seconds
    args.gap = resolved.min_interval_seconds
    return resolved.as_dict()


def main() -> int:
    parser = argparse.ArgumentParser()
    preset = parser.add_mutually_exclusive_group()
    for name in RUN_MODE_NAMES:
        preset.add_argument(f"--{name}", dest="mode", action="store_const", const=name,
                            help=f"Run with the crawler's {name} preset; typed flags still win")
    # None = not typed: the mode's value, or the benchmark default without a mode.
    parser.add_argument("--workers", type=int, default=None)
    parser.add_argument("--concurrency", type=int, default=None)
    parser.add_argument("--batch-size", type=int, default=None)
    parser.add_argument("--poll-seconds", type=float, default=None)
    parser.add_argument("--hosts", type=int, default=10)
    parser.add_argument("--pages", type=int, default=200)
    parser.add_argument("--gap", type=float, default=None)
    parser.add_argument("--latency-ms", type=float, default=80)
    parser.add_argument("--seconds", type=float, default=30)
    parser.add_argument("--throttle-every", type=int, default=0)
    parser.add_argument("--recrawl", action="store_true",
                        help="Crawl the unchanged pages a second time and compare the bytes")
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--log", default="")
    parser.add_argument("--warc", default="")
    args = parser.parse_args()

    url = os.environ.get("BENCH_DATABASE_URL", "")
    try:
        url = benchmark_database_url(url)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    os.environ["DATABASE_URL"] = url
    # The repository root first, so `config` is the config/ package even when
    # PYTHONPATH points somewhere else (crawler/ has its own config.py).
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    run_config = None if args.worker else resolve_benchmark(args)

    def run(coroutine):
        if sys.platform == "win32":
            return asyncio.run(coroutine, loop_factory=lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()))
        return asyncio.run(coroutine)

    if args.worker:
        import logging
        logging.disable(logging.INFO)
        return run(worker(args))

    def crawl() -> dict:
        before = run(database_snapshot())
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            log = os.path.join(folder, "requests.jsonl")
            forward = [str(item) for pair in (
                ("--concurrency", args.concurrency), ("--batch-size", args.batch_size),
                ("--poll-seconds", args.poll_seconds), ("--gap", args.gap), ("--latency-ms", args.latency_ms),
                ("--seconds", args.seconds), ("--throttle-every", args.throttle_every), ("--log", log), ("--warc", args.warc),
            ) for item in pair]
            started = time.time()
            # The pool travels by environment: each worker builds its engine at import.
            environment = {**os.environ, "DB_POOL_SIZE": str(run_config["db_pool_size"]),
                           "DB_MAX_OVERFLOW": str(run_config["db_max_overflow"])}
            processes = [subprocess.Popen([sys.executable, __file__, "--worker", *forward],
                                          stdout=subprocess.DEVNULL, env=environment) for _ in range(args.workers)]
            for process in processes:
                try:
                    process.wait(timeout=args.seconds + 60)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            time.sleep(0.2)
            report = summarize(log, args, time.time() - started)
            after = run(database_snapshot())
            worker_stats = [
                json.loads(path.read_text(encoding="utf-8"))
                for path in sorted(Path(folder).glob("worker-*.json"))
            ]
        report.update(run_config=run_config, worker_exit_codes=[process.returncode for process in processes],
                      worker_stats=worker_stats,
                      warc_bytes_on_disk=sum(path.stat().st_size for path in Path(args.warc).iterdir()),
                      database_before=before, database_after=after,
                      committed_transactions=after['xact_commit'] - before['xact_commit'],
                      updated_tuples=after['tup_updated'] - before['tup_updated'])
        return report

    run(seed(args))
    # Both passes share the folder, because the second refers to the pages of the first.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as args.warc:
        report = crawl()
        passes = [report]
        if args.recrawl:
            run(make_pages_due())
            report["recrawl"] = crawl()
            passes.append(report["recrawl"])
    print(json.dumps(report, indent=2))
    return int(any(any(row['worker_exit_codes']) or row['gap_violations'] > 0 or row['overlapping_requests'] > 0
                   for row in passes))


if __name__ == "__main__":
    raise SystemExit(main())
