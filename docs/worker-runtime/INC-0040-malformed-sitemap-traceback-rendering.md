---
id: INC-0040
title: Crawler console failed to render a malformed sitemap traceback
status: resolved
date: 2026-12-17
severity: low
area: crawler
feature: worker-runtime
code: [config/crawler_logging.py, crawler/parser/sitemap.py, crawler/worker/jobs/jobs.py]
fix_commits: []
related: [INC-0039]
---

# INC-0040 · Crawler console failed to render a malformed sitemap traceback

## Signature

```text
xml.parsers.expat.ExpatError: XML or text declaration not at start of entity: line 2, column 0
crawler.parser.errors.MalformedContentError: Invalid or unsafe sitemap XML
--- Logging error ---
TypeError: str or Text instance required, not ExpatError(...)
```

The rendering failure appears in `rich/traceback.py` at `highlighter(stack.syntax_error.msg)`. The terminal monitor showed both crawl workers online during diagnosis.

## Root cause

A newline before the XML declaration caused Expat to reject the sitemap. ElementTree wrapped the Expat exception in `ParseError`, a `SyntaxError` subclass, and put the exception object in its `msg` field. The sitemap parser raised `MalformedContentError` with that cause. Rich tried to highlight `msg` as text and raised `TypeError` while the worker was logging the failure.

## Solution

The crawler console uses Python's standard exception formatter and keeps Rich for the surrounding log output. This prints the complete exception chain, including the original XML diagnostic. The job handler still records the parse failure and retries the target under the existing backoff policy. [Crawler logging configuration](../../config/crawler_logging.py) · [Job handler](../../crawler/worker/jobs/jobs.py)

The logging configuration loads on startup. To apply it to a running crawler, stop it with Ctrl+C and start it again using the same command and flags.

## Verification

The regression reproduces the exact XML error with file logging disabled. Before the fix, the console emitted the secondary logging error. After the fix, the console printed the worker message and both parser diagnostics. The logging, run-mode, sitemap, and feed suites passed with 47 tests. [Regression test](../../tests/crawler/worker/test_logging_config.py)

## Rules for future changes

- Keep chained parser exceptions printable with file logging disabled.
