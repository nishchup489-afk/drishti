"""`drishti changes` on pages crawled by the real job (PostgreSQL).

Needs TEST_DATABASE_URL: a migrated, dedicated database with "test" in its name.
"""
import asyncio
import io
import re
import sys
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
import typer.testing
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import OperationalError

from crawler import change_recorder, monitor, page_changes
from crawler.change_recorder import record_changes
from crawler.frontier.repository import enqueue_targets
from db.models.document_version import DocumentVersion
from db.models.documents import Document
from db.schemas.crawler_frontier import CrawlTargetCreate
from tests.http_doubles import one_hop_response
from tests.raw_site import ok, page

START = datetime(2026, 5, 3, 8, 30, tzinfo=timezone.utc)
ALL_CHECKED = "All saved versions were checked."
BOTTOM = "Compared {} of neighbouring versions."


def dated(day, words="A Python generator yields values."):
    return page(f"{words}</p><p>Updated {day} May 2026")


@pytest_asyncio.fixture
async def pages(site, raw_command):
    """The site in a database without any other version. raw_command sets up the database."""
    async with site.factory() as session, session.begin():
        await session.execute(delete(DocumentVersion))
    return site


@pytest.fixture
def run(pages):
    async def run(*options, charset="utf-8"):
        return await asyncio.to_thread(
            typer.testing.CliRunner(charset=charset).invoke, monitor.app, ["changes", *options])

    return run


@pytest.fixture(params=[False, True], ids=["not recorded", "recorded"])
def listed(pages, run, request):
    """Run the command and return the listed changes and the lines below them.

    The output must be the same if the indexer has recorded the changes before.
    """
    async def listed(*options):
        if request.param: await record_changes(pages.factory)
        result = await run(*options)
        assert result.exit_code == 0, result.output
        *entries, bottom = result.stdout.strip().split("\n\n")
        return [] if entries == ["No changes found."] else entries, bottom.splitlines()

    return listed


async def crawl(site, *htmls):
    for html in htmls:
        await site.crawl(ok(html))


async def other_page(site, name):
    """Go on with another page of the same source."""
    site.url = f"https://example.com/docs/{name}"
    async with site.factory() as session, session.begin():
        await enqueue_targets(session, [CrawlTargetCreate(
            source_id=site.source_id, fetch_url=site.url, normalized_url=site.url)])


async def set_versions(site, *numbers, **values):
    async with site.factory() as session, session.begin():
        await session.execute(update(DocumentVersion).values(**values).where(
            DocumentVersion.version_no.in_(numbers),
            DocumentVersion.document_id == select(Document.id).where(Document.canonical_url == site.url).scalar_subquery()))


async def set_times(site):
    """Give all versions times of one hour apart, in the order in which they were saved."""
    async with site.factory() as session, session.begin():
        for number, version in enumerate(await session.scalars(select(DocumentVersion).order_by(DocumentVersion.id))):
            version.fetched_at = START + timedelta(hours=number)


def commands(entries):
    return [entry.splitlines()[1].strip() for entry in entries]


def command(site, old, new):
    return f"poetry run drishti diff {site.url} --from {old} --to {new}"


async def test_entry_has_everything_that_is_needed(pages, listed):
    await crawl(pages, *(page(f"</p><h2>Plans</h2><p>The Pro plan costs {price} a month.</p>{more}<p>Updated {day} May 2026")
                         for price, day, more in (("$20", 3, ""), ("$25", 4, "<p>Prices went up.</p>"))))
    await set_times(pages)
    assert await listed() == ([
        "3 May 2026, 09:30 UTC  Generators\n"
        f"  {command(pages, 1, 2)}\n"
        "  1 change  +2 -1 lines  1 small change hidden\n"
        "  Under: Plans"], [BOTTOM.format("1 pair"), ALL_CHECKED])


async def test_newest_change_comes_first_and_a_first_version_is_no_change(pages, listed):
    first = pages.url
    await crawl(pages, page("One."), page("Two."))
    await other_page(pages, "second")
    await crawl(pages, page("One."), page("Two."), page("Three."))
    await set_versions(pages, 2, fetched_at=START)
    await other_page(pages, "third")
    await crawl(pages, page("One."))
    entries, bottom = await listed()
    second = "https://example.com/docs/second"
    assert commands(entries) == [f"poetry run drishti diff {second} --from 2 --to 3", f"poetry run drishti diff {first} --from 1 --to 2",
                                 f"poetry run drishti diff {second} --from 1 --to 2"]
    assert bottom == [BOTTOM.format("3 pairs"), ALL_CHECKED]


async def test_small_changes_are_counted_and_all_lists_them(pages, listed):
    await crawl(pages, dated(3), dated(4), dated(5, "A Python generator returns values."),
                page("A Python generator returns values.</p><p>Updated 6 May 2026</p><p>5 views"),
                page("A Python generator returns values.</p><p>Updated 7 May 2026</p><p>6 views"))
    names = "last updated date (2), view or comment count (1)"
    entries, bottom = await listed()
    assert commands(entries) == [command(pages, 3, 4), command(pages, 2, 3)]
    assert "1 small change hidden" in entries[1]
    assert bottom[1] == f"2 pairs had only small changes: {names}. Not listed. Add --all to see them."
    entries, bottom = await listed("--all")
    assert commands(entries) == [command(pages, number, number + 1) for number in (4, 3, 2, 1)]
    assert "No real changes  2 small changes shown: last updated date, view or comment count" in entries[0]
    assert bottom[1] == f"2 pairs had only small changes: {names}. Shown because of --all."


async def test_pair_without_a_changed_line_is_counted(pages, listed):
    # Bold text inside the heading changes the saved heading but not the line.
    await crawl(pages, *(page(f"</p><h2>{heading}</h2><p>Python text.") for heading in ("Generators", "Gen<b>erators</b>")))
    assert await listed() == ([], [
        BOTTOM.format("1 pair"), "1 pair had no changed line. Not listed. Add --all to see them.", ALL_CHECKED])
    [entry], _ = await listed("--all")
    assert entry.splitlines()[2:] == ["  No real changes"]


@pytest.mark.parametrize("options", [(), ("--all",)])
@pytest.mark.parametrize("old, new", [
    (dated(3), dated(4)),
    (dated(4), dated(5, "Other words.")),
    (page("One.</p><p>10,000 views"), page("One.</p><p>5,000 views")),
    (page("One.</p><p>12 comments"), page("One.</p><p>11 comments")),
    (page("One.</p><p>12 comments"), page("One.</p><p>13 comments")),
    (page("Two words.</p><p>Three more words."), page("Two words. Three more words.")),
    (page("One.</p><p>Two."), page("One.")),
])
async def test_both_commands_agree(pages, listed, old, new, options):
    await crawl(pages, old, new)
    result = await asyncio.to_thread(typer.testing.CliRunner().invoke, monitor.app, ["diff", pages.url, *options])
    assert result.exit_code == 0
    entries, _ = await listed(*options)
    real = "No real changes." not in result.stdout
    assert commands(entries) == ([command(pages, 1, 2)] if real or options else [])
    removed, added = (len(re.findall(rf"^{sign} ", result.stdout, re.MULTILINE)) for sign in ("-", r"\+"))
    if real:
        # A small change has lines of its own, which the list does not count.
        small_lines = result.stdout.count("(small change: ")
        assert f"+{added - small_lines} -{removed - small_lines} lines" in entries[0]
    small = re.search(r"\d+ small changes? (?:hidden|shown)", result.stdout)
    assert not entries or (small[0] in entries[0] if small else "small" not in entries[0])


async def test_change_of_the_parser_is_marked(pages, listed):
    await crawl(pages, page("One."), page("Two."), page("Three."))
    await set_versions(pages, 3, extractor_version=99)
    entries, _ = await listed()
    assert entries[0].splitlines()[-1] == (
        "  Drishti's parser changed between these versions. This may not be a change of the page.")
    assert "parser" not in entries[1]


async def test_texts_from_before_versions_existed_are_skipped(pages, listed):
    await crawl(pages, page("One."), page("Two."), page("Three."), page("Four."))
    await set_versions(pages, 1, 2, extractor_version=None)
    entries, bottom = await listed("--all")
    assert commands(entries) == [command(pages, 3, 4)]
    assert bottom == [BOTTOM.format("1 pair"), "Skipped 2 pairs with a text from before Drishti kept versions.", ALL_CHECKED]


async def test_change_of_a_removed_page_stays(pages, listed):
    await crawl(pages, page("One."), page("Two."))
    await pages.crawl(one_hop_response(404, {}))
    async with pages.factory() as session:
        assert not await session.scalar(select(Document.is_available).where(Document.canonical_url == pages.url))
    entries, _ = await listed()
    assert commands(entries) == [command(pages, 1, 2)]


@pytest.mark.parametrize("batch", [1, 2, 3, 1000])
async def test_equal_times_repeat_and_lose_nothing(pages, listed, monkeypatch, batch):
    monkeypatch.setattr(page_changes, "_ROWS", batch)
    monkeypatch.setattr(page_changes, "_PAIRS", 2)
    await crawl(pages, *(page(f"Text {number}.") for number in range(1, 7)))
    await set_versions(pages, *range(1, 7), fetched_at=START)
    entries, bottom = await listed()
    assert commands(entries) == [command(pages, number, number + 1) for number in (5, 4, 3, 2, 1)]
    assert bottom == [BOTTOM.format("5 pairs"), ALL_CHECKED]


@pytest.mark.parametrize("limit, shown", [(1, 1), (3, 3), (4, 4), (9, 4)])
async def test_limit(pages, listed, limit, shown):
    await crawl(pages, *(page(f"Text {number}.") for number in range(1, 6)))
    await set_times(pages)
    entries, bottom = await listed("--limit", str(limit))
    assert len(entries) == shown and bottom[0].startswith(f"Compared {shown} pair")
    # The fourth change is the last one, so nothing is left even if the limit is reached.
    assert bottom[-1] == (ALL_CHECKED if limit >= 4 else (
        f"Stopped after {limit} change{'s' if limit > 1 else ''}. Versions from 3 May 2026, {12 - limit}:30 UTC and "
        "older were not all checked. Use a higher --limit to look further.").replace(" 9:30", " 09:30"))


@pytest.mark.parametrize("limit", ["0", "1001"])
async def test_limit_that_is_not_possible(run, limit):
    assert (await run("--limit", limit)).exit_code == 2


async def test_default_limit(pages, listed):
    await crawl(pages, *(page(f"Text {number}.") for number in range(1, 23)))
    entries, bottom = await listed()
    assert len(entries) == 20 and bottom[-1].startswith("Stopped after 20 changes.")


async def test_search_ends_if_nearly_all_changes_are_small(pages, listed, monkeypatch):
    monkeypatch.setattr(page_changes, "_MIN_COMPARISONS", 2)
    monkeypatch.setattr(page_changes, "_COMPARISONS_PER_CHANGE", 2)
    await crawl(pages, page("One."), *(dated(day) for day in range(3, 7)))
    await set_times(pages)
    entries, bottom = await listed("--limit", "1")
    assert entries == [] and bottom[0] == BOTTOM.format("2 pairs") and bottom[-1] == (
        "Stopped after 2 comparisons. Versions from 3 May 2026, 10:30 UTC and older were not all checked. "
        "Use a higher --limit to look further.")
    # A higher limit finds the change that is further back.
    entries, bottom = await listed("--limit", "2")
    assert commands(entries) == [command(pages, 1, 2)] and bottom[-1] == ALL_CHECKED


async def test_search_ends_among_many_first_versions(pages, listed, monkeypatch):
    monkeypatch.setattr(page_changes, "_ROWS", 2)
    monkeypatch.setattr(page_changes, "_MIN_COMPARISONS", 2)
    monkeypatch.setattr(page_changes, "_COMPARISONS_PER_CHANGE", 2)
    monkeypatch.setattr(page_changes, "_VERSIONS_PER_COMPARISON", 1)
    await crawl(pages, page("One."), page("Two."))
    for name in "abc":
        await other_page(pages, f"new-{name}")
        await crawl(pages, page(name))
    await set_times(pages)
    entries, bottom = await listed("--limit", "1")
    assert entries == [] and bottom[-1].startswith(
        "Stopped after 2 saved versions. Versions from 3 May 2026, 11:30 UTC and older were not all checked.")
    entries, bottom = await listed("--limit", "3")
    assert len(entries) == 1 and bottom[-1] == ALL_CHECKED


async def test_page_that_is_deleted_during_the_search(pages, listed, monkeypatch):
    await crawl(pages, page("One."), page("Two."))
    real, loop = page_changes._read_rows, asyncio.get_running_loop()

    async def remove():
        async with pages.factory() as session, session.begin():
            await session.execute(delete(Document).where(Document.canonical_url == pages.url))

    async def read_then_remove(*arguments):
        rows = await real(*arguments)
        await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(remove(), loop))
        return rows

    monkeypatch.setattr(page_changes, "_read_rows", read_then_remove)
    assert await listed() == ([], [BOTTOM.format("0 pairs"), ALL_CHECKED])


async def test_no_transaction_is_open_during_a_comparison(pages, listed, monkeypatch):
    await crawl(pages, page("One."), page("Two."))
    real, seen = page_changes.compare_versions, []

    opened = 0
    real_session = monitor.read_only_session

    @monitor.asynccontextmanager
    async def count_sessions():
        nonlocal opened
        opened += 1
        async with real_session() as session:
            yield session
        opened -= 1

    monkeypatch.setattr(monitor, "read_only_session", count_sessions)
    monkeypatch.setattr(page_changes, "compare_versions", lambda *a, **k: (seen.append(opened), real(*a, **k))[1])
    await listed()
    assert seen == [0]


async def test_only_what_is_listed_or_not_recorded_is_compared(pages, run, monkeypatch):
    await crawl(pages, dated(3), dated(4), dated(5), dated(6, "Other words."))
    await record_changes(pages.factory)
    await crawl(pages, dated(7, "Other words."), dated(8, "New words."))
    real, compared = page_changes.compare_versions, []
    monkeypatch.setattr(page_changes, "compare_versions", lambda old, new, **options: (
        compared.append(new.version_no), real(old, new, **options))[1])
    before = (await run()).stdout
    assert compared == [6, 5, 4] and "2 changes" not in before
    assert "3 pairs had only small changes: last updated date (3)." in before
    await record_changes(pages.factory)
    compared.clear()
    assert (await run()).stdout == before and compared == [6, 4]
    # The rows of other rules do not count.
    monkeypatch.setattr(page_changes, "NOISE_RULES_VERSION", change_recorder.NOISE_RULES_VERSION + 1)
    compared.clear()
    assert (await run()).stdout == before and compared == [6, 5, 4, 3, 2]


@pytest.mark.parametrize("options", [(), ("--all",)])
async def test_nothing_saved_yet(listed, options):
    assert await listed(*options) == ([], [BOTTOM.format("0 pairs"), ALL_CHECKED])


async def test_database_error(run, monkeypatch):
    def refuse():
        raise OperationalError("SELECT", {}, OSError("refused"))

    monkeypatch.setattr(monitor, "SessionFactory", refuse)
    result = await run()
    assert result.exit_code == 1 and result.stdout == "" and result.stderr.startswith("Error: Database read failed")


@pytest.mark.parametrize("recorded", [False, True])
@pytest.mark.parametrize("options", [(), ("--all",)])
async def test_nothing_is_written(pages, run, options, recorded):
    async def rows():
        """Every row of every table, with the transaction that wrote it."""
        async with pages.factory() as session:
            tables = (await session.scalars(text(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"))).all()
            return {table: (await session.scalars(text(
                f'SELECT xmin::text || row_to_json(t)::text FROM "{table}" t ORDER BY 1'))).all() for table in tables}

    await crawl(pages, dated(3), dated(4), dated(5, "Other words."))
    if recorded: await record_changes(pages.factory)
    before = await rows()
    assert before["document_version"] and before["crawl_attempt"] and bool(before["change"]) == recorded
    assert "drishti diff" in (await run(*options)).stdout
    assert await rows() == before


HOSTILE = "\x1b]0;x\x07[red]Hot[/red] [link=https://example.com]here[/link] :rocket: \u202e\n\n  Text "


async def test_hostile_and_long_text(pages, run):
    await crawl(pages, page("One."), page("Two."))
    headings = [f"{HOSTILE}{number}" for number in range(5)]
    await set_versions(pages, 2, title=HOSTILE + "x" * 100_000, metadata_={"headings": headings},
                       body="\n".join(line for number in range(5) for line in (
                           " ".join(headings[number].split()), f"New {number}.")))
    stdout = (await run()).stdout
    assert not {"\x1b", "\x07", "\u202e"} & set(stdout) and len(stdout) < 1_500
    lines = stdout.splitlines()
    assert r"\x1b]0;x\x07[red]Hot[/red] [link=https://example.com]here[/link] :rocket: \u202e Text xxx" in lines[0]
    assert lines[0].endswith("x...") and lines[3].endswith(" and 2 more") and lines[4] == ""


@pytest.mark.parametrize("path, shown", [
    ("a?b=1&c=2", 'poetry run drishti diff "https://example.com/a?b=1&c=2" --from 1 --to 2'),
    ("a;b|(c)", 'poetry run drishti diff "https://example.com/a;b|(c)" --from 1 --to 2'),
    ("%20a,b", 'poetry run drishti diff "https://example.com/%20a,b" --from 1 --to 2'),
    *((path, f"poetry run drishti diff https://example.com/{path} --from 1 --to 2")
      for path in ("%D9%85%D8%B1", "a%20b%20c", "%20long%20", "%AB%CD")),
    *((path, f"https://example.com/{path} from version 1 to 2 (this URL has characters that a shell may run)")
      for path in ("$(calc)", "`calc`", 'a"&calc"', "a!b", "a\N{RIGHT DOUBLE QUOTATION MARK};calc",
                   "%CD%20", "%20%CD%20", "%cd%20", "%DATE%20", "%date%20", "%CD:~0,1%20", "a?b=%DEBUG%20&c",
                   "%C3%A9cole%20")),
])
async def test_url_cannot_run_a_program_in_a_shell(pages, listed, path, shown):
    await crawl(pages, page("One."), page("Two."))
    async with pages.factory() as session, session.begin():
        await session.execute(update(Document).where(Document.canonical_url == pages.url)
                              .values(canonical_url=f"https://example.com/{path}"))
    try:
        entries, _ = await listed()
    finally:
        async with pages.factory() as session, session.begin():
            await session.execute(delete(Document).where(Document.source_id == pages.source_id))
    assert commands(entries) == [shown]


async def test_emoji_in_a_pipe_with_an_old_windows_encoding(pages, run):
    await crawl(pages, page("One."), page("Two."))
    await set_versions(pages, 2, title="Python \N{ROCKET}")
    result = await run(charset="cp1252")
    assert result.exit_code == 0 and "Python \N{ROCKET}".encode() in result.stdout_bytes


class Terminal(io.TextIOWrapper):
    def isatty(self):
        return True


@pytest.mark.parametrize("encoding, rocket", [("utf-8", "\N{ROCKET}"), ("cp1252", r"\U0001f680")])
@pytest.mark.parametrize("no_color", [False, True])
@pytest.mark.parametrize("width", [80, 30])
async def test_terminal(pages, monkeypatch, encoding, rocket, no_color, width):
    await crawl(pages, dated(3), dated(4, "Other words."), dated(5, "Other words."))
    await set_versions(pages, 2, 3, title="Python \N{ROCKET} " + "many words " * 6)
    await set_versions(pages, 2, extractor_version=99)
    monkeypatch.setattr("rich.console.detect_legacy_windows", lambda: False)
    for name in ("FORCE_COLOR", "NO_COLOR", "TTY_COMPATIBLE"): monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("COLUMNS", str(width))
    if no_color: monkeypatch.setenv("NO_COLOR", "1")
    screen = Terminal(io.BytesIO(), encoding=encoding)
    monkeypatch.setattr(sys, "stdout", screen)
    await asyncio.to_thread(monitor.app, ["changes", "--all"], standalone_mode=False)
    screen.flush()
    output = screen.buffer.getvalue().decode(encoding)
    assert ("\x1b[32m" in output) is not no_color and ("\x1b[33m" in output) is not no_color
    # Small changes are dimmed, also without colors.
    assert "\x1b[2m" in output
    rows = re.sub(r"\x1b\[[\d;]*m", "", output).splitlines()
    # The command stays in one piece, so that it can be copied.
    assert [row for row in rows if "drishti" in row and "--from" in row] == [
        f"  {command(pages, 2, 3)}", f"  {command(pages, 1, 2)}"]
    assert any(rocket in row for row in rows)
    assert all(len(row) <= width + 9 for row in rows if "--from" not in row)
    assert any(row.startswith("  Drishti's parser") for row in rows)
