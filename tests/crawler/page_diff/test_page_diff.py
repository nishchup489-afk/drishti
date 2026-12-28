"""Differences between two texts, for cases that a pair of small HTML pages does not cover."""
from time import perf_counter

import pytest

from crawler.page_diff import Change, PageText, compare_texts


def text(body, **parts):
    return PageText("Title", None, body, **parts)


def names(old, new, **parts):
    """The noise names of the only change between two bodies. Empty means that it is shown."""
    [change] = compare_texts(text(old, **parts), text(new, **parts))
    return change.noise


@pytest.mark.parametrize("old, new, name", [
    ("Last updated on Apr 3, 2026 by Ana", "Last updated on May 13, 2026 by Ana", "last updated date"),
    ("Last updated 2026-05-03T12:30:00Z", "Last updated 2026-05-04T01:02:03.5+02:00", "last updated date"),
    ("Last update: October 2025", "Last update: 2026", "last updated date"),
    ("Date modified: 03/05/2026", "Date modified: 14/05/26", "last updated date"),
    ("Article updated: Monday, 3rd May 2026", "Article updated: Tue, 4 May 2026", "last updated date"),
    ("UPDATED 03.05.2026 10:30", "UPDATED 04.05.2026 9:15", "last updated date"),
    ("Updated: 10:30 AM GMT on 3 May", "Updated: 1:05 p.m. GMT on 4 May", "last updated date"),
    ("Last edited yesterday at 10:30", "Last edited today at 8:15", "last updated date"),
    ("Updated an hour ago", "Updated 5m ago", "last updated date"),
    ("Updated just now", "Updated 3 May 2026", "last updated date"),
    ("Last updated 3 May 2026. Read the terms.", "Last updated 4 May 2026. Read the terms.", "last updated date"),
    ("First published: 3 May 2026", "First published: 4 May 2026", "publication date"),
    ("Posted 2 days ago", "Posted about 3 days ago", "publication date"),
    ("Copyright © 2025 Example Inc.", "Copyright © 2026 Example Inc.", "copyright year"),
    ("Copyright (c) 2025 Example", "Copyright (c) 2025-2026 Example", "copyright year"),
    ("Copyright 2025 Example", "Copyright 2026 Example", "copyright year"),
    ("© Example Inc. 2025", "© Example Inc. 2015 - 2026", "copyright year"),
    ("© 2025 Example | Terms", "© 2026 Example | Terms", "copyright year"),
    ("Guide · © 2025 · Example", "Guide · © 2026 · Example", "copyright year"),
    ("1 reply", "2 replies", "view or comment count"),
    ("999 likes", "1.2k likes", "view or comment count"),
    ("Views: 10", "Views: 1,000", "view or comment count"),
    ("1.255 views", "1.3k views", "view or comment count"),
    ("Published May 2025", "Published May 2026", "publication date"),
    ("Comments (4)", "Comments (5)", "view or comment count"),
    ("By Ana • 5 visits", "By Ana • 6 visits", "view or comment count"),
    ("two  spaces", "two spaces", "spacing"),
    ("one\n\ntwo", "one\ntwo", "spacing"),
])
def test_small_change_is_hidden(old, new, name):
    assert names(old, new) == (name,)


def test_both_reasons_for_one_line_are_named():
    assert names("Updated 3 May 2026 · 5 views", "Updated 4 May 2026 · 6 views") == ("last updated date", "view or comment count")
    assert names("Updated 3 May 2026 · 5 views", "Updated 3 May 2026 · 6 views") == ("view or comment count",)


@pytest.mark.parametrize("old, new", [
    ("Updated price: $10", "Updated price: $12"),
    ("Updated 3 May 2026: the fee is $10", "Updated 4 May 2026: the fee is $12"),
    ("Updated 3 May 2026: rules for January", "Updated 4 May 2026: rules for January"),
    ("Updated 3 May 2026", "Published 3 May 2026"),
    ("Last updated 3 May 2026. Support ends in 2026.", "Last updated 3 May 2026. Support ends in 2027."),
    ("Updated 1.2.3", "Updated 1.2.4"),
    ("Updated 2026.1.2", "Updated 2026.1.3"),
    ("Released 3 May 2026", "Released 4 May 2026"),
    ("Effective date: 3 May 2026", "Effective date: 4 May 2026"),
    ("Version 2 was published on 3 May 2026", "Version 2 was published on 4 May 2026"),
    ("3 May 2026", "4 May 2026"),
    ("Starts 3 days ago", "Starts 4 days ago"),
    ("(c) 2026 budget: $10", "(c) 2027 budget: $10"),
    ("© 2026.1", "© 2027.1"),
    ("© 2026 Example Fair 2026", "© 2026 Example Fair 2027"),
    ("© 2026 Example, tel. 100", "© 2026 Example, tel. 200"),
    ("$10 views", "$12 views"),
    ("5 stars", "4 stars"),
    ("100 downloads", "50 downloads"),
    ("10 comments per day", "20 comments per day"),
    ("5 views", "5 likes"),
    ("6 views", "5 views"),
    ("1.3k views", "1,255 views"),
    ("900k views", "1.2M views"),
    ("1,5k views", "1,7k views"),
    ("4.5 views", "4.6 views"),
    ("Updated 3 May 2026 · 6 views", "Updated 4 May 2026 · 5 views"),
    ("Published in 2019", "Published in 2020"),
    ("Published 2019 by Ana", "Published 2020 by Ana"),
    ("No comments", "1 comment"),
    ("Updated 3 May 2026 | Free", "Updated 4 May 2026 | Free"),
    ("1,000 views | $10", "1,250 views | $10"),
    ("log in", "login"),
    ("Sale", "sale"),
    # The page itself shows the name of a rule.
    ("Updated 3 May 2026", "Updated last updated date"),
])
def test_change_that_only_looks_small_is_shown(old, new):
    assert names(old, new) == ()


@pytest.mark.parametrize("old, new", [
    ("Updated 3 May 2026", "Updated 4 May 2026"), ("5 views", "6 views"), ("a  b", "a b"), ("x\n\ny", "x\ny"),
    ("x ", "x"), ("\tx", "    x"),
    # This character ends a line for splitlines(), but not in a page.
    ("Updated 3 May 2026\u2028x", "Updated 4 May 2026\u2028x"),
])
def test_nothing_is_hidden_in_code(old, new):
    assert not [change.noise for change in compare_texts(
        text(old, code_blocks=(old,)), text(new, code_blocks=(new,))) if change.noise]


def test_line_that_may_be_code_is_compared_exactly():
    # The same line is a paragraph and code, so it is not certain which one lost its spaces.
    [change] = compare_texts(text("a  b\nx\na  b", code_blocks=("a  b",)), text("a  b\nx\na b", code_blocks=("a  b",)))
    assert change == Change("Text", None, ("a  b",), ("a b",))


def test_spaces_are_shown_if_only_one_side_may_be_code():
    changes = compare_texts(text("a b\nx\na b", code_blocks=("a b",)), text("a  b\nx\na  b"))
    assert [(change.removed, change.added, change.noise) for change in changes] == [(("a b",), ("a  b",), ())] * 2


def test_code_that_became_text_with_other_spaces_is_shown():
    changes = compare_texts(text("a b", code_blocks=("a b",)), text("a  b"))
    assert changes == [Change("Code", None, ("a b",), ()), Change("Text", None, (), ("a  b",))]


@pytest.mark.parametrize("body, parts", [
    pytest.param("Note\nHello\nNote", {"headings": ("Note",)}, id="heading or text"),
    pytest.param("Note\nHello\nNote", {"code_blocks": ("Note",)}, id="code or text"),
    pytest.param("Home | Note", {}, id="one line with a bar"),
])
def test_uncertain_kind_is_text(body, parts):
    [change] = compare_texts(text(body, **parts), text(""))
    assert change.kind == "Text" and change.removed == tuple(body.split("\n"))


def test_heading_with_inline_tags_is_found():
    # The parser saves such a heading with spaces around the tags.
    [change] = compare_texts(text("The run() method\none", headings=("The run () method",)),
                             text("The run() method\ntwo", headings=("The run () method",)))
    assert change.heading == "The run() method"


@pytest.mark.parametrize("empty", [None, ""])
def test_empty_body(empty):
    assert compare_texts(text(empty), text(empty)) == []
    assert compare_texts(text(empty), text("Hello")) == [Change("Text", None, (), ("Hello",))]
    assert compare_texts(text("Hello"), text(empty)) == [Change("Text", None, ("Hello",), ())]


def test_description_that_appears_is_shown():
    assert compare_texts(PageText("T", None, "x"), PageText("T", "About", "x")) == [Change("Description", None, (), ("About",))]


def test_date_line_of_a_new_entry_is_shown():
    old = "Entry 1\nPublished 1 May 2026"
    [change] = compare_texts(text(old), text(f"Entry 2\nPublished 2 May 2026\n{old}"))
    assert change == Change("Text", None, (), ("Entry 2", "Published 2 May 2026"))


def _long_page(marker):
    return "\n".join(f"Paragraph {number} about Python {marker if number % 100 == 50 else ''} generators" for number in range(5000))


def _table(marker):
    return "\n".join(f"Feature {number}{marker if number % 100 == 50 else ''}\nYes" for number in range(3000))


@pytest.mark.parametrize("old, new, count", [
    pytest.param(_long_page("old"), _long_page("new"), 50, id="long page"),
    pytest.param(_table(""), _table(" new"), 30, id="every second line is the same"),
    pytest.param("Yes\n" * 3000, "Yes\nNo\n" * 1500, 1, id="nearly all lines are the same"),
])
def test_large_page_stays_fast(old, new, count):
    start = perf_counter()
    changes = compare_texts(text(old), text(new))
    # Takes well under a second. Without the limit, the last case takes minutes.
    assert perf_counter() - start < 10
    assert len(changes) == count
