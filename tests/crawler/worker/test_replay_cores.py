"""`drishti replay --cores` with real worker processes (PostgreSQL).

Needs TEST_DATABASE_URL: a migrated, dedicated database with "test" in its name.
"""
import asyncio
import os
import re
import sys
from contextlib import contextmanager

import pytest
import typer.testing
from sqlalchemy import update

from crawler import monitor, replay as replay_module
from crawler.replay import Summary, Totals
from db.models.documents import Document
from tests.raw_site import ok, page
from tests.replay_program import add_pages

_LEFT_SEMAPHORES = (
    r"(\S+resource_tracker\.py:\d+: UserWarning: resource_tracker: There appear to be \d+ leaked semaphore objects "
    r"to clean up at shutdown: \{[^}\n]*\}\n  warnings\.warn\(\n)?")


@pytest.fixture
def replay_command(site, raw_command, monkeypatch):
    """Run `drishti replay` in this process, on a computer with four cores."""
    monkeypatch.setattr(os, "process_cpu_count", lambda: 4)

    async def run(*arguments):
        return await asyncio.to_thread(typer.testing.CliRunner().invoke, monitor.app, ["replay", *arguments])

    return run


@pytest.fixture
def started(monkeypatch):
    """The number of worker processes of each run that had some."""
    counts, real = [], replay_module.worker_processes

    @contextmanager
    def counted(count):
        counts.append(count)
        with real(count) as pool: yield pool

    monkeypatch.setattr(replay_module, "worker_processes", counted)
    return counts


@pytest.mark.parametrize("cores", [3, 4])
async def test_output_is_the_same_for_any_number_of_cores(site, replay_command, started, monkeypatch, cores):
    # Several batches are read at once, and they finish in another order than they started.
    monkeypatch.setattr(replay_module, "_BATCH", 2)
    crawled = await add_pages(site, [
        ok(page("The first page is long. " * 20_000)), ok(page("Damaged.")), ok(), ok(page("Changed \N{ROCKET}.")), ok(),
        ok(headers={"Content-Type": "text/html", "X-Robots-Tag": "noindex"}), ok(), ok(page("Changed too.")), ok()])
    site.damage(crawled[1][1])
    changed = [crawled[3][0], crawled[7][0]]
    async with site.factory() as session, session.begin():
        await session.execute(update(Document).where(Document.canonical_url.in_(changed)).values(content_hash="other"))

    one, several = await replay_command("--cores", "1"), await replay_command("--cores", str(cores))
    assert started == [cores]
    assert one.exit_code == several.exit_code == 0 and one.stderr == several.stderr == ""
    assert one.stdout == several.stdout
    assert "Would change:\n" + "".join(f"  {url}\n" for url in changed) in one.stdout
    assert "Pages read again: 8\n        5  same text\n" in one.stdout and "        1  original damaged\n" in one.stdout


async def test_page_that_is_crawled_while_other_processes_read(site, replay_command, started, monkeypatch):
    await add_pages(site, [ok(page("The first text.")), ok()])
    loop, real, reads = asyncio.get_running_loop(), replay_module._read_pages, []

    async def read_then_crawl(directory, pages, pool):
        replayed = await real(directory, pages, pool)
        reads.append(len(pages))
        if len(reads) == 1:
            await asyncio.wrap_future(
                asyncio.run_coroutine_threadsafe(site.crawl(ok(page("The second text."))), loop))
        return replayed

    monkeypatch.setattr(replay_module, "_read_pages", read_then_crawl)
    result = await replay_command("--cores", "2")
    assert "        2  same text\n        0  would change\n" in result.stdout
    assert (reads, started) == ([2, 1], [2])


async def test_no_more_processes_than_pages(site, replay_command, started):
    await add_pages(site, [ok(), ok()])
    assert "        2  same text\n" in (await replay_command("--cores", "4")).stdout
    # One page is read in this process.
    assert "Nothing would change." in (await replay_command(site.url, "--cores", "4")).stdout
    assert started == [2]


@pytest.mark.parametrize("cores", ["0", "-1", "5"])
async def test_impossible_number_of_cores(replay_command, cores):
    result = await replay_command("--cores", cores)
    assert result.exit_code == 2 and result.stdout == ""
    # In CI the message has colors, and codes for them inside the number.
    message = " ".join(re.sub(r"\x1b\[[\d;]*m", "", result.stderr).replace("│", " ").split())
    assert f" {cores} is not possible. Use a number from 1 to 4" in message


@pytest.mark.parametrize(("available", "expected"), [(None, 1), (1, 1), (2, 1), (5, 2), (20, 10), (64, 16)])
def test_default_leaves_cores_free(monkeypatch, available, expected):
    used = []

    async def replay_all(cores, *, apply):
        assert not apply
        used.append(cores)
        return Summary(Totals(0, 0, 0, 0))

    monkeypatch.setattr(os, "process_cpu_count", lambda: available)
    monkeypatch.setattr(monitor, "_replay_all", replay_all)
    assert typer.testing.CliRunner().invoke(monitor.app, ["replay"]).exit_code == 0
    assert used == [expected]


# A test computer can have only two cores.
async def test_process_that_dies_ends_the_replay_with_an_error(site, program):
    await add_pages(site, [ok(), ok(page("This page ends the process.")), ok(), ok()])
    result, workers, _ = await program(2)
    assert (result.returncode, result.stdout, workers) == (1, "", 2)
    assert result.stderr.startswith("Error: A process that reads pages ended unexpectedly")
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize(("cores", "wait_for", "seconds"), [
    (1, "page:1", 0.3), (2, "page:2", 50), (2, "process-worker:1", 50),
], ids=["one-core", "busy-processes", "starting-processes"])
async def test_ctrl_c_ends_every_process_at_once(site, program, cores, wait_for, seconds):
    await add_pages(site, [ok()] * 30)
    result, workers, waited = await program(cores, action=f"ctrl-c:{wait_for}", seconds=seconds)
    assert (result.returncode, result.stdout, result.stderr.strip()) == (130, "", "")
    assert waited < 5 and workers <= cores


async def test_processes_end_if_the_command_is_killed(site, program):
    await add_pages(site, [ok()] * 4)
    result, workers, _ = await program(2, action="die:page:2", seconds=50)
    assert (result.returncode, workers) == (9, 2)
    # On Linux, Python itself cleans up after the killed process and says so.
    allowed = "" if sys.platform == "win32" else _LEFT_SEMAPHORES
    assert re.fullmatch(allowed, result.stderr), result.stderr
