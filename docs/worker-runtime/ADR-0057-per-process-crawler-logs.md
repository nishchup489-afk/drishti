---
id: ADR-0057
title: Per-process crawler logs and clean Ctrl+C shutdown
status: accepted
date: 2026-12-17
area: crawler
feature: worker-runtime
code: [config/crawler_logging.py, crawler/worker/runner.py]
related: [INC-0039]
---

# ADR-0057 · Per-process crawler logs and clean Ctrl+C shutdown

Each crawler process owns a rotating file named `logs/crawler-<pid>.log`. This gives the supervisor and each worker an independent rollover path and lets operators match a worker PID in the terminal monitor to its log file. [Incident record](INC-0039-windows-crawler-log-rotation.md)

## Implementation

- With file logging enabled, each file rotates at 10 MiB and retains up to five backups for that PID. Standalone workers and supervised workers use the same naming rule. [Logging configuration](../../config/crawler_logging.py)
- Ctrl+C cancels the running worker through `asyncio.run()`. After worker cleanup, the CLI catches `KeyboardInterrupt` and returns `0`. The supervisor waits for its children and reports their exit codes. [Crawler runner](../../crawler/worker/runner.py)

## Resume and verify a crawl

From the repository root, start the crawler. It uses the existing PostgreSQL frontier and synchronizes enabled sources at startup.

```powershell
poetry run python -m crawler.worker.runner --balanced
```

The startup message lists both worker PIDs. In the terminal monitor, press `r` and confirm both new workers appear online. Older entries can still show `stopped` or `offline` because the monitor includes recent historical heartbeats. With file logging enabled, the balanced run creates one file for the supervisor and one for each of its two workers. [Terminal monitor guide](../monitoring-and-telemetry/terminal-monitor.md)

```powershell
Get-ChildItem .\logs\crawler-*.log | Sort-Object LastWriteTime -Descending | Select-Object -First 3 Name, LastWriteTime
```

For console-only logging, set `$env:CRAWLER_LOG_TO_FILE = 'false'` in the crawler's PowerShell tab before starting it.

## Trade-offs

Per-process files use the existing Python handler. Console-only logging also avoids file contention and is available when local log history is unnecessary. A single combined file would require a single writer or a multiprocess-safe handler for rollover. Revisit that option if an operator needs one merged stream or a shared retention limit. Rotation limits history per PID, so log files from older runs can accumulate across process restarts.
