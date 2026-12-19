# Standalone crawl monitor — first run

December 14, 2026

The first `poetry run drishti monitor --once` completed at 22:17:36 EST against the local Drishti PostgreSQL database.

| Metric | First snapshot |
| --- | ---: |
| Completed crawl attempts per second, preceding five minutes | 0.00 |
| Workers online | 18 |
| Due crawl targets | 8,577 |
| Expired leases | 0 |
| Recent failed or blocked attempts listed | 0 |

The interactive dashboard also opened in a Windows terminal, refreshed against the same database, and exited cleanly with `q`. PostgreSQL reported `transaction_read_only=on` and `transaction_isolation=repeatable read` for a monitor session. The interactive tests exercised attempt inspection and recovery after a failed refresh. Launching inside the Wave desktop app still needs a live check.

The [terminal monitor guide](../docs/monitoring-and-telemetry/terminal-monitor.md) covers the Wave setup and controls.
