"""`drishti replay` as a program of its own, for tests that need PostgreSQL.

The fixture is loaded by tests/crawler/worker/conftest.py.
"""
import asyncio
import os
import subprocess
import sys
import time
from itertools import count
from pathlib import Path

import pytest

from crawler.frontier.repository import enqueue_targets
from db.schemas.crawler_frontier import CrawlTargetCreate

ROOT = Path(__file__).parents[1]
PROGRAM = ROOT / "tests" / "crawler" / "worker" / "replay_process.py"


async def add_pages(site, answers):
    """Crawl one page for each answer. The first one is the page of the site."""
    first, crawled = site.url, []
    for number, answer in enumerate(answers):
        if number:
            site.url = f"{first}-{number}"
            async with site.factory() as session, session.begin():
                await enqueue_targets(session, [CrawlTargetCreate(
                    source_id=site.source_id, fetch_url=site.url, normalized_url=site.url)])
        crawled.append((site.url, (await site.crawl(answer))[1]))
    site.url = first
    return crawled


def _is_running(pid: int) -> bool:
    if sys.platform == "win32":
        return str(pid) in subprocess.run(["tasklist", "/fi", f"PID eq {pid}", "/nh"], capture_output=True, text=True).stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.fixture
def program(site, tmp_path):
    """Run `drishti replay` as a program of its own, and check that no process is left.

    It can press Ctrl+C or kill itself, at a moment of its own or when the test calls act().
    """
    notes = tmp_path / "notes"
    notes.mkdir()
    names = count()

    async def run(cores, *options, action="", seconds=0.0):
        site.writer.close()
        own_notes = notes / str(next(names))
        own_notes.mkdir()
        environment = {
            **os.environ, "DATABASE_URL": os.environ["TEST_DATABASE_URL"], "PYTHONPATH": str(ROOT),
            "REPLAY_NOTES": str(own_notes), "REPLAY_GO": str(notes), "REPLAY_WARC": str(site.directory), "REPLAY_ACTION": action,
            "REPLAY_SECONDS": str(seconds)}
        # A console or session of its own, so that Ctrl+C does not reach the tests.
        alone = ({"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32"
                 else {"start_new_session": True})
        result = await asyncio.to_thread(
            subprocess.run, [sys.executable, str(PROGRAM), "replay", "--cores", str(cores), *options],
            env=environment, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=60, **alone)
        ended = time.time()
        workers = [int(note.name.rpartition("-")[2]) for note in own_notes.glob("process-worker-*")]
        while (left := [pid for pid in workers if _is_running(pid)]) and time.time() < ended + 10:
            await asyncio.sleep(0.1)
        assert left == []
        acted = own_notes / "acted"
        return result, len(workers), ended - acted.stat().st_mtime if acted.exists() else None

    run.act = (notes / "go-1").touch
    return run
