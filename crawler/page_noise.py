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
_DATE = (r"(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?\.?,? )?"
         rf"(?:{_YEAR}-{_MONTH_NUMBER}-{_DAY}|{_YEAR}/{_MONTH_NUMBER}/{_DAY}|"
         rf"{_DAY}\.{_MONTH_NUMBER}\.{_YEAR}|\d\d?[/-]\d\d?[/-](?:{_YEAR}|\d\d)|"
         rf"{_DAY}\.? {_MONTH},?(?: {_YEAR})?|{_MONTH} {_DAY},? {_YEAR}|{_MONTH} {_DAY}|{_MONTH},? {_YEAR}|{_YEAR})")
_TIME = (r"\d\d?:\d\d(?::\d\d(?:\.\d+)?)?(?: ?[ap]\.?m\.?)?"
         r"(?: ?\(?(?:z|utc|gmt|[ecmp][sd]?t|b?st|cest|ist|jst)\)?)?(?: ?[+-]\d\d:?\d\d)?")
_AGO = (r"(?:(?:about |almost |over )?(?:\d+|an?|(?:a )?few) ?"
        r"(?:seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h|days?|d|weeks?|w|months?|mo|years?|y) ago|just now)")
_WHEN = (rf"(?:{_AGO}|(?:{_DATE}|today|yesterday)(?:(?:t|,? at |,? ){_TIME})?|{_TIME}(?:,? (?:on )?{_DATE})?)")

# A rule looks at a whole line or at a part of it between dots, such as
# "By Ana · Updated 3 May 2026 · 120 views". A date inside a sentence does not match.
_START = r"((?:^|[·•] ?)"
_END = r"(?= ?(?:$|[·•])|\.(?: |$))"
_PAGE = r"(?:(?:this )?(?:page|article|post|document|guide)(?: was)? )?"
_YEARS = rf"{_YEAR}(?: ?[-–] ?(?:{_YEAR}|present))?"

# Name in the output, pattern. The first group stays in the line and the rest is cut out,
# apart from the unit of a counter.
_RULES = tuple((name, re.compile(pattern, re.IGNORECASE)) for name, pattern in (
    ("last updated date",
     rf"{_START}{_PAGE}(?:last |date )?(?:updated?|modified|edited)(?: ?: ?| on | at | )){_WHEN}(?:{_END}|(?= by ))"),
    ("publication date",
     rf"{_START}{_PAGE}(?:first |date )?(?:published|posted)(?: ?: ?| on | at | )){_WHEN}(?:{_END}|(?= by ))"),
    ("copyright year",
     rf"{_START}(?:copyright ?(?:©|\(c\))?|©) ?){_YEARS}(?![\w.,-]*\d)"),
    ("copyright year",
     rf"{_START}(?:copyright ?)?© ?[^\d·•\0]{{1,60}}? ){_YEARS}{_END}"),
    ("view or comment count",
     rf"{_START})\d[\d.,]*(?: ?[km])? (view|visit|like|comment|repl|reaction|clap)(?:s|y|ies)?{_END}"),
    ("view or comment count",
     rf"{_START}(?:views|visits|likes|comments|replies|reactions|claps) ?[:(] ?)\d[\d.,]*(?: ?[km])?\)?{_END}"),
))


def cut_noise(line: str) -> tuple[str, tuple[tuple[str, str], ...]]:
    """Return a line without its noise, and each cut part with the name of its rule.

    Two lines differ only in noise if their first values are equal. Do not call this for
    code or for a line of a table, where a number or a date may be the content itself.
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
