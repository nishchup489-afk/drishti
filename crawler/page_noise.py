"""The rules that say which small changes of a line are noise, for `drishti diff`.

A rule cuts the part that may change without meaning out of a line. A changed line is
noise only if nothing else differs. A rule must not match when it is not sure, because
hiding a real change is worse than showing noise. ADR-0062 has the reasons.
"""
from __future__ import annotations

import re

_YEAR = r"(?:19|20)\d\d"
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
          r"sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?")
_DAY = r"(?:0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?"
_MONTH_NUMBER = r"(?:0?[1-9]|1[0-2])"
# A year first and then dots, as in 2026.05.03, may be a version number, so it is no date.
_DATE_WITH_MONTH = (r"(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?\.?,? )?"
         rf"(?:{_YEAR}-{_MONTH_NUMBER}-{_DAY}|{_YEAR}/{_MONTH_NUMBER}/{_DAY}|"
         rf"{_DAY}\.{_MONTH_NUMBER}\.{_YEAR}|\d\d?[/-]\d\d?[/-](?:{_YEAR}|\d\d)|"
         rf"{_DAY}\.? {_MONTH},?(?: {_YEAR})?|{_MONTH} {_DAY},? {_YEAR}|{_MONTH} {_DAY}|{_MONTH},? {_YEAR})")
_TIME = (r"\d\d?:\d\d(?::\d\d(?:\.\d+)?)?(?: ?[ap]\.?m\.?)?"
         r"(?: ?\(?(?:z|utc|gmt|[ecmp][sd]?t|b?st|cest|ist|jst)\)?)?(?: ?[+-]\d\d:?\d\d)?")
_AGO = (r"(?:(?:about |almost |over )?(?:\d+|an?|(?:a )?few) ?"
        r"(?:seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h|days?|d|weeks?|w|months?|mo|years?|y) ago|just now)")


def _when(date: str) -> str:
    return rf"(?:{_AGO}|(?:{date}|today|yesterday)(?:(?:t|,? at |,? ){_TIME})?|{_TIME}(?:,? (?:on )?{date})?)"


# A count has thousands separators, or one or two decimals before k or m.
_COUNT = r"(?:\d{1,3}(?:[.,]\d{3})+|\d+(?:[.,]\d\d?)? ?[km]|\d+)"

# A rule looks at a whole line or at a part of it between dots, such as
# "By Ana · Updated 3 May 2026 · 120 views". A date inside a sentence does not match.
_START = r"((?:^|[·•] ?)"
_END = r"(?= ?(?:$|[·•])|\.(?: |$))"
_PAGE = r"(?:(?:this )?(?:page|article|post|document|guide)(?: was)? )?"
_YEARS = rf"{_YEAR}(?: ?[-–] ?(?:{_YEAR}|present))?"

_COUNT_NAME = "view or comment count"
# Name in the output, pattern. The first group stays in the line and the rest is cut out,
# apart from the unit of a counter.
_RULES = tuple((name, re.compile(pattern, re.IGNORECASE)) for name, pattern in (
    ("last updated date",
     rf"{_START}{_PAGE}(?:last |date )?(?:updated?|modified|edited)(?: ?: ?| on | at | ))"
     rf"{_when(f'(?:{_DATE_WITH_MONTH}|{_YEAR})')}(?:{_END}|(?= by ))"),
    # Only a year, as in "Published 2019", may describe a book, so it does not match.
    ("publication date",
     rf"{_START}{_PAGE}(?:first |date )?(?:published|posted)(?: ?: ?| on | at | )){_when(_DATE_WITH_MONTH)}(?:{_END}|(?= by ))"),
    ("copyright year",
     rf"{_START}(?:copyright ?(?:©|\(c\))?|©) ?){_YEARS}(?![\w.,-]*\d)"),
    ("copyright year",
     rf"{_START}(?:copyright ?)?© ?[^\d·•\0]{{1,60}}? ){_YEARS}{_END}"),
    (_COUNT_NAME,
     rf"{_START}){_COUNT} (view|visit|like|comment|repl|reaction|clap)(?:s|y|ies)?{_END}"),
    (_COUNT_NAME,
     rf"{_START}(?:views|visits|likes|comments|replies|reactions|claps) ?[:(] ?){_COUNT}\)?{_END}"),
))


def cut_noise(line: str) -> tuple[str, tuple[tuple[str, str], ...]]:
    """Return a line without its noise, and each cut part with the name of its rule.

    If the first values of two lines are equal, noise_names says whether they differ only
    in noise. Do not call this for code, a heading, a title or a line of a table, where a
    number or a date may be the content itself.
    """
    line = " ".join(line.split())
    parts = []
    for name, pattern in _RULES:
        def cut(match: re.Match[str]) -> str:
            kept = "".join(group for group in match.groups() if group)
            parts.append((name, match[0]))
            # PostgreSQL cannot store this character, so no page can contain the mark.
            return f"{kept}\0{name}\0"
        line = pattern.sub(cut, line)
    return line, tuple(parts)


def noise_names(old: tuple[tuple[str, str], ...], new: tuple[tuple[str, str], ...]) -> tuple[str, ...] | None:
    """Name the rules whose parts differ between two lines that are equal without them.

    Returns None if a part may be a real change.
    """
    changed = [(name, was, now) for (name, was), (_, now) in zip(old, new) if was != now]
    if any(name == _COUNT_NAME and _may_be_limit(was, now) for name, was, now in changed):
        return None
    return tuple(dict.fromkeys(name for name, _, _ in changed))


def _may_be_limit(old: str, new: str) -> bool:
    """Whether a changed count may be the limit of a plan, such as "10,000 views".

    A counter of a page mostly grows, and it is hardly ever round twice. It can go down,
    because comments and likes can be deleted, but a limit that went down looks the same.
    """
    (was, was_round), (now, now_round) = _count(old), _count(new)
    return now < was or was_round and now_round


def _count(part: str) -> tuple[float, bool]:
    """Return the number in a cut part, and whether it is round."""
    found = re.search(_COUNT, part, re.IGNORECASE)
    assert found is not None
    text = found[0].lower()
    if text[-1] in "km":
        return float(text[:-1].replace(",", ".")) * {"k": 1_000, "m": 1_000_000}[text[-1]], True
    digits = re.sub("[.,]", "", text)
    return int(digits), digits.endswith("00")
