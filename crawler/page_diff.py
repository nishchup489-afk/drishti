"""Compare two texts of one page line by line, for `drishti diff`."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import timedelta
from difflib import SequenceMatcher

from crawler.page_noise import cut_noise, noise_names
from crawler.raw_show import utc_text
from db.models.document_version import DocumentVersion

# How many pairs of equal lines difflib may look at in one pass. See too_frequent.
_MAX_PAIRS = 100_000


@dataclass(frozen=True, slots=True)
class PageText:
    """The parts of a page's text that a version keeps."""

    title: str
    description: str | None
    body: str | None
    headings: tuple[str, ...] = ()
    code_blocks: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Change:
    """Lines that were removed and added at one place."""

    # "Title", "Description", "Heading", "Code", "Table" or "Text"
    kind: str
    # The nearest heading above the lines
    heading: str | None
    removed: tuple[str, ...]
    added: tuple[str, ...]
    # Names of the noise rules that explain the whole change. Empty for a real change.
    noise: tuple[str, ...] = ()


@dataclass(slots=True)
class _Line:
    text: str
    kind: str = "Text"
    # Whether this is, or may be, a line of code. Every character of it counts.
    code: bool = False
    # False if the line may also be a heading or code
    sure: bool = True
    heading: str | None = None
    # What is compared: the text without its noise
    key: str = ""
    noise: tuple[tuple[str, str], ...] = ()


def compare_texts(old: PageText, new: PageText, elapsed: timedelta) -> list[Change]:
    """Return every difference in page order. Changes that are only noise have noise set.

    The time between the two visits is elapsed.
    """
    changes = []
    for kind, before, after in (("Title", old.title, new.title),
                                ("Description", old.description, new.description)):
        changes += _compare(_short_text(before, kind), _short_text(after, kind), elapsed)
    return changes + _compare(_body_lines(old), _body_lines(new), elapsed)


def _short_text(text: str | None, kind: str) -> list[_Line]:
    if not text:
        return []
    # Without a title, a page gets its first heading as one, so a title counts as a heading.
    key, noise = (" ".join(text.split()), ()) if kind == "Title" else cut_noise(text)
    return [_Line(text, kind, key=key, noise=noise)]


def _body_lines(page: PageText) -> list[_Line]:
    """Split the body into lines and find out what each one is."""
    # Only "\n" ends a line. splitlines() would also split at characters inside code.
    lines = [_Line(text) for text in page.body.split("\n")] if page.body else []
    blocks = [tuple(block.split("\n")) for block in page.code_blocks]
    in_code = {text for block in blocks for text in block}
    for start, sure, size in _positions([line.text for line in lines], blocks):
        if sure:
            for line in lines[start:start + size]: line.kind = "Code"
    for line in lines:
        line.code = line.text in in_code
        line.sure = line.kind == "Code" or not line.code

    # The parser puts spaces around inline tags in a heading but not in the body.
    squeezed = ["" if line.kind == "Code" else "".join(line.text.split()) for line in lines]
    headings = ["".join(heading.split()) for heading in page.headings]
    names = set(headings)
    for line, text in zip(lines, squeezed):
        if text in names: line.sure = False
    starts = {}
    for start, sure, _ in _positions(squeezed, [(heading,) for heading in headings]):
        starts[start] = lines[start].text
        if sure and not lines[start].code:
            lines[start].kind, lines[start].sure = "Heading", True

    heading = None
    for index, line in enumerate(lines):
        line.heading = heading
        heading = starts.get(index, heading)
        before = lines[index - 1].text if index else ""
        after = lines[index + 1].text if index + 1 < len(lines) else ""
        if line.code:
            line.key = line.text
            continue
        in_table = _in_table(before, line.text, after)
        if in_table and line.kind == "Text" and line.sure:
            line.kind = "Table"
        # Here a date or a number may be the content itself, so no noise rule applies.
        if line.kind == "Heading" or not line.sure:
            line.key = " ".join(line.text.split())
        else:
            line.key, line.noise = cut_noise(line.text, in_table=in_table)
    return lines


def _positions(lines: list[str], runs: list[tuple[str, ...]]) -> list[tuple[int, bool, int]]:
    """Find runs of lines that occur in this order: start, whether it is certain, and size.

    A run can also occur as ordinary text. Its place is certain if the first possible
    place is also the last one. If not, the last one is returned, because a list of
    contents comes before the headings it repeats.
    """
    places = defaultdict(list)
    for index, line in enumerate(lines):
        places[line].append(index)

    def matches(start: int, run: tuple[str, ...]) -> bool:
        return all(start + offset < len(lines) and lines[start + offset] == text for offset, text in enumerate(run))

    first: list[int | None] = []
    cursor = 0
    for run in runs:
        possible = places[run[0]]
        start = next((possible[i] for i in range(bisect_left(possible, cursor), len(possible))
                      if matches(possible[i], run)), None)
        first.append(start)
        cursor = cursor if start is None else start + len(run)
    found = []
    cursor = len(lines)
    for run, early in zip(reversed(runs), reversed(first)):
        possible = places[run[0]]
        start = next((possible[i] for i in range(bisect_right(possible, cursor - len(run)) - 1, -1, -1)
                      if matches(possible[i], run)), None)
        if start is not None:
            found.append((start, start == early, len(run)))
            cursor = start
    return found


def _has_cells(line: str) -> bool:
    return " | " in line or line.startswith("|") or line.endswith(" |")


def _in_table(before: str, line: str, after: str) -> bool:
    """The parser joins the cells of a row with " | ", but a sentence can contain that too.

    It is a table if a neighbor has cells as well, or if a cell begins or ends at a line
    break, which happens with cells that hold paragraphs, and with header cells in texts
    from before extractor version 2.
    """
    return (line.startswith("|") or line.endswith(" |") or after.startswith("|") or before.endswith(" |")
            or _has_cells(line) and (_has_cells(before) or _has_cells(after)))


def _compare(old: list[_Line], new: list[_Line], elapsed: timedelta) -> list[Change]:
    changes = []
    old_keys, new_keys = [line.key for line in old], [line.key for line in new]
    matcher = SequenceMatcher(too_frequent(old_keys, new_keys, _MAX_PAIRS).__contains__, old_keys, new_keys, autojunk=False)
    in_old, in_new = Counter(old_keys), Counter(new_keys)
    # Whether the two lines above are certainly the same line of the page. The top is.
    same = True
    for tag, old_start, old_end, new_start, new_end in matcher.get_opcodes():
        before, after = old[old_start:old_end], new[new_start:new_end]
        if tag == "equal":
            for one, other in zip(before, after):
                # A list of articles has many lines such as "8 comments". Two of them belong to
                # the same article only if every line above, up to one that occurs once, is the same.
                same = in_old[one.key] == in_new[other.key] == 1 or same
                changes += _compare_same_key(one, other, elapsed, same_place=same)
            continue
        if _only_spacing(before, after):
            changes.append(_noise(before, after, ("spacing",)))
        else:
            changes += _changes(before, after)
        same = False
    return changes


def too_frequent(old: list[str], new: list[str], max_pairs: int) -> set[str]:
    """Return the lines or words that difflib must not start a match with, so that it stays fast.

    difflib tries every pair of equal lines again after each match, which takes minutes if
    one line occurs thousands of times. These lines still match next to another match.
    Otherwise they are shown as removed and added, which hides nothing.
    """
    in_old, in_new = Counter(old), Counter(new)
    pairs = {line: count * in_new[line] for line, count in in_old.items()}
    total = sum(pairs.values())
    frequent = set()
    for line in sorted(pairs, key=pairs.__getitem__, reverse=True):
        if total <= max_pairs:
            break
        frequent.add(line)
        total -= pairs[line]
    return frequent


def _compare_same_key(old: _Line, new: _Line, elapsed: timedelta, *, same_place: bool) -> list[Change]:
    # A line that became a heading or code, or no longer is one
    if old.kind != new.kind and old.sure and new.sure and {old.kind, new.kind} & {"Heading", "Code"}:
        return _changes([old], [new])
    if old.text == new.text:
        return []
    if old.code or new.code:
        return _changes([old], [new])
    names = noise_names(old.noise, new.noise, elapsed)
    if names is None or names and not same_place:
        return _changes([old], [new])
    return [_noise([old], [new], names or ("spacing",))]


def _only_spacing(old: list[_Line], new: list[_Line]) -> bool:
    """Whether the same words are only divided into other lines."""
    return (all(line.sure and line.kind in {"Text", "Table"} for line in old + new)
            and " ".join(line.text for line in old).split() == " ".join(line.text for line in new).split())


def _noise(old: Sequence[_Line], new: Sequence[_Line], names: tuple[str, ...]) -> Change:
    place = (*new, *old)[0]
    return Change(place.kind, place.heading, tuple(line.text for line in old), tuple(line.text for line in new), names)


def _changes(old: Sequence[_Line], new: Sequence[_Line]) -> list[Change]:
    """One change for each kind of line under each heading."""
    places: dict[tuple[str, str | None], tuple[list[str], list[str]]] = defaultdict(lambda: ([], []))
    for side, lines in enumerate((old, new)):
        for line in lines:
            places[line.kind, line.heading][side].append(line.text)
    return [Change(kind, heading, tuple(removed), tuple(added))
            for (kind, heading), (removed, added) in places.items()]


def _text_of(version: DocumentVersion) -> PageText:
    metadata = version.metadata_
    return PageText(version.title, version.description, version.body,
                    tuple(metadata.get("headings", ())), tuple(metadata.get("code_blocks", ())))


def version_name(version: DocumentVersion) -> str:
    """Name one side of a comparison, in front of its date."""
    if version.version_no is None:
        return "today's parser, original of"
    return f"version {version.version_no},"


def _change_lines(change: Change) -> list[str]:
    place = change.kind if change.heading is None else f'{change.kind}, under "{change.heading}"'
    if change.noise:
        place += f" (small change: {', '.join(change.noise)})"
    return ["", place, *(f"- {line}" for line in change.removed), *(f"+ {line}" for line in change.added)]


@dataclass(frozen=True, slots=True)
class Comparison:
    """What two versions of a page differ in, and the sentences that explain it."""

    changes: list[Change]
    # Says that Drishti may have changed instead of the page. Empty if it did not.
    note: tuple[str, ...]
    # Says what else to know about the result, below the changes
    closing: tuple[str, ...]


def compare_versions(
    old: DocumentVersion, new: DocumentVersion, *, show_all: bool, same_original: bool = True,
) -> Comparison:
    """Compare two versions. Without show_all, the closing says that noise is hidden.

    A new version without a number is what today's parser makes of an original. The old
    text came from the same original, unless same_original is false. A version that a
    replay saved always has the same original as the version before it.
    """
    note = ()
    doubt = "A difference may come from Drishti and not from the page."
    preview = new.version_no is None
    replayed = new.replayed and new.version_no == old.version_no + 1
    if preview and not same_original:
        note = ("Note: the saved text is from an earlier original. A difference may come from the page "
                "or from how Drishti reads it.",)
    elif preview or replayed:
        note = ("Note: the original is the same. Every difference comes from how Drishti reads it.",)
        if preview and new.extractor_version in _parsers(old):
            note += (f"The parser version is still {new.extractor_version}, so no difference was expected.",)
    elif new.extractor_version is None or not _parsers(old):
        note = ("Note: Drishti does not know if it read both versions in the same way.", doubt)
    elif new.extractor_version not in _parsers(old):
        note = ("Note: the way Drishti reads pages changed between these two versions.", doubt)

    before, after = _text_of(old), _text_of(new)
    changes = compare_texts(before, after, new.fetched_at - old.fetched_at)
    if preview or replayed:
        # The noise rules are about pages that change. Here it is the parser.
        changes = [replace(change, noise=()) for change in changes]
    noise = [change for change in changes if change.noise]
    closing = []
    if noise:
        names = ", ".join(dict.fromkeys(name for change in noise for name in change.noise))
        count = f"{len(noise)} small change{'s' if len(noise) > 1 else ''}"
        closing.append(f"{count} shown because of --all: {names}." if show_all
                       else f"{count} hidden: {names}. Add --all to see {'them' if len(noise) > 1 else 'it'}.")
    if ((before.headings, before.code_blocks) != (after.headings, after.code_blocks)
            and not any(change.kind in {"Heading", "Code"} for change in changes)):
        closing.append("Drishti also saved another list of headings or code blocks, but found no changed line for it.")
    return Comparison(changes, note, tuple(closing))


def _parsers(version: DocumentVersion) -> set[int]:
    """The parser versions that are known to give this text."""
    return {number for number in (version.extractor_version, version.confirmed_extractor_version) if number is not None}


def diff_text(
    canonical_url: str, old: DocumentVersion, new: DocumentVersion, *, show_all: bool, same_original: bool = True,
) -> str:
    """Write what changed between two versions as plain text. Noise is shown only with show_all."""
    comparison = compare_versions(old, new, show_all=show_all, same_original=same_original)
    lines = [f"URL:  {canonical_url}", *(f"{name} {version_name(version)} {utc_text(version.fetched_at)}"
                                         for name, version in (("From:", old), ("To:  ", new)))]
    if comparison.note:
        lines += ["", *comparison.note]
    for change in comparison.changes:
        if show_all or not change.noise:
            lines += _change_lines(change)
    lines.append("")
    if all(change.noise for change in comparison.changes):
        lines.append("No changed lines." if new.version_no is None else "No real changes.")
    return "\n".join([*lines, *comparison.closing]).rstrip("\n")
