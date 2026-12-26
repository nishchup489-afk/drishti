# Crawler telemetry

Area: crawler · Status: active

## Purpose

Persists stage events and worker heartbeats and exposes them through backend-owned read-only reports. Event volume and retention need measurement; heartbeat presence does not prove successful crawl progress.

Reviewed against `facd333` on 2026-11-02. “Active” means implementation exists, not that it is integrated into every caller or production-verified.

The [standalone terminal monitor](terminal-monitor.md) reads these records directly from Drishti's PostgreSQL database.

## Daily throughput

The [crawler report](../../crawler/worker/reporting.py) reports both daily counts for UTC calendar days.

- **Pages fetched** counts allowed page-target fetches that return a 2xx response with a body. The fetch timestamp determines the day. A later parse or storage failure leaves the fetch count intact. Conditional `304` responses, empty bodies, and sitemap, feed, and API fetches contribute zero.
- **Documents stored** counts committed inserts and changes to stored document data. The attempt’s finalization timestamp determines the day. Unchanged sightings, provenance-only updates, filtered content, and rolled-back writes contribute zero. One feed or API fetch can store several documents.

The report uses `null` in JSON and `N/A` in text when a day has no recorded value for that metric.

## Revisits that return 304

The crawler report also shows how often conditional requests save a download. In JSON the fields are `attempts.revisits_in_window`, `revisits_not_modified` and `revisit_not_modified_percent`.

- **Revisits answered** counts attempts that got an HTTP response for a target an earlier fetch had completed. The worker records this as `revisit` in the attempt telemetry before the request.
- **HTTP 304** counts those that returned `304`. The percentage is this count over revisits answered.

Attempts recorded before `revisit` existed are left out. See [ADR-0058](../fetcher/ADR-0058-conditional-get-validators-on-the-target.md).

## Code

- [`crawler/src/crawler/worker/telemetry.py`](../../../crawler/src/crawler/worker/telemetry.py)
- [`backend/src/backend/models/crawl_monitor.py`](../../../backend/src/backend/models/crawl_monitor.py)
- [`backend/src/backend/admin_services`](../../../backend/src/backend/admin_services)

## How-it-works docs

- [`crawler/tests/test_case.md`](../../../crawler/tests/test_case.md#worker)

## Records

| ID | Type | Title | Status |
| --- | --- | --- | --- |
| [ADR-0030](../../backend/admin-api/ADR-0030-read-only-observability-plane.md) | decision | Expose read-only operational reports from backend-owned query services | accepted |
| [ADR-0055](ADR-0055-batched-cpu-checkpoints-and-terminal-attempt-summaries.md) | decision | Batch adjacent CPU checkpoints and write full attempt summaries at completion | accepted |

## Decisions to record

The identified decisions for this feature are indexed above. Record new decisions or changed trade-offs before altering their invariants.

## Rules for future changes

- Use batched CPU checkpoints. Keep received fetches and failure diagnostics in
  the attempt summary so they survive a failed finalization. Record document
  counts with the terminal write transaction.

- Separate operational write commands into a new design and permission model.
- Keep secrets server-side and report status meanings explicit.
