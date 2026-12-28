"""How `drishti diff` draws the changes in a terminal."""
import io
from datetime import datetime, timedelta, timezone

import pytest
from rich.console import Console

from crawler.page_diff_view import DiffView
from db.models.document_version import DocumentVersion

URL = "https://example.com/prices"


def version(number, body, *, headings=(), title="Prices", extractor=1):
    moment = datetime(2026, 5, 3, 23, 30, tzinfo=timezone(timedelta(hours=-2))) + timedelta(days=number)
    return DocumentVersion(version_no=number, fetched_at=moment, title=title, description=None, body=body,
                           extractor_version=extractor, metadata_={"headings": list(headings), "code_blocks": []})


def view(old, new, *, show_all=False, **values):
    return DiffView(URL, version(1, old, **values), version(2, new, **values), show_all)


def terminal(**options):
    # The environment is empty, so that NO_COLOR or COLUMNS outside the test changes nothing.
    return Console(**{"file": io.StringIO(), "force_terminal": True, "color_system": "truecolor", "width": 80,
                      "legacy_windows": False, "_environ": {}} | options)


def lines(drawn, **options):
    """The text on the screen without colors, one string for each row."""
    return [row.rstrip() for row in
            "".join(part.text for part in terminal(**options).render(drawn)).splitlines()]


def parts(drawn, wanted):
    """The pieces of text whose style passes the test."""
    return [part.text for part in terminal().render(drawn) if part.style and part.text.strip() and wanted(part.style)]


def marked(old, new):
    return parts(view(old, new), lambda style: style.bgcolor)


def test_whole_view():
    old = "Prices\nPlans\nPro | $20\nOld text.\nUpdated 3 May 2026"
    new = "Prices\nPlans\nPro | $25\nQuite another sentence.\nMore.\nUpdated 4 May 2026"
    assert lines(view(old, new, headings=["Prices", "Plans"])) == [
        "Prices",
        URL,
        "From version 1, 5 May 2026, 01:30 UTC",
        "To   version 2, 6 May 2026, 01:30 UTC",
        "1 change  +3 -2 lines  1 small change hidden",
        "",
        "Text · Plans",
        "  - Pro | $20",
        "  - Old text.",
        "  + Pro | $25",
        "  + Quite another sentence.",
        "  + More.",
        "",
        "1 small change hidden: last updated date. Add --all to see it.",
    ]


def test_removed_is_red_and_added_is_green():
    drawn = view("Old text.", "Quite another sentence.")
    assert parts(drawn, lambda style: style.color and style.color.name == "red") == [" -1", "  - ", "Old text."]
    assert parts(drawn, lambda style: style.color and style.color.name == "green") == [
        "  +1", "  + ", "Quite another sentence."]


def test_blocks_are_apart():
    assert lines(view("One\nsame\nTwo", "Eins\nsame\nZwei"))[5:] == [
        "", "Text", "  - One", "  + Eins", "", "Text", "  - Two", "  + Zwei"]


@pytest.mark.parametrize("old, new, words", [
    ("The Pro plan costs $20 a month.", "The Pro plan costs $25 a month.", ["$20", "$25"]),
    ("It costs 1,200.50 euros now.", "It costs 1,300.50 euros now.", ["1,200.50", "1,300.50"]),
    ("Call run(timeout=10) first.", "Call run(timeout=30) first.", ["10", "30"]),
    ("We answer within one day.", "We always answer within one day.", ["always"]),
    ("Is this free?", "Is this free!", ["?", "!"]),
    ("Basic | $10\nPro | $20", "Basic | $12\nPro | $25", ["$10", "$20", "$12", "$25"]),
])
def test_words_that_differ_are_marked_in_a_certain_pair(old, new, words):
    assert marked(old, new) == words


@pytest.mark.parametrize("old, new", [
    ("Old servers stop in June.", "Ask us about discounts for schools."),
    ("Old servers stop in June.", "The next event is in Berlin."),
    ("Pro | $20", "Pro | $25\nTeam | $40"),
    ("The plan costs $20 a month.\nThe plan costs $30 a month.", "The plan costs $25 a month.\nThe plan costs $35 a month."),
    ("- - - -", "* * * *"),
    ("word " * 500 + "$20", "word " * 500 + "$25"),
    ("\n".join(f"Row {number} costs $20" for number in range(21)), "\n".join(f"Row {number} costs $25" for number in range(21))),
    ("Python text.", ""),
], ids=["other words", "one equal word", "other number of lines", "fits several lines", "no words", "long line", "many lines", "removed"])
def test_nothing_is_marked_if_the_pair_is_not_certain(old, new):
    assert marked(old, new) == []


def test_marking_stays_fast_with_repeated_words():
    assert "$20" in marked("a " * 900 + "$20", "a " * 900 + "$25")


def test_small_changes_are_dimmed_and_name_the_rule():
    drawn = view("One\nsame\nUpdated 3 May 2026", "Eins\nsame\nUpdated 4 May 2026", show_all=True)
    assert "Text  (small change: last updated date)" in lines(drawn)
    assert "1 change  +1 -1 lines  1 small change shown" in lines(drawn)
    assert lines(drawn)[-1] == "1 small change shown because of --all: last updated date."
    assert parts(drawn, lambda style: style.dim) == [
        "Text  (small change: last updated date)", "  - ", "Updated 3 May 2026", "  + ", "Updated 4 May 2026"]


def test_no_real_changes():
    drawn = view("Updated 3 May 2026\nsame\n5 views", "Updated 4 May 2026\nsame\n6 views")
    assert lines(drawn)[4:] == ["No real changes  2 small changes hidden", "", (
        "2 small changes hidden: last updated date, view or comment count. Add --all to"), "see them."]
    assert parts(drawn, lambda style: style.bold)[-1] == "No real changes"
    assert lines(view("Same", "Same"))[4:] == ["No real changes"]


def test_parser_warning_stands_out():
    warning = ["Note: Drishti does not know if it read both versions in the same way.",
               "A difference may come from Drishti and not from the page."]
    drawn = view("One", "Eins", extractor=None)
    assert lines(drawn)[5:9] == ["", *warning, ""]
    assert parts(drawn, lambda style: style.color and style.color.name == "yellow") == warning


def test_page_text_is_not_markup():
    text = "[red]Hot[/red] [link=https://example.com]here[/link] :rocket: [/]"
    drawn = view("Old text.", text, headings=[text], title=text)
    assert lines(drawn)[0] == text and f"  + {text}" in lines(drawn)
    assert not parts(drawn, lambda style: style.link)


def test_control_characters_are_made_visible():
    drawn = view("\x1b[2J\nOld", "\x1b[2J\n\x9b1mNew\u202e", headings=["\x1b[2J"], title="\x1b]0;x\x07\nPrices")
    assert lines(drawn)[0] == r"\x1b]0;x\x07 Prices"
    assert lines(drawn)[6:] == [r"Text · \x1b[2J", "  - Old", r"  + \x9b1mNew\u202e"]


@pytest.mark.parametrize("width", [80, 40])
def test_long_lines_wrap_under_the_text(width):
    text = "A long sentence about generators in Python. " * 5 + "x" * 100
    rows = lines(view("Old", text), width=width)[7:]
    assert rows[0] == "  - Old" and rows[1].startswith("  + A long") and len(rows) > 4
    assert all(row.startswith("    ") and row[4] != " " for row in rows[2:]) and max(map(len, rows)) <= width
    assert "".join(row[4:] for row in rows[1:]).replace(" ", "") == text.replace(" ", "")


def test_very_narrow_window():
    assert lines(view("Old", "New"), width=3)[-1].strip() == "w"


def test_no_color():
    console = terminal(_environ={"NO_COLOR": "1"})
    console.print(view("Pro | $20", "Pro | $25"))
    output = console.file.getvalue()
    # Bold text may stay, but no color code.
    assert "\x1b[1m" in output and not any(code in output for code in ("\x1b[3", "\x1b[4", ";3", ";4"))
    assert "+ " in output and "- " in output
