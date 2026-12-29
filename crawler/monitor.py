"""Standalone read-only crawl monitor for a Wave or SSH terminal."""

from __future__ import annotations

import asyncio
import os
import re
import sys
from concurrent.futures.process import BrokenProcessPool
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from io import TextIOWrapper
from pathlib import Path
from typing import Annotated, Any

import typer
from asyncpg import PostgresError
from rich.console import Console
from rich.progress import BarColumn, Progress, TaskProgressColumn, TextColumn, TimeRemainingColumn
from rich.table import Table
from rich.text import Text
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import DataTable, Footer, Label, Static
from textual.worker import Worker

from config.crawler import REPLACED_ORIGINAL_PERIOD, WARC_DIRECTORY
from crawler._worker_processes import MAX_PROCESSES
from crawler.frontier.urls import normalize_url
from crawler.page_changes import PageChanges, find_changes
from crawler.page_diff import diff_text
from crawler.page_diff_view import DiffView
from crawler.page_versions import NoPair, NoVersions, PageVersion, find_pair, find_versions, version_lines
from crawler.raw_clean import CleanError, FileResult, clean as clean_raw, interrupted
from crawler.raw_show import NoStoredPage, describe, find_visit, parse_at, read_visit, terminal_text, utc_text
from crawler.replay import CannotReplay, Outcome, Result, Summary, count_pages, replay_all, replay_one, short
from crawler.worker.monitoring import completed_last_five_minutes, inspect_attempt, worker_statuses
from crawler.worker.reporting import frontier_counts, recent_failed_attempts
from crawler.writer.raw_pages import RawRecordError
from db.core.session import SessionFactory, engine
from db.models.crawl_attempt import CrawlAttempt
from db.models.document_version import DocumentVersion


QUERY_ERRORS = (OSError, SQLAlchemyError, PostgresError)
# Each process needs memory, and many computers have more cores than memory for them.
_MAX_DEFAULT_CORES = 16
CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f]")
WORKER_COLUMNS = (("Status", 7), ("Heartbeat", 9), ("Active", 6), ("Host / PID", 28))
FAILURE_COLUMNS = (("Time UTC", 8), ("Outcome", 7), ("HTTP", 4), ("Source", 13), ("URL", 33))


@dataclass
class Snapshot:
    at: datetime
    completed: int
    frontier: dict[str, int]
    workers: list[dict[str, Any]]
    failures: list[dict[str, Any]]

    def summary(self) -> Text:
        online = sum(worker["status"] == "online" for worker in self.workers)
        line = Text()
        line.append(f"{self.completed / 300:.2f}", style="bold cyan")
        line.append(" URLs/s (5 min)   ")
        line.append(f"{online}", style="bold cyan")
        line.append(" workers online")
        if len(self.workers) == 50:
            line.append(" (latest 50)", style="dim")
        line.append("\n")
        line.append(f"{self.frontier['queued_due']:,}", style="bold cyan")
        line.append(" due   ")
        expired = self.frontier["leases_expired"]
        line.append(f"{expired:,}", style="bold yellow" if expired else "bold cyan")
        line.append(" expired leases")
        return line


@asynccontextmanager
async def read_only_session():
    async with asyncio.timeout(10), SessionFactory() as session, session.begin():
        await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        yield session


@asynccontextmanager
async def _saving_session():
    # It may have to wait for crawlers that save the same pages.
    async with asyncio.timeout(60), SessionFactory() as session, session.begin():
        yield session


async def load_snapshot(source_id: int | None) -> Snapshot:
    now = datetime.now(timezone.utc)
    async with read_only_session() as session:
        completed = await completed_last_five_minutes(session, now=now, source_id=source_id)
        frontier = await frontier_counts(session, now=now, source_id=source_id)
        workers = await worker_statuses(session, now=now)
        failures = await recent_failed_attempts(session, since=now - timedelta(days=1), limit=30, source_id=source_id)
    return Snapshot(now, completed, frontier, workers, failures)


def clean(value: object) -> str:
    return "—" if value is None else CONTROLS.sub(" ", str(value))


def clock(stamp: str | None) -> str:
    return datetime.fromisoformat(stamp).strftime("%H:%M:%S") if stamp else "—"


def age(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86400}d"


def worker_cells(worker: dict[str, Any], now: datetime) -> tuple[Text, ...]:
    status = worker["status"]
    heartbeat = datetime.fromisoformat(worker["heartbeat_at"])
    heartbeat_age = age(max(0, int((now - heartbeat).total_seconds())))
    color = {"online": "green", "offline": "yellow", "stopped": "dim"}[status]
    return (
        Text(status, style=color), Text(heartbeat_age), Text(str(len(worker["active_targets"]))),
        Text(f"{clean(worker['hostname'])} / {worker['pid']}"),
    )


def failure_cells(attempt: dict[str, Any]) -> tuple[Text, ...]:
    outcome = attempt["outcome"]
    return (
        Text(clock(attempt["started_at"])), Text(outcome, style="red" if outcome == "failed" else "yellow"),
        Text(clean(attempt["http_status"])), Text(clean(attempt["source"])), Text(clean(attempt["url"])),
    )


def database_error(error: Exception) -> str:
    if isinstance(error, TimeoutError):
        return "Database read timed out"
    cause = getattr(error, "orig", error)
    code = getattr(cause, "sqlstate", None)
    if code in {"42P01", "42703"}:
        return "Monitoring schema is missing or outdated. Check Drishti migrations"
    return f"Database read failed ({code or type(cause).__name__}). Check the Drishti database connection"


class AttemptScreen(ModalScreen[None]):
    BINDINGS = [Binding("escape", "dismiss", "Close")]

    def __init__(self, attempt_id: int) -> None:
        super().__init__()
        self.attempt_id = attempt_id

    def compose(self) -> ComposeResult:
        with Vertical(id="attempt-dialog"):
            yield Label(f"Attempt #{self.attempt_id}", classes="section-title")
            with VerticalScroll(id="attempt-scroll"):
                yield Static("Loading attempt…", id="attempt-detail", markup=False)
            yield Footer()

    def on_mount(self) -> None:
        self.query_one("#attempt-scroll").focus()
        self.run_worker(self.load_attempt())

    async def load_attempt(self) -> None:
        detail = self.query_one("#attempt-detail", Static)
        try:
            async with read_only_session() as session:
                attempt = await inspect_attempt(session, self.attempt_id)
        except QUERY_ERRORS as error:
            detail.update(database_error(error))
            return
        if attempt is None:
            detail.update("This attempt is no longer available.")
            return

        content = Text()
        for label, value in (
            ("URL", attempt["url"]), ("Source", attempt["source"]), ("Outcome", attempt["outcome"]),
            ("HTTP", attempt["http_status"]), ("Started", attempt["started_at"]),
            ("Finished", attempt["finished_at"]), ("Error", attempt["error"]),
        ):
            content.append(f"{label}  ", style="bold cyan")
            content.append(clean(value) + "\n")

        content.append("\nStage events (UTC)\n", style="bold cyan")
        if not attempt["events"]:
            content.append("No stage events recorded.\n", style="dim")
        for event in attempt["events"]:
            content.append(f"{clock(event['at'])}  {clean(event['stage'])}  {clean(event['outcome'])}\n")
        detail.update(content)


class Monitor(App[None]):
    BINDINGS = [Binding("r", "refresh_snapshot", "Refresh"), Binding("q", "quit", "Quit")]
    CSS = """
    Screen { background: $surface; }
    #title { width: 1fr; padding: 0 1; text-style: bold; background: $primary-darken-3; }
    #status { width: 1fr; height: auto; padding: 0 1; color: $text-muted; }
    #status.stale { color: $warning; }
    #summary { height: auto; padding: 0 1; margin-bottom: 1; }
    #panels { height: 1fr; }
    #tables { height: 100%; min-height: 10; padding: 0 1; }
    .section { height: 1fr; min-height: 5; }
    .section-title { text-style: bold; padding: 0 1; background: $primary-darken-3; }
    .hint { color: $text-muted; padding: 0 1; }
    DataTable { height: 1fr; scrollbar-size: 1 1; }
    AttemptScreen { align: center middle; background: $background 70%; }
    #attempt-dialog { width: 92%; max-width: 112; height: 90%; border: round $primary; background: $surface; }
    #attempt-scroll { height: 1fr; padding: 1; }
    #attempt-detail { height: auto; }
    """

    def __init__(self, refresh: int, source_id: int | None) -> None:
        super().__init__()
        self.refresh_seconds = refresh
        self.source_id = source_id
        self.snapshot_at: datetime | None = None
        self.refresh_task: Worker[None] | None = None
        self.attempt_ids: list[str] = []

    def compose(self) -> ComposeResult:
        scope = "All sources" if self.source_id is None else f"Source #{self.source_id}"
        yield Label(f"Drishti Monitor   ·   Read only   ·   {scope}", id="title")
        yield Label("Connecting to PostgreSQL…", id="status", markup=False)
        yield Static(id="summary")
        with VerticalScroll(id="panels"):
            with Vertical(id="tables"):
                with Vertical(classes="section"):
                    yield Label("Workers · all sources", classes="section-title")
                    yield Label("Waiting for snapshot…", id="worker-hint", classes="hint")
                    yield DataTable(id="workers", show_cursor=False, zebra_stripes=True)
                with Vertical(classes="section"):
                    yield Label("Failed & blocked attempts · last 24h", classes="section-title")
                    yield Label("Waiting for snapshot…", id="failure-hint", classes="hint")
                    yield DataTable(id="failures", cursor_type="row", zebra_stripes=True)
        yield Footer()

    def on_mount(self) -> None:
        for table_id, columns in (("#workers", WORKER_COLUMNS), ("#failures", FAILURE_COLUMNS)):
            table = self.query_one(table_id, DataTable)
            for label, width in columns:
                table.add_column(label, width=width)
        self.query_one("#failures", DataTable).focus()
        self.set_interval(self.refresh_seconds, self.action_refresh_snapshot)
        self.action_refresh_snapshot()

    def action_refresh_snapshot(self) -> None:
        if self.refresh_task is None or self.refresh_task.is_finished:
            self.refresh_task = self.run_worker(self.refresh_snapshot())

    async def refresh_snapshot(self) -> None:
        status = self.query_one("#status", Label)
        try:
            snapshot = await load_snapshot(self.source_id)
        except QUERY_ERRORS as error:
            last = f"Stale · last snapshot {self.snapshot_at:%H:%M:%S} UTC" if self.snapshot_at else "Waiting for first snapshot"
            status.set_class(True, "stale")
            status.update(f"{last} · {database_error(error)}")
            return

        self.snapshot_at = snapshot.at
        status.set_class(False, "stale")
        status.update(f"Updated {snapshot.at:%H:%M:%S} UTC   ·   Refresh {self.refresh_seconds}s")
        self.query_one("#summary", Static).update(snapshot.summary())

        workers = self.query_one("#workers", DataTable)
        workers.clear()
        for worker in snapshot.workers:
            workers.add_row(*worker_cells(worker, snapshot.at))
        workers.display = bool(snapshot.workers)
        worker_hint = self.query_one("#worker-hint", Label)
        worker_hint.update("No worker heartbeats recorded.")
        worker_hint.display = not snapshot.workers

        failures = self.query_one("#failures", DataTable)
        row = failures.cursor_row
        selected = self.attempt_ids[row] if 0 <= row < len(self.attempt_ids) else None
        failures.clear()
        self.attempt_ids = [str(attempt["attempt_id"]) for attempt in snapshot.failures]
        for key, attempt in zip(self.attempt_ids, snapshot.failures, strict=True):
            failures.add_row(*failure_cells(attempt), key=key)
        if selected is not None and selected in self.attempt_ids:
            failures.move_cursor(row=self.attempt_ids.index(selected))
        hint = "Enter to inspect an attempt" if snapshot.failures else "No failed or blocked attempts in this window."
        self.query_one("#failure-hint", Label).update(hint)

    @on(DataTable.RowSelected, "#failures")
    def show_attempt(self, event: DataTable.RowSelected) -> None:
        if event.row_key.value is not None:
            self.push_screen(AttemptScreen(int(event.row_key.value)))


def print_snapshot(snapshot: Snapshot, source_id: int | None) -> None:
    console = Console()
    scope = "All sources" if source_id is None else f"Source #{source_id}"
    console.print(f"[bold]Drishti Monitor[/] · Read only · {scope} · {snapshot.at:%Y-%m-%d %H:%M:%S} UTC")
    console.print(snapshot.summary())
    for title, columns, rows in (
        ("Workers · all sources", WORKER_COLUMNS, [worker_cells(row, snapshot.at) for row in snapshot.workers]),
        ("Failed & blocked attempts · last 24h", FAILURE_COLUMNS, [failure_cells(row) for row in snapshot.failures]),
    ):
        if not rows:
            console.print(f"{title} · none")
            continue
        table = Table(title=title, title_justify="left", box=None)
        for label, width in columns:
            table.add_column(label, max_width=width, overflow="ellipsis")
        for row in rows:
            table.add_row(*row)
        console.print(table)


async def _load_visit(normalized_url: str, at: datetime | None) -> tuple[CrawlAttempt, CrawlAttempt]:
    # SQL logging goes to stdout, which belongs to the page body.
    engine.echo = False
    try:
        async with read_only_session() as session:
            return await find_visit(session, normalized_url, at)
    finally:
        await engine.dispose()


async def _load_versions(normalized_url: str) -> tuple[str, list[PageVersion]]:
    engine.echo = False
    try:
        async with read_only_session() as session:
            return await find_versions(session, normalized_url)
    finally:
        await engine.dispose()


async def _load_pair(
    normalized_url: str, from_number: int | None, to_number: int | None,
) -> tuple[str, DocumentVersion, DocumentVersion]:
    engine.echo = False
    try:
        async with read_only_session() as session:
            return await find_pair(session, normalized_url, from_number, to_number)
    finally:
        await engine.dispose()


async def _load_changes(limit: int, *, show_all: bool) -> PageChanges:
    engine.echo = False
    try:
        return await find_changes(read_only_session, limit=limit, show_all=show_all)
    finally:
        await engine.dispose()


async def _replay_one(normalized_url: str, *, apply: bool) -> Result:
    engine.echo = False
    try:
        return await replay_one(
            read_only_session, WARC_DIRECTORY, normalized_url, save_session=_saving_session if apply else None)
    finally:
        await engine.dispose()


async def _replay_all(cores: int, *, apply: bool) -> Summary:
    engine.echo = False
    try:
        async with read_only_session() as session:
            totals = await count_pages(session)
        summary = Summary(totals, apply=apply)
        # Shown only in a terminal, and removed at the end.
        with Progress(
            TextColumn("Reading pages"), BarColumn(), TextColumn("{task.completed:,} of {task.total:,} pages"),
            TaskProgressColumn(), TimeRemainingColumn(),
            console=Console(stderr=True), transient=True, disable=not sys.stderr.isatty(),
        ) as progress:
            task = progress.add_task("", total=totals.pages)
            async for results in replay_all(
                    read_only_session, WARC_DIRECTORY, cores=max(1, min(cores, totals.pages)),
                    save_session=_saving_session if apply else None):
                for result in results: summary.add(result)
                progress.advance(task)
        return summary
    finally:
        await engine.dispose()


async def run_monitor(refresh: int, source_id: int | None, once: bool) -> None:
    engine.echo = False
    try:
        if once:
            print_snapshot(await load_snapshot(source_id), source_id)
        else:
            await Monitor(refresh, source_id).run_async()
    finally:
        await engine.dispose()


_LOOP_FACTORY = asyncio.SelectorEventLoop if sys.platform == "win32" else None
app = typer.Typer(name="drishti", no_args_is_help=True, add_completion=False, pretty_exceptions_enable=False)
_raw_app = typer.Typer(no_args_is_help=True, help="Read or clean up the stored original responses.")
app.add_typer(_raw_app, name="raw")


@app.callback()
def main() -> None:
    """Drishti operator commands."""


@app.command()
def monitor(
    refresh: Annotated[int, typer.Option(min=5, help="Seconds between snapshots.")] = 15,
    source_id: Annotated[int | None, typer.Option(min=1, help="Filter crawl metrics and failures by source ID.")] = None,
    once: Annotated[bool, typer.Option("--once", help="Print one snapshot and exit.")] = False,
) -> None:
    """Watch the crawler in a read-only terminal dashboard."""
    try:
        asyncio.run(run_monitor(refresh, source_id, once), loop_factory=_LOOP_FACTORY)
    except QUERY_ERRORS as error:
        Console(stderr=True).print(database_error(error), markup=False)
        raise typer.Exit(1) from None


def _fail(message: str) -> typer.Exit:
    typer.echo(f"Error: {message}", err=True)
    return typer.Exit(1)


def _normalized(url: str) -> str:
    try:
        return normalize_url(url)
    except ValueError as error:
        raise typer.BadParameter(str(error), param_hint="URL") from None


@app.command()
def versions(url: Annotated[str, typer.Argument(help="Page URL.")]) -> None:
    """List every saved version of a page's text, oldest first.

    Original says what became of the server's response: "stored" can be read with
    `drishti raw show URL --at DATE`, "deleted" was removed by `drishti raw clean`,
    "not stored" was never kept, and "unknown" is a text from before versions existed.
    """
    try:
        found = asyncio.run(_load_versions(_normalized(url)), loop_factory=_LOOP_FACTORY)
    except NoVersions as error:
        raise _fail(str(error)) from None
    except QUERY_ERRORS as error:
        raise _fail(database_error(error)) from None
    typer.echo(terminal_text(version_lines(*found).encode()))


@app.command()
def changes(
    limit: Annotated[int, typer.Option(min=1, max=1000, help="Most changes to list.")] = 20,
    show_all: Annotated[bool, typer.Option("--all", help="Also list pages with only small changes.")] = False,
) -> None:
    """List the pages that changed, newest change first.

    Compares each saved version of a page with the one before it, like `drishti diff`.
    Pages with only small changes, such as a new "last updated" date, are only counted.
    """
    try:
        found = asyncio.run(_load_changes(limit, show_all=show_all), loop_factory=_LOOP_FACTORY)
    except QUERY_ERRORS as error:
        raise _fail(database_error(error)) from None
    if sys.stdout.isatty():
        _show_missing_characters_as_codes()
        # A command longer than the window must not be cut off.
        Console().print(found, crop=False)
    else:
        _print_text("\n".join(line.plain for line in found.lines()))


@app.command()
def diff(
    url: Annotated[str, typer.Argument(help="Page URL.")],
    from_number: Annotated[int | None, typer.Option(
        "--from", help="Version to compare from. Default: the one before --to.")] = None,
    to_number: Annotated[int | None, typer.Option("--to", help="Version to compare to. Default: the newest.")] = None,
    show_all: Annotated[bool, typer.Option("--all", help="Also show the small changes that are normally hidden.")] = False,
) -> None:
    """Show what changed between two saved versions of a page's text.

    Removed lines begin with "-" and added lines with "+".
    The older version always comes first, even if --from is higher than --to.
    Changes without meaning, such as a new "last updated" date, are only counted.
    """
    try:
        canonical_url, old, new = asyncio.run(
            _load_pair(_normalized(url), from_number, to_number), loop_factory=_LOOP_FACTORY)
    except (NoVersions, NoPair) as error:
        raise _fail(str(error)) from None
    except QUERY_ERRORS as error:
        raise _fail(database_error(error)) from None
    _print_diff(canonical_url, old, new, show_all=show_all)


def _print_diff(
    canonical_url: str, old: DocumentVersion, new: DocumentVersion, *, show_all: bool, same_original: bool = True,
) -> None:
    if sys.stdout.isatty():
        _show_missing_characters_as_codes()
        Console().print(DiffView(canonical_url, old, new, show_all, same_original))
    else:
        _print_text(diff_text(canonical_url, old, new, show_all=show_all, same_original=same_original))


def _show_missing_characters_as_codes() -> None:
    # A console with an old encoding does not have every character, and would fail.
    if isinstance(sys.stdout, TextIOWrapper): sys.stdout.reconfigure(errors="backslashreplace")


def _print_text(text: str) -> None:
    """Print text that can contain anything from a page."""
    safe = terminal_text(text.encode())
    if sys.stdout.isatty():
        _show_missing_characters_as_codes()
        typer.echo(safe)
    else:
        # In a file or a pipe, Windows would use an old encoding that has no emoji and fail.
        typer.echo(safe.encode())


@app.command()
def replay(
    url: Annotated[str | None, typer.Argument(help="Page URL. Without it, every page is read.")] = None,
    cores: Annotated[int | None, typer.Option(help=(
        "Processor cores to use for all pages. Without this option, half of the available ones, "
        f"but at most {_MAX_DEFAULT_CORES}. A single page always uses one."))] = None,
    apply: Annotated[bool, typer.Option("--apply", help=(
        "Really save the new texts, each as a new version. Without this, nothing is saved."))] = False,
) -> None:
    """Preview what today's parser would change in the saved text of pages, or save it.

    Reads the newest saved original of each page again, without downloading anything.
    Only web pages are read, not feeds, sitemaps or API answers.
    A new text is saved only if a newer parser is the only reason for it.
    """
    available = min(os.process_cpu_count() or 1, MAX_PROCESSES)
    if cores is None:
        cores = min(max(1, available // 2), _MAX_DEFAULT_CORES)
    elif not 1 <= cores <= available:
        raise typer.BadParameter(
            f"{cores} is not possible. Use a number from 1 to {available}, the available cores.", param_hint="--cores")
    again = "What was saved so far stays, and another run saves the rest. " if apply else ""
    try:
        if url is None:
            _print_text(asyncio.run(_replay_all(cores, apply=apply), loop_factory=_LOOP_FACTORY).text())
            return
        result = asyncio.run(_replay_one(_normalized(url), apply=apply), loop_factory=_LOOP_FACTORY)
    except (NoVersions, CannotReplay) as error:
        raise _fail(str(error)) from None
    except BrokenProcessPool:
        raise _fail("A process that reads pages ended unexpectedly, perhaps because the memory was full. "
                    f"Not all pages were read. {again}Try again with a smaller number for --cores") from None
    except QUERY_ERRORS as error:
        raise _fail(f"{again}{database_error(error)}") from None
    _print_result(result, apply=apply)


def _print_result(result: Result, *, apply: bool) -> None:
    date = utc_text(result.visited_at)
    reason = f": {short(result.reason)}" if result.reason else ""
    if result.outcome is Outcome.SAME:
        _print_text(f"URL: {result.url}\n\nNothing {'changed' if apply else 'would change'}. Today's parser reads "
                    f"the same text from the original of {date}.")
    elif result.new is None:
        raise _fail(terminal_text(f"Cannot compare {result.url}, original of {date}. "
                                  f"{result.outcome.value.capitalize()}{reason}".encode()))
    elif result.old is None:
        title = " ".join(result.new.title.split())
        _print_text(f"URL: {result.url}\n\n{'' if apply else f'This page would change{reason}. '}From the original of {date}, today's "
                    f"parser reads {len(result.new.body or ''):,} characters of text with the title: {title}")
    else:
        _print_diff(result.url, result.old, result.new, show_all=False, same_original=result.same_original)
        _print_text("" if apply else f"\nThis page would change{reason}.")
    if not apply:
        _print_text((f"--apply would not save it: {result.not_saved}.\n" if result.not_saved else "")
                    + "This was a preview. Nothing was saved.")
    elif result.not_saved:
        raise _fail(f"The new text was not saved: {result.not_saved}")
    elif result.outcome is Outcome.CHANGED:
        _print_text("Saved as a new version. The older versions are kept.")
    elif result.saved:
        _print_text("Noted that this parser version reads the same text.")
    else:
        _print_text("Nothing had to be saved.")


def _size(count: int) -> str:
    size = float(count)
    for unit in ("bytes", "KB", "MB"):
        if size < 1000:
            return f"{size:.0f} {unit}" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1000
    return f"{size:.1f} GB"


def _result_line(result: FileResult) -> str:
    if result.skipped is not None:
        return f"{result.name}: skipped with {result.removable:,} replaced originals: {result.skipped}"
    action = f"rewrite with {result.kept:,} other records" if result.kept else "delete the file"
    line = (f"{result.name}: {result.removable:,} replaced originals, {action}, "
            f"frees {_size(result.freed)} of {_size(result.size)}")
    return line + (". Another program has the old file open, so the next run deletes it" if result.waiting else "")


async def _clean_raw(apply: bool) -> None:
    engine.echo = False
    changed: list[FileResult] = []
    skipped = 0
    try:
        async for result in clean_raw(SessionFactory, WARC_DIRECTORY, apply=apply):
            typer.echo(terminal_text(_result_line(result).encode()))
            if result.skipped is None:
                changed.append(result)
            else:
                skipped += 1
    finally:
        await engine.dispose()
    typer.echo(
        f"{'Deleted' if apply else 'Would delete'} {sum(result.removable for result in changed):,} replaced originals "
        f"in {len(changed):,} files and free{'d' if apply else ''} {_size(sum(result.freed for result in changed))}. "
        f"Skipped {skipped:,} files."
    )


@_raw_app.command("clean")
def raw_clean(
    apply: Annotated[bool, typer.Option("--apply", help="Really delete. Without this, nothing is changed.")] = False,
) -> None:
    """Delete originals that a newer one replaced at least 30 days ago.

    A page's newest original always stays. A deleted original cannot be shown or
    replayed again.
    """
    if not apply:
        typer.echo("Preview. Nothing is changed. Add --apply to delete.")
        if waiting := interrupted(WARC_DIRECTORY):
            typer.echo(f"An earlier cleanup was interrupted in {waiting:,} files. --apply finishes it first.")
    typer.echo(f"Originals that were replaced at least {REPLACED_ORIGINAL_PERIOD.days} days ago:")
    try:
        asyncio.run(_clean_raw(apply), loop_factory=_LOOP_FACTORY)
    except CleanError as error:
        raise _fail(str(error)) from None
    except QUERY_ERRORS as error:
        raise _fail(f"{database_error(error)}. Nothing is lost. Run the command again") from None


@_raw_app.command()
def show(
    url: Annotated[str, typer.Argument(help="Page URL.")],
    at: Annotated[str | None, typer.Option(
        help="Show the newest visit at or before this date (the whole day) or timestamp, in UTC.")] = None,
    output: Annotated[Path | None, typer.Option(
        "--output", "-o", help="Save the body to this new file. Windows PowerShell changes the bytes of a > redirect.")] = None,
) -> None:
    """Print the stored body of a page. Details and response headers go to stderr."""
    try:
        moment = None if at is None else parse_at(at)
    except (ValueError, OverflowError):
        raise typer.BadParameter("Use a date like 2026-12-27 or a timestamp like 2026-12-27T08:30:00Z",
                                 param_hint="--at") from None
    normalized_url = _normalized(url)
    try:
        visit, source = asyncio.run(_load_visit(normalized_url, moment), loop_factory=_LOOP_FACTORY)
        try:
            answer, body = read_visit(WARC_DIRECTORY, visit, source)
        except RawRecordError:
            # A cleanup may have moved the record after the lookup, so look again once.
            visit, source = asyncio.run(_load_visit(normalized_url, moment), loop_factory=_LOOP_FACTORY)
            answer, body = read_visit(WARC_DIRECTORY, visit, source)
    except (NoStoredPage, RawRecordError) as error:
        raise _fail(str(error)) from None
    except QUERY_ERRORS as error:
        raise _fail(database_error(error)) from None

    typer.echo(describe(answer, body, visit, source) + "\n", err=True)
    if output is not None:
        try:
            with open(output, "xb") as file:
                file.write(body)
        except OSError as error:
            raise _fail(f"Cannot write {output}: {error.strerror}") from None
    elif sys.stdout.isatty():
        typer.echo(terminal_text(body))
    else:
        sys.stdout.buffer.write(body)
        sys.stdout.flush()
