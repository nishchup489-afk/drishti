"""`drishti diff` on pages crawled by the real job (PostgreSQL).

Needs TEST_DATABASE_URL: a migrated, dedicated database with "test" in its name.
"""
import asyncio
import io
import re
import sys

import pytest
import typer.testing
from sqlalchemy import func, select, update

from crawler import monitor
from db.models.document_version import DocumentVersion
from db.models.documents import Document
from tests.raw_site import ok, page

FIRST, SECOND, THIRD = (page(f"Python text number {number}.") for number in (1, 2, 3))
# The first two differ only in noise.
DATED = [page("A Python generator yields values.</p><p>Updated 3 May 2026"),
         page("A Python generator yields values.</p><p>Updated 4 May 2026"),
         page("A Python generator returns values.</p><p>Updated 5 May 2026")]

LISTS_DIFFER = "Drishti also saved another list of headings or code blocks, but found no changed line for it."


@pytest.fixture
def diff_command(site, raw_command):
    """Run `drishti diff` on the test database, which raw_command has set up."""
    async def run(*options, url=site.url):
        return await asyncio.to_thread(typer.testing.CliRunner().invoke, monitor.app, ["diff", url, *options])

    return run


async def crawl(site, *pages):
    for html in pages:
        await site.crawl(ok(html))


async def shown(diff_command, *options):
    """The version numbers in the output, and everything below them."""
    result = await diff_command(*options)
    assert result.exit_code == 0, result.output
    head, below = result.stdout.split("\n\n", 1)
    return [int(line.split()[2].rstrip(",")) for line in head.splitlines()[1:]], below.strip()


async def set_versions(site, number, **values):
    async with site.factory() as session, session.begin():
        await session.execute(update(DocumentVersion).values(**values).where(
            DocumentVersion.version_no == number,
            DocumentVersion.document_id == select(Document.id).where(Document.canonical_url == site.url).scalar_subquery()))


def change(old, new):
    return f"Text\n- Python text number {old}.\n+ Python text number {new}."


@pytest.mark.parametrize("options, numbers", [
    ((), [2, 3]),
    (("--from", "1"), [1, 3]),
    (("--to", "2"), [1, 2]),
    (("--from", "1", "--to", "3"), [1, 3]),
    (("--from", "3", "--to", "1"), [1, 3]),
])
async def test_choice_of_versions(site, diff_command, options, numbers):
    await crawl(site, FIRST, SECOND, THIRD)
    assert await shown(diff_command, *options) == (numbers, change(*numbers))


async def test_header_names_the_page_and_the_dates(site, diff_command):
    await crawl(site, FIRST, SECOND)
    listed = await asyncio.to_thread(typer.testing.CliRunner().invoke, monitor.app, ["versions", site.url])
    dates = [line.split()[1] for line in listed.stdout.splitlines()[3:]]
    result = await diff_command()
    assert result.stdout.splitlines()[:3] == [
        f"URL:  {site.url}", f"From: version 1, {dates[0]}", f"To:   version 2, {dates[1]}"]


async def test_noise_is_counted_and_all_shows_it(site, diff_command):
    await crawl(site, *DATED)
    real = "Text\n- A Python generator yields values.\n+ A Python generator returns values."
    dates = "Text (small change: last updated date)\n- Updated {} May 2026\n+ Updated {} May 2026"
    assert await shown(diff_command, "--to", "2") == (
        [1, 2], "No real changes.\n1 small change hidden: last updated date. Add --all to see it.")
    assert await shown(diff_command, "--to", "2", "--all") == (
        [1, 2], f"{dates.format(3, 4)}\n\nNo real changes.\n1 small change shown because of --all: last updated date.")
    assert await shown(diff_command) == (
        [2, 3], f"{real}\n\n1 small change hidden: last updated date. Add --all to see it.")
    assert await shown(diff_command, "--all") == (
        [2, 3], f"{real}\n\n{dates.format(4, 5)}\n\n1 small change shown because of --all: last updated date.")


async def test_versions_with_the_same_text(site, diff_command):
    await crawl(site, FIRST, SECOND, FIRST)
    assert await shown(diff_command, "--from", "1") == ([1, 3], "No real changes.")


async def test_difference_that_is_in_no_line_is_mentioned(site, diff_command):
    # Bold text inside the heading changes the saved heading but not the line.
    old, new = (page(f"</p><h2>{heading}</h2><p>Python text.") for heading in ("Generators", "Gen<b>erators</b>"))
    await crawl(site, old, new)
    assert await shown(diff_command) == ([1, 2], (
        f"No real changes.\n{LISTS_DIFFER}"))


async def test_heading_with_an_uncertain_place_is_mentioned_next_to_another_change(site, diff_command):
    # "Install" is also a list item, so it is not certain which line stopped being a heading.
    old, new = (page(f"</p><ul><li>Install</li></ul><{tag}>Install</{tag}><p>Python {tag}.") for tag in ("h2", "div"))
    await crawl(site, old, new)
    _, below = await shown(diff_command)
    assert "- Python h2." in below and "+ Python div." in below and below.endswith(LISTS_DIFFER)


@pytest.mark.parametrize("versions, note", [
    ((None, 1), "does not know if it read both versions in the same way"),
    ((None, None), "does not know if it read both versions in the same way"),
    ((1, 2), "the way Drishti reads pages changed"),
])
async def test_note_if_the_crawler_may_have_changed(site, diff_command, versions, note):
    await crawl(site, FIRST, SECOND)
    for number, version in enumerate(versions, 1):
        await set_versions(site, number, extractor_version=version)
    _, below = await shown(diff_command)
    assert below.startswith("Note: ") and note in below.splitlines()[0] and below.endswith(change(1, 2))


async def test_control_characters_are_made_visible(site, diff_command):
    await crawl(site, FIRST)
    await crawl(site, page("Python &#27;[31mred&#x202e; &#x2028;text."))
    await set_versions(site, 2, metadata_={"headings": ["\x1b[2J"]}, title="\x1b]0;x\x07", body="\x1b[2J\nPython \x9b1mtext")
    result = await diff_command()
    assert result.exit_code == 0 and not {"\x1b", "\x9b", "\x07"} & set(result.stdout)
    assert r'Text, under "\x1b[2J"' in result.stdout and r"+ Python \x9b1mtext" in result.stdout


async def test_emoji_in_a_pipe_with_an_old_windows_encoding(site, diff_command):
    await crawl(site, FIRST, page("Python \N{ROCKET}"))
    runner = typer.testing.CliRunner(charset="cp1252")
    result = await asyncio.to_thread(runner.invoke, monitor.app, ["diff", site.url])
    assert result.exit_code == 0 and "+ Python \N{ROCKET}".encode() in result.stdout_bytes


class Terminal(io.TextIOWrapper):
    def isatty(self):
        return True


@pytest.mark.parametrize("encoding, rocket", [("utf-8", "\N{ROCKET}"), ("cp1252", r"\U0001f680")])
@pytest.mark.parametrize("no_color", [False, True])
async def test_view_in_a_terminal(site, raw_command, monkeypatch, encoding, rocket, no_color):
    await crawl(site, FIRST, page("Python text number \N{ROCKET}."))
    monkeypatch.setattr("rich.console.detect_legacy_windows", lambda: False)
    for name in ("FORCE_COLOR", "NO_COLOR", "TTY_COMPATIBLE"): monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("COLUMNS", "80")
    if no_color: monkeypatch.setenv("NO_COLOR", "1")
    screen = Terminal(io.BytesIO(), encoding=encoding)
    monkeypatch.setattr(sys, "stdout", screen)
    await asyncio.to_thread(monitor.app, ["diff", site.url], standalone_mode=False)
    screen.flush()
    output = screen.buffer.getvalue().decode(encoding)
    assert ("\x1b[31m" in output) is not no_color
    rows = re.sub(r"\x1b\[[\d;]*m", "", output).splitlines()
    assert rows[1] == site.url and rows[4].startswith("1 change  +1 -1 lines")
    assert rows[-3:] == ["Text", "  - Python text number 1.", f"  + Python text number {rocket}."]


async def test_version_without_headings_code_and_body(site, diff_command):
    await crawl(site, FIRST, SECOND)
    await set_versions(site, 2, metadata_={}, body=None)
    assert await shown(diff_command) == ([1, 2], "Text\n- Python text number 1.")


@pytest.mark.parametrize("count, options, message", [
    (1, (), "This page has only one saved version, so there is nothing to compare yet"),
    (1, ("--from", "2"), "Version 2 does not exist. This page has only version 1"),
    (3, ("--to", "9"), "Version 9 does not exist. This page has versions 1 to 3"),
    (3, ("--from", "0"), "Version 0 does not exist. This page has versions 1 to 3"),
    (3, ("--from", "2", "--to", "2"), "Both sides are version 2. Choose two different ones. This page has versions 1 to 3"),
    (3, ("--from", "3"), "Both sides are version 3. Choose two different ones. This page has versions 1 to 3"),
    (3, ("--to", "1"), "No version comes before version 1. This page has versions 1 to 3"),
])
async def test_numbers_that_cannot_be_compared(site, diff_command, count, options, message):
    await crawl(site, *[FIRST, SECOND, THIRD][:count])
    result = await diff_command(*options)
    assert (result.exit_code, result.stdout, result.stderr) == (1, "", f"Error: {message}\n")


async def test_page_without_a_saved_version(site, diff_command):
    await crawl(site, FIRST)
    async with site.factory() as session, session.begin():
        [document] = await session.scalars(select(Document).where(Document.canonical_url == site.url))
        await session.delete(await session.scalar(select(DocumentVersion).where(DocumentVersion.document_id == document.id)))
    result = await diff_command()
    assert result.exit_code == 1 and "This page has no saved version yet" in result.stderr


@pytest.mark.parametrize("url, code, message", [
    ("https://unknown.example/page", 1, "Drishti does not know this URL"),
    ("not a url", 2, "URL"),
])
async def test_unknown_or_malformed_url(diff_command, url, code, message):
    result = await diff_command(url=url)
    assert result.exit_code == code and result.stdout == "" and message in result.stderr


async def test_page_is_found_by_the_url_that_was_visited(site, diff_command):
    canonical = f"{site.url}-canonical"
    await crawl(site, *(html.replace(b"</title>", f'</title><link rel="canonical" href="{canonical}">'.encode())
                        for html in (FIRST, SECOND)))
    result = await diff_command()
    assert result.exit_code == 0 and result.stdout.startswith(f"URL:  {canonical}\n")


async def test_database_error(diff_command, monkeypatch):
    def refuse():
        raise ConnectionRefusedError

    monkeypatch.setattr(monitor, "SessionFactory", refuse)
    result = await diff_command()
    assert result.exit_code == 1 and "Database read failed" in result.stderr


async def test_command_writes_nothing(site, diff_command):
    await crawl(site, FIRST, SECOND)
    count = select(func.count(DocumentVersion.id)).join(Document, Document.id == DocumentVersion.document_id).where(
        Document.source_id == site.source_id)
    await shown(diff_command)
    async with site.factory() as session:
        assert await session.scalar(count) == 2
