# Groundwork 0.3 — Baseline harness

December 9, 2026 · Status: harness verified, provisional live estimate available

Item 0.3 needs a 1.0 baseline that every later phase can compare against. The script that produces it now exists. The recorded numbers do not yet. Codex wrote the harness, and Claude reviewed and documented it.

## What was added

[`tests/benchmarks/rerun_baseline.py`](../../tests/benchmarks/rerun_baseline.py) runs [`fake_web_load.py`](../../tests/benchmarks/fake_web_load.py) with one fixed configuration and reduces its output to the checklist's numbers. The configuration is the balanced run mode with 2 workers, concurrency 40, batch size 20, a 2-second per-host gap, 500 ms fake latency and 1-second polling, over 400 hosts × 125 pages for 40 seconds. `--seconds`, `--hosts` and `--pages-per-host` can be changed for a smoke run. `--output` also writes the report to a file.

| Report field | Source |
| --- | --- |
| `pages_per_hour`, `documents_stored_per_hour` | `pages_fetched` and `documents_stored` summed from the run's `crawl_attempt.telemetry` |
| `attempt_success_percent` | attempts with outcome `success` or `not_modified` over finished attempts |
| `workers`, `worker_memory` | each worker's peak RSS: `GetProcessMemoryInfo` on Windows, `getrusage` elsewhere |
| `sql_statements_per_page` | statements counted by a SQLAlchemy `before_cursor_execute` hook in each worker |
| `database_growth_bytes_per_100k_documents` | `pg_database_size()` growth over net new `document` rows |
| `revision`, `dirty_worktree` | `git rev-parse HEAD` and `git status`, so a report says what code it measured |

The workload counts only `fakeweb-*` sources, so other rows in the database do not skew it. Each worker writes `worker-<pid>.json` next to its request log, and `fake_web_load.py` adds these files to its report as `worker_stats`.

## Verification and deferred benchmark

Run it once against a disposable, migrated PostgreSQL database whose name contains `test`, then put the numbers in `docs/benchmarks/1.0-baseline.md`:

```powershell
$env:BENCH_DATABASE_URL = "postgresql+asyncpg://.../drishti_test"
poetry run python tests/benchmarks/rerun_baseline.py --output docs/benchmarks/1.0-baseline.json
```

A 12-second smoke run used two workers, four fake hosts and ten pages per host on disposable PostgreSQL 18. It fetched 15 pages, stored 15 documents, and reported 100% successful attempts. This confirms that the harness produces its report end to end.

The [one-hour live crawl](groundwork-0.6-write-path.md#observed-run-one-hour-against-real-documentation-sites) is the provisional estimate. The separate one-hour and 24-hour synthetic runs, daily-rate fields in the harness, and published 1.0 comparison remain deferred.

Caveats for whoever records it:

- The current `main` already includes Groundwork 0.4 and 0.5. Running it there measures the groundwork code, not pure 1.0. To get a true 1.0 number, run it on `33306c8` too, which needs the new `fake_web_load.py` counters copied over.
- Peak RSS on Windows is the working-set peak, which is not directly comparable with Linux `ru_maxrss`. Record the OS with the numbers.
