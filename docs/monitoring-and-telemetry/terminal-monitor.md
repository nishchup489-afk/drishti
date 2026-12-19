# Drishti terminal monitor

`drishti monitor` is a Textual dashboard packaged with Drishti. It connects directly to the migrated PostgreSQL database configured for the crawler. Run it from the repository root so it can load `config/.env`. An exported `DATABASE_URL` takes precedence.

## Run in Wave

Open a terminal block beside the crawler or its logs. From the Drishti repository root, run the following commands. Run `poetry install` once after pulling the monitor to install its dependencies and register the CLI.

```sh
poetry install
poetry run drishti monitor
```

The same command works in a regular terminal or an SSH shell with Drishti installed. The monitor can open before workers start and will pick up new heartbeats on refresh.

| Key | Action |
| --- | --- |
| `Tab` | Move between tables |
| Arrow keys | Navigate attempts or scroll a table |
| `Enter` | Open the selected attempt's URL, HTTP status, error and stage timeline |
| `Esc` | Close attempt details |
| `r` | Refresh now |
| `q` | Quit the monitor |

The default refresh interval is 15 seconds, with a minimum of 5. `--source-id` filters the throughput, frontier counts and failed or blocked attempts. Worker heartbeats cover the whole crawler. Use `--once` to print a Rich snapshot and exit, including from a shell without a terminal. It exits with status `1` on a database read error.

```sh
poetry run drishti monitor --refresh 30
poetry run drishti monitor --source-id 12
poetry run drishti monitor --once
```

## Read the dashboard

- **URLs/s** is the number of crawl attempts completed in the preceding five minutes divided by 300. A completed attempt can succeed, fail or be blocked.
- **Due** counts queued targets whose next fetch time has arrived. **Expired leases** counts leased targets with a missing lease deadline or one that has passed.
- **Workers** shows the 50 most recent heartbeats. A worker is online if it has not stopped and its heartbeat is at most 20 seconds old at the time of the snapshot. The active column counts the targets reported by that worker.
- **Failed and blocked attempts** shows up to 30 attempts started in the preceding 24 hours. The attempt inspector reads their stage events on demand. An attempt can have no recorded stage events.

Every snapshot and attempt lookup uses a PostgreSQL read-only transaction. If a refresh fails, the dashboard keeps the last successful snapshot and marks it stale. Check `DATABASE_URL` and the current Drishti schema if the first snapshot fails.

The [monitor module](../../crawler/monitor.py) owns the CLI and screen. It shares the existing [monitoring](../../crawler/worker/monitoring.py) and [reporting](../../crawler/worker/reporting.py) queries with Drishti's other tools. See the [first-run milestone](../../0-project-log/standalone-crawl-monitor.md) for the initial verification.
