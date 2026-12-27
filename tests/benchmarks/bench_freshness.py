"""Measure how far a 304 "unchanged" answer can be trusted.

synthetic: runs the real worker job against fake servers whose true content is
known, over simulated days, and compares what the database holds with the truth.
Sends nothing to the network. The forced full downloads are simulated here by
clearing the stored validators; the crawler does not do this itself.

live: fetches a small sample of public documentation politely, then repeats it
with conditional requests and checks every 304 with a full download. It needs no
database. Before the first request it prints the hosts and page counts.

Usage (PowerShell, from the repository root, with the project's Python):

    $env:BENCH_DATABASE_URL = "postgresql+asyncpg://postgres@127.0.0.1:55433/drishti_bench_test"
    python tests/benchmarks/bench_freshness.py synthetic
    python tests/benchmarks/bench_freshness.py synthetic --interval-days 7

    python tests/benchmarks/bench_freshness.py live first
    python tests/benchmarks/bench_freshness.py live again   # 15 minutes or some days later; repeatable

Only synthetic uses the database. It must be migrated and disposable, and its
name must contain "test". Each command prints a table and the path of a JSON
file with the details. Files go to the drishti-freshness folder in your home
directory; --dir chooses another folder outside the repository.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import random
import selectors
import statistics
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime, parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit

from bench_safety import benchmark_database_url
from fake_web_load import page_html

ROOT = Path(__file__).resolve().parents[2]
DAY = 86_400
EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)
SLUG = "freshness-bench"

SCENARIOS = {
    "honest": "Honest server",
    "stuck_etag": "ETag never changes",
    "same_second": "Edited twice in one second",
    "older_date": "Older file put back",
    "always_304": "Always answers 304",
    "ignores_validators": "Ignores ETag and date",
    "churning_etag": "New ETag every visit",
    "header_only": "Only noindex header changes",
    "redirect": "Page redirects",
}
# These download every visit in full, so a forced refresh would change nothing.
NEVER_304 = ("ignores_validators", "churning_etag", "redirect")
REFRESH_DAYS = (None, 7, 15, 30)
# Average days between changes, one page each. The last page never changes.
CHANGE_GAPS = (4, 10, 20, 40, None)

LIVE_SOURCES = ("python-docs", "mdn", "postgres-docs", "rust-book", "go-docs",
                "react-docs", "php-docs", "django", "sqlite-docs", "csharp-docs")
LIVE_PAGES_PER_HOST = 10
LIVE_REQUEST_GAP_SECONDS = 3.0
LIVE_PASS_GAP_SECONDS = 15 * 60


@dataclass(frozen=True)
class PageVersion:
    at: float  # seconds since EPOCH
    label: str
    etag: str | None
    last_modified: float | None
    noindex: bool = False


def page_versions(scenario: str, page: int, days: int, interval: int) -> list[PageVersion]:
    """Return the page's true history. The same page changes on the same days in every scenario."""
    rng, change_days, day = random.Random(page), [], 0
    while gap := CHANGE_GAPS[page]:
        day += max(1, math.ceil(rng.expovariate(1 / gap)))
        if day > days:
            break
        change_days.append(day)
    if scenario == "same_second":  # the change must fall in the same second as a visit
        change_days = sorted({math.ceil(day / interval) * interval for day in change_days})
        change_days = [day for day in change_days if day <= days]

    versions = [PageVersion(-10 * DAY, "v0", '"0"', -10 * DAY)]
    for number, day in enumerate(change_days, 1):
        at = (day - 0.5) * DAY
        previous = versions[-1]
        if scenario == "same_second":  # written, visited and written again within one second
            for offset, suffix in ((0.2, ""), (0.8, "-late")):
                versions.append(PageVersion(day * DAY + offset, f"v{number}{suffix}", None, day * DAY))
        elif scenario == "older_date" and number % 2:  # an older file is put back in place
            versions.append(PageVersion(at, f"v{number}", None, previous.last_modified - DAY))
        elif scenario == "header_only":
            versions.append(PageVersion(at, "v0", '"0"', previous.last_modified, bool(number % 2)))
        else:
            versions.append(PageVersion(at, f"v{number}", '"0"' if scenario == "stuck_etag" else f'"{number}"', at))
    if scenario in ("same_second", "older_date"):
        versions[0] = PageVersion(-10 * DAY, "v0", None, -10 * DAY)
        versions = [PageVersion(v.at, v.label, None, v.last_modified) for v in versions]
    return versions


class FakeServers:
    """One-hop fetcher playing every fake server at the simulated time `now`."""

    def __init__(self) -> None:
        self.now = 0.0
        self.pages: dict[str, tuple[str, list[PageVersion]]] = {}
        self.last: dict[str, tuple[int, int]] = {}

    def current(self, host: str) -> int:
        return max(i for i, version in enumerate(self.pages[host][1]) if version.at <= self.now)

    async def fetch_once(self, *, url, approved_ips, max_body_bytes, timeout_seconds, user_agent,
                         if_none_match=None, if_modified_since=None):
        from tests.http_doubles import one_hop_response

        parts = urlsplit(url)
        host = parts.hostname
        if parts.path == "/robots.txt":
            return one_hop_response(200, {"content-type": "text/plain"}, b"User-agent: *\nAllow: /\n")
        if parts.path == "/moved":
            return one_hop_response(301, {"location": f"https://{host}/page"})

        scenario, versions = self.pages[host]
        version = versions[self.current(host)]
        etag = f'"{self.now}"' if scenario == "churning_etag" else version.etag
        headers = {"etag": etag} if etag else {}
        modified = EPOCH + timedelta(seconds=int(version.last_modified))
        if scenario != "churning_etag":
            headers["last-modified"] = format_datetime(modified, usegmt=True)
        if version.noindex:
            headers["x-robots-tag"] = "noindex"

        if scenario == "ignores_validators":
            unchanged = False
        elif scenario == "always_304":
            unchanged = bool(if_none_match or if_modified_since)
        elif if_none_match:  # RFC 9110: If-None-Match wins over If-Modified-Since
            unchanged = if_none_match == etag
        else:
            unchanged = if_modified_since is not None and modified <= parsedate_to_datetime(if_modified_since)
        if unchanged:
            response = one_hop_response(304, headers)
        else:
            response = one_hop_response(200, {**headers, "content-type": "text/html"},
                                      page_html(f"{host} {version.label}"))
        self.last[host] = (response.status_code, len(response.body))
        return response


async def remove_rows() -> None:
    from sqlalchemy import delete, select
    from db.core.session import SessionFactory
    from db.models import Document
    from db.models.crawl_attempt import CrawlAttempt
    from db.models.crawl_host import CrawlHost
    from db.models.crawl_monitor import CrawlEvent
    from db.models.crawler_frontier import CrawlTarget
    from db.models.robot_cache import RobotsCache
    from db.models.source import Source

    async with SessionFactory() as session, session.begin():
        source = select(Source.id).where(Source.slug == SLUG)
        targets = select(CrawlTarget.id).where(CrawlTarget.source_id.in_(source))
        attempts = select(CrawlAttempt.id).where(CrawlAttempt.crawl_target_id.in_(targets))
        await session.execute(delete(CrawlEvent).where(CrawlEvent.attempt_id.in_(attempts)))
        await session.execute(delete(Document).where(Document.source_id.in_(source)))
        await session.execute(delete(CrawlAttempt).where(CrawlAttempt.crawl_target_id.in_(targets)))
        await session.execute(delete(CrawlTarget).where(CrawlTarget.source_id.in_(source)))
        await session.execute(delete(Source).where(Source.slug == SLUG))
        await session.execute(delete(CrawlHost).where(CrawlHost.host.like("%.freshness.example")))
        await session.execute(delete(RobotsCache).where(RobotsCache.origin.like("%.freshness.example")))


async def synthetic(days: int, interval: int, raw_writer) -> list[dict]:
    from sqlalchemy import func, select, update
    import crawler.policy_and_politeness.policy_coordinator as coordinator
    from crawler.frontier.repository import enqueue_targets
    from crawler.policy_and_politeness.politeness_policy import PolitenessManager
    from crawler.scheduler.repository import claim_targets
    from crawler.worker.jobs.jobs import process_job
    from db.core.session import SessionFactory, settings
    from db.models import Document
    from db.models.crawl_host import CrawlHost
    from db.models.crawler_frontier import CrawlTarget
    from db.models.source import Source
    from db.schemas.crawler_frontier import CrawlTargetCreate, CrawlTargetRead

    async def fake_dns(self, url):
        return ["93.184.216.34"]

    coordinator.PolicyCoordinator._approved_ips = fake_dns
    fetcher = FakeServers()
    cells: dict[str, tuple[str, int | None]] = {}
    for scenario in SCENARIOS:
        for refresh in (None,) if scenario in NEVER_304 else REFRESH_DAYS:
            for page in range(len(CHANGE_GAPS)):
                host = f"{scenario.replace('_', '-')}-{refresh or 'never'}-{page}.freshness.example"
                cells[host] = scenario, refresh
                fetcher.pages[host] = scenario, page_versions(scenario, page, days, interval)

    await remove_rows()
    async with SessionFactory() as session, session.begin():
        source = Source(slug=SLUG, name=SLUG, kind="website", base_url="https://freshness.example/",
                        allowed_hosts=list(cells), crawl_interval_seconds=interval * DAY, is_enabled=True,
                        config={"discover_sitemaps": False, "max_pages": len(cells)})
        session.add(source)
        await session.flush()
        source_id = source.id
        urls = [f"https://{host}/{'moved' if scenario == 'redirect' else 'page'}"
                for host, (scenario, _) in cells.items()]
        await enqueue_targets(session, [CrawlTargetCreate(source_id=source_id, fetch_url=url, normalized_url=url)
                                        for url in urls], max_pages=len(urls))

    politeness = PolitenessManager(min_interval_seconds=0)
    slots = asyncio.Semaphore(settings.db_pool_size)

    async def run_job(target):
        async with slots:
            return target.host, await process_job(target, politeness_manager=politeness, fetcher=fetcher,
                                                  raw_writer=raw_writer)

    last_full = dict.fromkeys(cells, 0)
    reflected = {host: {0} for host in cells}  # versions the database held at some visit
    latest = dict.fromkeys(cells, 0)
    totals = {cell: Counter() for cell in cells.values()}
    stale = {cell: [] for cell in cells.values()}
    unverified = {cell: [] for cell in cells.values()}

    for day in range(0, days + 1, interval):
        fetcher.now = day * DAY + 0.5
        forced = [host for host, (_, refresh) in cells.items() if refresh and day - last_full[host] >= refresh]
        async with SessionFactory() as session, session.begin():
            await session.execute(update(CrawlTarget).where(CrawlTarget.source_id == source_id)
                                  .values(next_fetch_at=func.now()))
            await session.execute(update(CrawlHost).where(CrawlHost.host.in_(cells)).values(next_allowed_at=func.now()))
            await session.execute(update(CrawlTarget).where(CrawlTarget.host.in_(forced))
                                  .values(etag=None, last_modified_at=None))
        async with SessionFactory() as session, session.begin():
            claimed = [CrawlTargetRead.model_validate(row) for row in await claim_targets(
                session, limit=len(cells), source_id=source_id, host_hold_seconds=0)]
        if len(claimed) != len(cells):
            raise RuntimeError(f"Claimed {len(claimed)} of {len(cells)} targets on day {day}")
        results = dict(await asyncio.gather(*(run_job(target) for target in claimed)))
        async with SessionFactory() as session:
            stored = {urlsplit(url).hostname: title for url, title in await session.execute(
                select(Document.canonical_url, Document.title)
                .where(Document.source_id == source_id, Document.is_available))}

        for host, cell in cells.items():
            outcome = results[host].outcome
            if outcome not in ("success", "not_modified"):
                raise RuntimeError(f"{host} on day {day}: {results[host].message}")
            versions = fetcher.pages[host][1]
            now = fetcher.current(host)
            expected = None if versions[now].noindex else f"{host} {versions[now].label}"
            correct = stored.get(host) == expected
            status, body_bytes = fetcher.last[host]
            if (status == 304) != (outcome == "not_modified") or (status == 200 and not correct):
                raise RuntimeError(f"{host} on day {day}: HTTP {status} left {stored.get(host)!r}")
            if status == 200:
                last_full[host] = day
            if correct:
                reflected[host].add(now)
                latest[host] = now
            if day == 0:
                continue
            totals[cell].update(revisits=1, not_modified=status == 304, bytes=body_bytes,
                                true_unchanged=status == 304 and correct, false_unchanged=not correct)
            if not correct:
                stale[cell].append((fetcher.now - versions[latest[host] + 1].at) / DAY)
            unverified[cell].append(day - last_full[host])

    for host, cell in cells.items():
        changes = set(range(1, fetcher.current(host) + 1))
        totals[cell].update(changes=len(changes), missed=len(changes - reflected[host]))
    await remove_rows()
    return [{
        "scenario": scenario, "refresh_days": refresh or "never",
        **{key: totals[cell][key] for key in ("revisits", "not_modified", "true_unchanged", "false_unchanged",
                                              "changes", "missed")},
        "stale_max": round(max(stale[cell], default=0), 1),
        "stale_median": round(statistics.median(stale[cell]), 1) if stale[cell] else 0,
        "unverified_max": max(unverified[cell]), "unverified_median": statistics.median(unverified[cell]),
        "body_bytes": totals[cell]["bytes"],
    } for cell in totals for scenario, refresh in [cell]]


def observe(record, bodies: Path) -> dict:
    """Summarize one live response and keep its body, so a mismatch can be inspected later."""
    from crawler.parser.parser import parse
    from crawler.processing.processing import process
    from crawler.worker.jobs.constants import _HTML_MEDIA_TYPES
    from crawler.worker.jobs.utility import _header

    seen = {"at": record.fetched_at.isoformat(), "status": record.status_code, "reason": record.reason,
            "redirected": len(record.redirect_chain) > 1, "bytes": len(record.body),
            "etag": _header(record.headers, "etag"), "last_modified": _header(record.headers, "last-modified"),
            "x_robots_tag": _header(record.headers, "x-robots-tag")}
    content_type = _header(record.headers, "content-type") or ""
    if record.status_code == 200 and record.body and content_type.split(";")[0].strip().lower() in _HTML_MEDIA_TYPES:
        seen["raw"] = hashlib.sha256(record.body).hexdigest()
        (bodies / seen["raw"]).write_bytes(record.body)
        parsed = parse(url=record.final_url, content=record.body, content_type=content_type)
        seen["content"] = [document.content_hash for document in process(parsed).documents]
    return seen


def next_validators(seen: dict, stored: tuple[str | None, str | None]) -> tuple[str | None, str | None]:
    """Apply the crawler's own rule to a summary; dates travel as HTTP text."""
    from crawler.worker.jobs.utility import _next_validators, _parse_last_modified

    pair = _next_validators(seen["status"], {key: seen[name] for key, name in (
        ("etag", "etag"), ("last-modified", "last_modified")) if seen[name]},
        parsed="content" in seen, redirected=seen["redirected"], stored=(stored[0], _parse_last_modified(stored[1])))
    if pair is None:
        return stored
    return pair[0], format_datetime(pair[1], usegmt=True) if pair[1] else None


class RobotsMemory:
    """Stand-in for the session behind the robots.txt cache, so live needs no database."""

    def __init__(self) -> None:
        self.rows = {}

    @staticmethod
    def _values(statement) -> dict:
        from sqlalchemy.dialects import postgresql
        return statement.compile(dialect=postgresql.dialect()).params

    async def scalar(self, statement):
        row = self.rows.get(self._values(statement)["origin_1"])
        return row if row is not None and row.expires_at > datetime.now(timezone.utc) else None

    async def execute(self, statement) -> None:
        from db.models.robot_cache import RobotsCache
        values = self._values(statement)
        self.rows[values["origin"]] = RobotsCache(**{name: values[name] for name in (
            "origin", "raw_content", "http_status", "fetched_at", "expires_at")})


class CountingFetcher:
    """Count every real request, including robots.txt and redirect hops."""

    def __init__(self, fetcher) -> None:
        self.fetcher, self.count = fetcher, 0

    async def fetch_once(self, **request):
        self.count += 1
        return await self.fetcher.fetch_once(**request)


async def audit_host(host: dict, coordinator, session, bodies: Path, number: int) -> None:
    """Fetch one host's pages in pass 0, or revisit them conditionally in a later pass."""
    from crawler.frontier.scope import CrawlScope
    from crawler.frontier.urls import normalize_url
    from crawler.parser.parser import parse
    from crawler.policy_and_politeness.host_policy import is_allowed_host
    from crawler.records import RobotsDecision

    async def get(url, validators=(None, None)):
        record = await coordinator.fetch(session, url, if_none_match=validators[0], if_modified_since=validators[1])
        if record.status_code in (403, 429) or record.decision == RobotsDecision.DEFER:
            host["stopped"] = f"{url}: {record.reason}"
        return record, observe(record, bodies)

    if number == 0:
        base = host["source"]["base_url"]
        record, seen = await get(base)
        host["pages"][base] = {"stored": seen, "validators": next_validators(seen, (None, None)), "revisits": []}
        if "content" not in seen:
            return
        scope = CrawlScope.from_config(host["source"]["config"])
        links = set()
        for link in parse(url=record.final_url, content=record.body, content_type="text/html").discovered_links:
            if link.kind == "page" and not link.nofollow and is_allowed_host(link.url, coordinator.allowed_hosts):
                normalized = normalize_url(link.url)
                if scope.allows(normalized, 1) and normalized not in (normalize_url(base), record.final_url):
                    links.add(normalized)
        ordered = sorted(links)
        wanted = LIVE_PAGES_PER_HOST - 1
        # Spread the sample over the site instead of taking one navigation block.
        for url in ordered[::max(1, len(ordered) // wanted)][:wanted]:
            if host["stopped"]:
                return
            _, seen = await get(url)
            host["pages"][url] = {"stored": seen, "validators": next_validators(seen, (None, None)), "revisits": []}
        return

    for url, page in host["pages"].items():
        if host["stopped"]:
            return
        if "content" not in page["stored"]:
            continue
        _, seen = await get(url, page["validators"])
        revisit = {"pass": number, "sent": page["validators"], "response": seen, "stored": page["stored"]}
        page["validators"] = next_validators(seen, page["validators"])
        page["revisits"].append(revisit)
        if seen["status"] == 304 and not host["stopped"]:
            # The stored copy stays the baseline, as it would in the crawler.
            _, revisit["check"] = await get(url)
        elif "content" in seen:
            page["stored"] = seen


def live_report(state: dict) -> dict:
    rows = []
    for slug, host in state["hosts"].items():
        row = Counter()
        for page in host["pages"].values():
            first = page["revisits"][0]["stored"] if page["revisits"] else page["stored"]
            etag, modified = next_validators(first, (None, None))
            kind = ("not_parsed" if "content" not in first else "redirected" if first["redirected"]
                    else "weak_etag" if etag and etag.startswith("W/") else "strong_etag" if etag
                    else "date_only" if modified else "no_validator")
            row.update({"pages": 1, kind: 1, "first_bytes": first["bytes"]})
        rows.append({"source": slug, "host": urlsplit(host["source"]["base_url"]).hostname,
                     "stopped": host["stopped"], "requests": host.get("requests", []), **row})

    passes = []
    for number in range(1, len(state["passes"])):
        totals, examples = Counter(), []
        revisits = [(url, revisit) for host in state["hosts"].values() for url, page in host["pages"].items()
                    for revisit in page["revisits"] if revisit["pass"] == number]
        for url, revisit in revisits:
            stored, seen, check = revisit["stored"], revisit["response"], revisit.get("check")
            totals.update({"revisits": 1, "conditional": any(revisit["sent"]), f"http_{seen['status']}": 1,
                           "bytes": seen["bytes"], "stored_bytes": stored["bytes"]})
            full = check if seen["status"] == 304 else seen
            if full is None or "content" not in full:
                totals["not_compared"] += 1
                continue
            prefix = "after_304" if seen["status"] == 304 else "after_200"
            raw, content = full["raw"] != stored["raw"], full["content"] != stored["content"]
            header = full["x_robots_tag"] != stored["x_robots_tag"]
            totals.update({f"{prefix}_compared": 1, f"{prefix}_raw_differs": raw, f"{prefix}_content_differs": content,
                           f"{prefix}_robots_header_differs": header,
                           f"{prefix}_validator_differs": full["etag"] != stored["etag"]
                           or full["last_modified"] != stored["last_modified"]})
            if seen["status"] == 304 and (raw or header):
                examples.append({"url": url, "content_differs": content, "robots_header_differs": header,
                                 "stored_raw": stored["raw"], "checked_raw": full["raw"]})
        passes.append({"started": state["passes"][number], **totals, "304_but_different": examples})
    return {"first_pass": state["passes"][0], "hosts": rows, "conditional_passes": passes}


async def live(folder: Path, sources: list[dict], *, again: bool) -> dict:
    from crawler.fetcher.fetch import HTTPXHopFetcher
    from crawler.policy_and_politeness.politeness_policy import PolitenessManager
    from crawler.policy_and_politeness.policy_coordinator import PolicyCoordinator

    path, bodies = folder / "state.json", folder / "bodies"
    if again:
        if not path.exists():
            raise SystemExit(f"No first pass in {folder}. Run: live first")
        state = json.loads(path.read_text(encoding="utf-8"))
        elapsed = time.time() - datetime.fromisoformat(state["finished"]).timestamp()
        if elapsed < LIVE_PASS_GAP_SECONDS:
            raise SystemExit(f"Wait {math.ceil(LIVE_PASS_GAP_SECONDS - elapsed)} more seconds before the next pass")
    else:
        if path.exists():
            raise SystemExit(f"{folder} already holds a first pass. Run: live again, or choose another --dir")
        state = {"passes": [], "hosts": {source["slug"]: {"source": source, "stopped": None, "pages": {}}
                                         for source in sources}}
    active = [host for host in state["hosts"].values() if not host["stopped"]]
    plan = [(urlsplit(host["source"]["base_url"]).hostname, sum("content" in page["stored"] for page in
             host["pages"].values()) if again else LIVE_PAGES_PER_HOST) for host in active]
    print(f"Contacting {len(plan)} hosts, {'' if again else 'up to '}{sum(pages for _, pages in plan)} pages, "
          f"plus robots.txt and any redirects.")
    if again:
        print("A page that answers 304 is downloaded once more to check it.")
    print_table(("Host", "Pages"), plan)
    print(f"At least {LIVE_REQUEST_GAP_SECONDS:g} seconds between request starts on one host.\n", flush=True)

    bodies.mkdir(parents=True, exist_ok=True)
    number = len(state["passes"])
    state["passes"].append(datetime.now(timezone.utc).isoformat())
    politeness = PolitenessManager(max_concurrent_per_host=1, min_interval_seconds=LIVE_REQUEST_GAP_SECONDS)
    fetchers = [CountingFetcher(HTTPXHopFetcher()) for _ in active]
    try:
        outcomes = await asyncio.gather(*(audit_host(host, PolicyCoordinator(
            allowed_hosts=[urlsplit(host["source"]["base_url"]).hostname], fetcher=fetcher,
            politeness_manager=politeness), RobotsMemory(), bodies, number)
            for host, fetcher in zip(active, fetchers)), return_exceptions=True)
        for host, outcome in zip(active, outcomes):
            if outcome is not None:
                host["stopped"] = repr(outcome)
    finally:
        for host, fetcher in zip(active, fetchers):
            host.setdefault("requests", []).append({"pass": number, "count": fetcher.count})
        state["finished"] = datetime.now(timezone.utc).isoformat()
        path.write_text(json.dumps(state, indent=1), encoding="utf-8")
    return live_report(state)


def print_table(headers: Iterable, rows: Iterable[Iterable]) -> None:
    """Print aligned columns: text on the left, numbers on the right."""
    table = [[str(cell) for cell in row] for row in (headers, *rows)]
    widths = [max(map(len, column)) for column in zip(*table)]
    table.insert(1, ["-" * width for width in widths])
    for row in table:
        print("  ".join(cell.ljust(width) if index == 0 else cell.rjust(width)
                        for index, (cell, width) in enumerate(zip(row, widths))).rstrip())


def print_synthetic(rows: list[dict]) -> None:
    print_table(("Server behaviour", "Full copy every", "Visits", "Got 304", "304 right", "304 wrong",
                 "Changes missed", "Days outdated", "Days unchecked", "KB"), (
        (SCENARIOS[row["scenario"]],
         "never forced" if row["refresh_days"] == "never" else f"{row['refresh_days']} days",
         row["revisits"], row["not_modified"], row["true_unchanged"], row["false_unchanged"],
         f"{row['missed']} of {row['changes']}", f"{row['stale_max']} / {row['stale_median']}",
         f"{row['unverified_max']} / {row['unverified_median']}", round(row["body_bytes"] / 1000))
        for row in rows))
    print("Days columns show longest / median. Outdated is the median over wrong 304s; unchecked, over all visits.")


def print_live(report: dict) -> None:
    print("First pass: what each host offers for checking changes")
    kinds = ("strong_etag", "weak_etag", "date_only", "no_validator", "redirected", "not_parsed")
    print_table(("Host", "Pages", "Strong ETag", "Weak ETag", "Date only", "Neither", "Redirects", "Unreadable",
                 "KB", "Requests so far"), (
        (row["host"], row.get("pages", 0), *(row.get(kind, 0) for kind in kinds),
         round(row.get("first_bytes", 0) / 1000), sum(item["count"] for item in row["requests"]) or "unknown")
        for row in report["hosts"]))
    for row in report["hosts"]:
        if row["stopped"]:
            print(f"Stopped using {row['host']}: {row['stopped']}")
    for number, result in enumerate(report["conditional_passes"], 1):
        print(f"\nConditional pass {number}, started {result['started'][:16]} UTC")
        print_table(("Measure", "Count"), ((label, result.get(key, 0)) for label, key in (
            ("Pages revisited", "revisits"),
            ("Pages asked with an ETag or date", "conditional"),
            ("Answered 304 (unchanged)", "http_304"),
            ("304s checked with a full download", "after_304_compared"),
            ("  304 wrong: text had changed", "after_304_content_differs"),
            ("  304 wrong: robots header had changed", "after_304_robots_header_differs"),
            ("  HTML bytes differed (text may be the same)", "after_304_raw_differs"),
            ("Full answers (200)", "http_200"),
            ("  Text really changed", "after_200_content_differs"),
            ("Pages that could not be compared", "not_compared"),
            ("Bytes downloaded by the revisit", "bytes"),
            ("Bytes of the same pages on the last full copy", "stored_bytes"))))
        for example in result["304_but_different"]:
            wrong = example["content_differs"] or example["robots_header_differs"]
            print(f"  {'WRONG 304' if wrong else 'HTML differs only'}: {example['url']}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("synthetic", help="Fake servers and a disposable database; no network")
    command.add_argument("--days", type=int, default=60, help="Simulated days")
    command.add_argument("--interval-days", type=int, default=1, help="Days between visits to each page")
    command.add_argument("--dir", type=Path, default=Path.home() / "drishti-freshness")
    command = commands.add_parser("live", help="A small polite sample of real sites; no database")
    command.add_argument("which", choices=("first", "again"))
    command.add_argument("--dir", type=Path, default=Path.home() / "drishti-freshness" / "live")
    args = parser.parse_args()

    folder = args.dir.resolve()
    if folder.is_relative_to(ROOT):
        raise SystemExit("--dir must be outside the repository")
    if args.command == "synthetic":
        try:
            os.environ["DATABASE_URL"] = benchmark_database_url(os.environ.get("BENCH_DATABASE_URL", ""))
        except ValueError as exc:
            raise SystemExit(str(exc)) from None
        os.environ["DB_POOL_SIZE"] = "16"
    else:
        # Crawler modules build an engine at import. Nothing listens on this port, so any
        # accidental use fails instead of reaching a database named in config/.env.
        os.environ["DATABASE_URL"] = "postgresql+asyncpg://127.0.0.1:1/unused_test"
    sys.path.insert(0, str(ROOT))

    async def run_synthetic():
        from crawler.writer.raw_pages import RawPageWriter
        from db.core.session import engine

        with tempfile.TemporaryDirectory() as pages:
            raw_writer = RawPageWriter(Path(pages))
            try:
                return await synthetic(args.days, args.interval_days, raw_writer)
            finally:
                raw_writer.close()
                await engine.dispose()

    started = time.perf_counter()
    if args.command == "synthetic":
        work, output = run_synthetic(), folder / f"synthetic-{args.days}-days-every-{args.interval_days}.json"
    else:
        sources = {source["slug"]: source for source in json.loads(
            (ROOT / "config/sources/documentation.json").read_text(encoding="utf-8"))}
        work = live(folder, [sources[slug] for slug in LIVE_SOURCES], again=args.which == "again")
        output = folder / "results.json"
    loop_factory = (lambda: asyncio.SelectorEventLoop(selectors.SelectSelector())) if sys.platform == "win32" else None
    report = asyncio.run(work, loop_factory=loop_factory)
    folder.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    (print_synthetic if args.command == "synthetic" else print_live)(report)
    print(f"\nDetails: {output}")
    if args.command == "live":
        print(f"Saved state for the next pass: {folder / 'state.json'}")
    print(f"Took {time.perf_counter() - started:.0f} seconds", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
