"""Draw the changes between two versions of a page in a terminal, for `drishti diff`."""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from difflib import SequenceMatcher

from rich.console import Console, ConsoleOptions, RenderResult
from rich.text import Text

from crawler.page_diff import Change, compare_versions, too_frequent, version_name
from crawler.raw_show import terminal_text
from db.models.document_version import DocumentVersion

_REMOVED, _ADDED = "red", "green"
_REMOVED_WORD, _ADDED_WORD = "bold #ffffff on #9b1c1c", "bold #ffffff on #176b2c"
# A price or a number with separators is one word, and so is every other sign.
_WORD = re.compile(r"[$€£¥]?\w+(?:[.,]\d+)*|[^\w\s]")

# Longer lines and larger blocks are not searched for words that differ, to stay fast.
_MAX_LINE = 2_000
_MAX_BLOCK = 20
_MAX_WORD_PAIRS = 1_000


@dataclass(frozen=True, slots=True)
class DiffView:
    """What changed between two versions. Page text is never read as Rich markup."""

    canonical_url: str
    old: DocumentVersion
    new: DocumentVersion
    show_all: bool
    same_original: bool = True

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        comparison = compare_versions(self.old, self.new, show_all=self.show_all, same_original=self.same_original)
        real = [change for change in comparison.changes if not change.noise]

        yield Text(safe_text(" ".join(self.new.title.split())), style="bold")
        yield Text(safe_text(self.canonical_url), style="cyan")
        for name, version in (("From", self.old), ("To  ", self.new)):
            yield Text(f"{name} {version_name(version)} {date_text(version.fetched_at)}")
        yield summary_text(comparison.changes, show_all=self.show_all,
                           nothing="No changed lines" if self.new.version_no is None else "No real changes")
        if comparison.note:
            yield Text("\n" + "\n".join(comparison.note), style="bold yellow")

        for change in comparison.changes if self.show_all else real:
            yield Text()
            yield from _block(change, console, options.max_width)
        if comparison.closing:
            yield Text("\n" + "\n".join(comparison.closing))


def date_text(moment: datetime) -> str:
    """Write a time for reading, in UTC."""
    moment = moment.astimezone(timezone.utc)
    return f"{moment.day} {moment:%b %Y, %H:%M} UTC"


def summary_text(changes: Sequence[Change], *, show_all: bool, nothing: str = "No real changes") -> Text:
    """Count the changes and their lines, and the small changes apart from them."""
    real = [change for change in changes if not change.noise]
    summary = Text()
    if real:
        summary.append(f"{len(real)} change{'s' if len(real) > 1 else ''}", style="bold")
        summary.append(f"  +{sum(len(change.added) for change in real)}", style=_ADDED)
        summary.append(f" -{sum(len(change.removed) for change in real)}", style=_REMOVED)
        summary.append(" lines")
    else:
        summary.append(nothing, style="bold cyan")
    if small := len(changes) - len(real):
        summary.append(f"  {small} small change{'s' if small > 1 else ''} {'shown' if show_all else 'hidden'}")
    return summary


def safe_text(text: str) -> str:
    """Make control and invisible characters of a page visible as codes."""
    return terminal_text(text.encode())


def _block(change: Change, console: Console, width: int) -> Iterator[Text]:
    dim = "dim " if change.noise else ""
    label = Text(change.kind, style=f"{dim}bold")
    if change.heading is not None:
        label.append(f" · {safe_text(change.heading)}")
    if change.noise:
        label.append(f"  (small change: {', '.join(change.noise)})")
    yield label

    removed = [Text(safe_text(line), style=dim + _REMOVED) for line in change.removed]
    added = [Text(safe_text(line), style=dim + _ADDED) for line in change.added]
    if not change.noise and _are_pairs([line.plain for line in removed], [line.plain for line in added]):
        for old, new in zip(removed, added): _highlight(old, new)
    for sign, lines in (("-", removed), ("+", added)):
        for line in lines:
            start = f"  {sign} "
            # The sign stands alone at the left, also if the line needs several rows.
            for row in line.wrap(console, max(width - len(start), 1), overflow="fold"):
                yield Text(start, style=line.style, no_wrap=True, overflow="ignore").append_text(row)
                start = " " * len(start)


def _are_pairs(old: list[str], new: list[str]) -> bool:
    """Whether each removed line certainly belongs to the added line at the same place.

    At least half of their words are the same, and no other line fits as well.
    """
    if len(old) != len(new) or len(old) > _MAX_BLOCK or max(map(len, old + new)) > _MAX_LINE:
        return False
    before, after = ([Counter(word for word in _WORD.findall(line) if word[-1].isalnum()) for line in lines]
                     for lines in (old, new))

    def likeness(one: Counter[str], other: Counter[str]) -> float:
        return 2 * (one & other).total() / max(one.total() + other.total(), 1)

    for index, (one, other) in enumerate(zip(before, after)):
        own = likeness(one, other)
        rivals = [likeness(one, line) for line in after[:index] + after[index + 1:]]
        rivals += [likeness(line, other) for line in before[:index] + before[index + 1:]]
        if own < 0.5 or own <= max(rivals, default=0):
            return False
    return True


def _highlight(old: Text, new: Text) -> None:
    """Mark the words that differ between two lines."""
    before, after = list(_WORD.finditer(old.plain)), list(_WORD.finditer(new.plain))
    old_words, new_words = [word[0] for word in before], [word[0] for word in after]
    frequent = too_frequent(old_words, new_words, _MAX_WORD_PAIRS)
    for tag, old_start, old_end, new_start, new_end in SequenceMatcher(
            frequent.__contains__, old_words, new_words, autojunk=False).get_opcodes():
        if tag != "equal":
            for line, words, style in ((old, before[old_start:old_end], _REMOVED_WORD),
                                       (new, after[new_start:new_end], _ADDED_WORD)):
                if words: line.stylize(style, words[0].start(), words[-1].end())
