"""The rules that say which small changes of a line are noise, for `drishti diff`.

A rule cuts the part that may change without meaning out of a line. A changed line is
noise only if nothing else differs. A rule must not match when it is not sure, because
hiding a real change is worse than showing noise. ADR-0062 has the reasons.
"""
from __future__ import annotations

import re
from datetime import timedelta

# Raise it when the same two texts would get another kind or size in the `change` table, here
# or in page_diff.py. The indexer then computes the rows of older rules again.
NOISE_RULES_VERSION = 1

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
_AGE_NAME = "relative time"
_UNITS = {"second": 1, "minute": 60, "hour": 3_600, "day": 86_400, "week": 604_800, "month": 2_629_800, "year": 31_557_600}
_AGE_PART = rf"(?:\d+|an?) (?:{'|'.join(_UNITS)})s?"
# Such as "10 days ago", "(2 weeks ago)" or "| Ended 1 year and 3 months ago". With other
# words in front of it, as in "backups from up to 1 year ago", it may be a limit.
_AGE = re.compile(rf"((?:^|[|;,(·•] ?)(?:[a-z]+ed )?){_AGE_PART}(?:(?:,| and|, and)? {_AGE_PART})* ago(?= ?(?:$|[|;,)·•]))",
                  re.IGNORECASE)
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


def cut_noise(line: str, *, in_table: bool = False) -> tuple[str, tuple[tuple[str, str], ...]]:
    """Return a line without its noise, and each cut part with the name of its rule.

    If the first values of two lines are equal, noise_names says whether they differ only
    in noise. Do not call this for code, a heading or a title, where a number or a date may
    be the content itself. In a table that is so too, and only relative times are cut.
    """
    line = " ".join(line.split())
    parts = []
    for name, pattern in (*(() if in_table else _RULES), (_AGE_NAME, _AGE)):
        def cut(match: re.Match[str]) -> str:
            kept = "".join(group for group in match.groups() if group)
            parts.append((name, match[0]))
            # PostgreSQL cannot store this character, so no page can contain the mark.
            return f"{kept}\0{name}\0"
        line = pattern.sub(cut, line)
    return line, tuple(parts)


def noise_names(
    old: tuple[tuple[str, str], ...], new: tuple[tuple[str, str], ...], elapsed: timedelta,
) -> tuple[str, ...] | None:
    """Name the rules whose parts differ between two lines that are equal without them.

    The time between the two visits is elapsed. Returns None if a part may be a real change.
    """
    changed = [(name, was, now) for (name, was), (_, now) in zip(old, new) if was != now]
    if any(name == _COUNT_NAME and _may_be_limit(was, now) for name, was, now in changed):
        return None
    if any(name == _AGE_NAME and not _same_event(was, now, elapsed) for name, was, now in changed):
        return None
    return tuple(dict.fromkeys(name for name, _, _ in changed))


def _may_be_limit(old: str, new: str) -> bool:
    """Whether a changed count may be the limit of a plan, such as "10,000 views".

    A counter of a page mostly grows, and it is hardly ever round twice. It can go down,
    because comments and likes can be deleted, but a limit that went down looks the same.
    """
    (was, was_round), (now, now_round) = _count(old), _count(new)
    return now < was or was_round and now_round


def _same_event(old: str, new: str, elapsed: timedelta) -> bool:
    """Whether a relative time grew by the time between the visits.

    If it did not, as in "9 days ago" and then "2 days ago", something new happened.
    """
    (old_least, old_most), (new_least, new_most) = _age(old), _age(new)
    return new_least - old_most <= elapsed.total_seconds() <= new_most - old_least


def _age(part: str) -> tuple[float, float]:
    """Return the least and the most seconds that a relative time can stand for.

    A site can round "2 days" down from almost 3 days, or up from 1.5 days.
    """
    seconds = unit = 0
    for number, name in re.findall(rf"(\d+|an?) ({'|'.join(_UNITS)})", part.lower()):
        unit = _UNITS[name]
        seconds += (int(number) if number.isdigit() else 1) * unit
    return seconds - unit / 2, seconds + unit


def _count(part: str) -> tuple[float, bool]:
    """Return the number in a cut part, and whether it is round."""
    found = re.search(_COUNT, part, re.IGNORECASE)
    assert found is not None
    text = found[0].lower()
    if text[-1] in "km":
        return float(text[:-1].replace(",", ".")) * {"k": 1_000, "m": 1_000_000}[text[-1]], True
    digits = re.sub("[.,]", "", text)
    return int(digits), digits.endswith("00")
