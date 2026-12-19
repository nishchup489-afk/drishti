---
id: INC-0039
title: Windows crawler processes collided during log rotation
status: resolved
date: 2026-12-17
severity: low
area: crawler
feature: worker-runtime
code: [config/crawler_logging.py, crawler/worker/runner.py]
fix_commits: []
related: [ADR-0057]
---

# INC-0039 · Windows crawler processes collided during log rotation

## Signature

```text
--- Logging error ---
PermissionError: [WinError 32] The process cannot access the file because it is being used by another process
```

The traceback runs through `RotatingFileHandler.doRollover()` and `os.rename()` while moving `logs/crawler.log` to `logs/crawler.log.1`.

## Summary

A local Windows run of `crawler.worker.runner --balanced` started two crawler workers. When the shared log reached 10 MiB, rotation failures dropped log records and flooded the terminal with tracebacks. Crawl attempts continued during the logging errors. Around 23:11 EST, Ctrl+C interrupted both workers. They recorded their stopped heartbeats, and the supervisor reported exit code `3221225786` (`0xC000013A`).

The terminal monitor showed those worker stops alongside failed and blocked attempts from individual URLs. Use `Enter` on an attempt row to inspect its HTTP status and stage details. [Terminal monitor guide](../monitoring-and-telemetry/terminal-monitor.md)

## Expected and actual behavior

- The supervisor and workers should rotate their logs while the crawl continues. They all opened the same path, so Windows refused the rename while another process held the file open.
- Ctrl+C should let workers finish cleanup and exit quietly. Cleanup ran, then `asyncio.run()` surfaced `KeyboardInterrupt` at the CLI boundary and printed a traceback.

## Root cause

Every crawler process opened its own standard-library `RotatingFileHandler` on `logs/crawler.log`. Those handlers rotate independently. The tracebacks occurred inside the logging handler, including during routine SQLAlchemy messages. The final worker traceback came from Ctrl+C during the polling loop.

## Resolution and verification

Each crawler process now rotates `logs/crawler-<pid>.log`. The worker CLI returns exit code `0` after a normal Ctrl+C and async cleanup. [Solution and recovery steps](ADR-0057-per-process-crawler-logs.md)

- A Windows smoke test forced rollover in two subprocesses with both file handles open. Both produced a `.1` backup and exited without a logging error.
- The balanced-worker regression test checks that the supervisor and both workers write distinct logs. The Ctrl+C regression raises SIGINT and checks cleanup and exit status. [Run-mode tests](../../tests/crawler/worker/test_run_modes.py)
- `poetry run pytest -q` passed with 784 tests and 37 subtests. The run-mode suite passed again after the shutdown test was updated to exercise SIGINT through `asyncio.run()`.

## Rules for future changes

- Give each independently rotating handler an exclusive log path within the working directory.
- Verify cleanup and exit status for Ctrl+C. Keep startup failures visible through a nonzero exit status.
