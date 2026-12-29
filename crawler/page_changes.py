"""Find the pages that changed recently, for `drishti changes`."""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import datetime
from itertools import batched

from rich.console import Console, ConsoleOptions, RenderResult
from rich.text import Text
from sqlalchemy import Row, and_, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from crawler.page_diff import compare_versions
from crawler.page_diff_view import date_text, safe_text, summary_text
from crawler.page_noise import NOISE_RULES_VERSION
from db.models.document_version import DocumentVersion
from db.models.documents import Document
from db.models.version_change import VersionChange

OpenSession = Callable[[], AbstractAsyncContextManager[AsyncSession]]

# How far the search goes if it does not find enough changes. A higher limit looks further.
_MIN_COMPARISONS = 1_000
_COMPARISONS_PER_CHANGE = 50
# Most versions can be the first of their page. Reading over them is cheap, but not free.
_VERSIONS_PER_COMPARISON = 100

# Versions in one read without their texts, and pairs in one read with their texts
_ROWS = 1_000
_PAIRS = 10

_MAX_TITLE = 100
_MAX_HEADING = 60
_MAX_HEADINGS = 3

# The Windows Command Prompt replaces %CD% or %DATE:~0,4% also inside quotes. Encoded
# text such as %D9%85 does not match. %C3%A9cole%20 does, because A9cole can be a name.
_WINDOWS_VARIABLE = re.compile(r"%(?:CD|[A-Z][^%]{2,})%", re.IGNORECASE)

_older = aliased(DocumentVersion)
_IS_PAIR = and_(_older.document_id == DocumentVersion.document_id, _older.version_no == DocumentVersion.version_no - 1)


@dataclass(slots=True)
class PageChanges:
    """The changes that were found, and what else the search met. Draws itself with Rich."""

    show_all: bool
    # The finished lines of each change. Keeping texts of pages could need a lot of memory.
    entries: list[list[Text]] = field(default_factory=list)
    compared: int = 0
    # Pairs without a real change, and how many of them each noise rule explains
    small: int = 0
    noise: Counter[str] = field(default_factory=Counter)
    # Pairs whose texts have no changed line at all
    equal: int = 0
    skipped: int = 0
    # Pairs whose newer text a replay made. The page itself did not change.
    replayed: int = 0
    # Why the search ended before the oldest version. None if it did not.
    stopped: str | None = None

    def lines(self) -> Iterator[Text]:
        """Write everything. Text from pages is cut and safe to print."""
        for entry in self.entries:
            yield from entry
            yield Text()
        if not self.entries:
            yield Text("No changes found.", style="bold cyan")
            yield Text()
        yield Text(f"Compared {_count(self.compared, 'pair')} of neighbouring versions.")
        if self.small:
            names = ", ".join(f"{name} ({count:,})" for name, count in self.noise.most_common())
            yield Text(f"{_count(self.small, 'pair')} had only small changes: {names}. {self._hint()}")
        if self.equal:
            yield Text(f"{_count(self.equal, 'pair')} had no changed line. {self._hint()}")
        if self.replayed:
            yield Text(f"{_count(self.replayed, 'pair')} came from a replay: "
                       f"only Drishti's parser changed, not the page. {self._hint()}")
        if self.skipped:
            yield Text(f"Skipped {_count(self.skipped, 'pair')} with a text from before Drishti kept versions.")
        yield (Text("All saved versions were checked.") if self.stopped is None
               else Text(self.stopped, style="bold yellow"))

    def _hint(self) -> str:
        return "Shown because of --all." if self.show_all else "Not listed. Add --all to see them."

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        for line in self.lines():
            if line.no_wrap:
                # Without line breaks of our own, a long command can still be copied.
                yield line
                continue
            indent = " " * (len(line.plain) - len(line.plain.lstrip(" ")))
            text = line[len(indent):]
            for row in text.wrap(console, max(options.max_width - len(indent), 1), overflow="fold"):
                yield Text(indent, no_wrap=True, overflow="ignore").append_text(row)


async def find_changes(open_session: OpenSession, *, limit: int, show_all: bool) -> PageChanges:
    """Go through neighbouring versions, newest first, until enough changes are found.

    The `change` table says which pairs have only small changes. A pair that is listed, or
    that the indexer has not recorded yet, is compared here.
    Pairs without a real change count only with show_all. No session is open during a comparison.
    """
    found = PageChanges(show_all)
    most = max(_MIN_COMPARISONS, limit * _COMPARISONS_PER_CHANGE)
    looked, last = 0, None
    while rows := await _read_rows(open_session, last):
        if last is not None and looked >= most * _VERSIONS_PER_COMPARISON:
            found.stopped = _stopped(f"{looked:,} saved versions", last.fetched_at)
            return found
        # A first version has no older one and is not a change.
        for part in batched((row for row in rows if row.older_id is not None), _PAIRS):
            texts = await _read_texts(open_session, [
                row.id for row in part
                if (show_all if row.replayed else _is_known(row) and (show_all or row.kind != "small"))])
            for row in part:
                if len(found.entries) == limit:
                    found.stopped = _stopped(_count(limit, "change"), row.fetched_at)
                    return found
                if found.compared == most:
                    found.stopped = _stopped(_count(most, "comparison"), row.fetched_at)
                    return found
                if row.replayed and not show_all:
                    found.replayed += 1
                elif not row.replayed and not _is_known(row):
                    found.skipped += 1
                elif row.kind == "small" and not show_all:
                    found.compared += 1
                    _count_small(found, row.noise)
                # A page can be deleted between the two reads.
                elif row.id in texts:
                    _compare(found, *texts[row.id])
        looked += len(rows)
        last = rows[-1]
    return found


def _is_known(row: Row) -> bool:
    return None not in (row.extractor_version, row.older_extractor_version)


async def _read_rows(open_session: OpenSession, last: Row | None) -> Sequence[Row]:
    """Read the next versions after the last one, newest first, each with the one before it."""
    query = (
        select(DocumentVersion.id, DocumentVersion.fetched_at, DocumentVersion.extractor_version, DocumentVersion.replayed,
               _older.id.label("older_id"),
               func.coalesce(_older.extractor_version, _older.confirmed_extractor_version).label("older_extractor_version"),
               VersionChange.kind, VersionChange.noise)
        .outerjoin(_older, _IS_PAIR)
        .outerjoin(VersionChange, and_(VersionChange.document_id == DocumentVersion.document_id,
                                       VersionChange.to_version == DocumentVersion.version_no,
                                       VersionChange.rules_version == NOISE_RULES_VERSION))
        .order_by(DocumentVersion.fetched_at.desc(), DocumentVersion.id.desc()).limit(_ROWS))
    if last is not None:
        # The first condition alone can use the index. The second one also separates equal times.
        query = query.where(DocumentVersion.fetched_at <= last.fetched_at,
                            tuple_(DocumentVersion.fetched_at, DocumentVersion.id) < (last.fetched_at, last.id))
    async with open_session() as session:
        return (await session.execute(query)).all()


async def _read_texts(
    open_session: OpenSession, ids: list[int],
) -> dict[int, tuple[str, DocumentVersion, DocumentVersion]]:
    if not ids:
        return {}
    async with open_session() as session:
        rows = await session.execute(
            select(Document.canonical_url, _older, DocumentVersion)
            .join(DocumentVersion, DocumentVersion.document_id == Document.id).join(_older, _IS_PAIR)
            .where(DocumentVersion.id.in_(ids)))
        return {new.id: (url, old, new) for url, old, new in rows}


def _count_small(found: PageChanges, names: Sequence[str]) -> None:
    if names:
        found.small += 1
        found.noise.update(names)
    else:
        found.equal += 1


def _compare(found: PageChanges, url: str, old: DocumentVersion, new: DocumentVersion) -> None:
    comparison = compare_versions(old, new, show_all=found.show_all)
    real = [change for change in comparison.changes if not change.noise]
    found.compared += 1
    names = list(dict.fromkeys(name for change in comparison.changes for name in change.noise))
    if new.replayed:
        found.replayed += 1
    elif not real:
        _count_small(found, names)
    if not real and not found.show_all:
        return

    dim = "" if real and not new.replayed else "dim"
    title = Text(f"{date_text(new.fetched_at)}  ", style=dim).append(_cut(new.title, _MAX_TITLE), style="bold")
    summary = Text("  ", style=dim).append_text(summary_text(comparison.changes, show_all=found.show_all))
    if found.show_all and names:
        summary.append(f": {', '.join(names)}")
    lines = [title, _command(url, old.version_no, new.version_no), summary]
    shown = comparison.changes if found.show_all else real
    if headings := list(dict.fromkeys(change.heading for change in shown if change.heading is not None)):
        rest = len(headings) - _MAX_HEADINGS
        lines.append(Text("  Under: ", style=dim).append(
            " · ".join(_cut(heading, _MAX_HEADING) for heading in headings[:_MAX_HEADINGS])
            + (f" and {rest} more" if rest > 0 else "")))
    if new.replayed:
        lines.append(Text("  Only Drishti's parser changed here. The page is the same.", style=dim))
    elif comparison.note:
        lines.append(Text("  Drishti's parser changed between these versions. This may not be a change of the page.",
                          style="yellow"))
    found.entries.append(lines)


def _command(url: str, old: int, new: int) -> Text:
    """Write the command that shows a change, if every shell reads the URL as plain text.

    A page chooses its own canonical URL. One with $(...) in it could run a program.
    """
    text = f"  {safe_text(url)} from version {old} to {new} (this URL has characters that a shell may run)"
    if not _WINDOWS_VARIABLE.search(url):
        if re.fullmatch(r"[\w:/.~%=+@-]+", url):
            text = f"  poetry run drishti diff {url} --from {old} --to {new}"
        elif re.fullmatch(r"[\w:/.~%=+@&?#;,()*'\[\]|<>{}^-]+", url):
            text = f'  poetry run drishti diff "{url}" --from {old} --to {new}'
    return Text(text, style="cyan", no_wrap=True, overflow="ignore")


def _cut(text: str, size: int) -> str:
    line = " ".join(text.split())
    return safe_text(line if len(line) <= size else line[:size] + "...")


def _count(number: int, name: str) -> str:
    return f"{number:,} {name}{'' if number == 1 else 's'}"


def _stopped(reason: str, moment: datetime) -> str:
    return (f"Stopped after {reason}. Versions from {date_text(moment)} and older were not all checked. "
            "Use a higher --limit to look further.")
