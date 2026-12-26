# Execution plan: unchanged pages cost no download on a revisit

This plan follows PLAN.md at the repository root. It was written after most of the code already existed, to record the finishing work on checklist item 1.1.

## Purpose / Big Picture

After this change, a revisit to an unchanged page can end in `304 Not Modified` with no body, no parsing and no document write. See it by running `tests/benchmarks/fake_web_load.py --recrawl` against a disposable database and comparing `page_body_bytes` with `recrawl.page_body_bytes`.

## Progress

- [x] (2026-12-19) Columns `etag` and `last_modified_at` on `crawl_target`, revision `8df47c1f3b7c`.
- [x] (2026-12-25) Save validators, send them on revisits, keep them on `304`.
- [x] (2026-12-25) Do not save validators after a redirect; clear them on `404` and `410`; ignore non-ASCII ETags.
- [x] (2026-12-25) Share of revisits that return `304` in the crawler report.
- [x] (2026-12-25) Tests, recrawl benchmark, ADR-0058 and project log.

## Surprises & Discoveries

- Observation: a page that returned after a `404` with its old ETag would have stayed unavailable forever.
  Evidence: `test_page_that_returns_unchanged_after_going_missing_is_available_again`.
- Observation: HTTPX encodes header text as ASCII, so a stored non-ASCII ETag would have broken every later fetch of that URL.
  Evidence: `test_unusable_validators_are_not_stored[non-ascii-etag]`.
- Observation: the benchmark's fake fetcher did not accept the new arguments, so every benchmark fetch would have failed.

## Decision Log

- Decision: store the validators on the target, and only for its own URL.
  Rationale: recorded in `docs/fetcher/ADR-0058-conditional-get-validators-on-the-target.md`.
  Date/Author: 2026-12-19 (columns), 2026-12-25 (redirect and `404` rules).
- Decision: count a revisit from a telemetry flag set at claim time.
  Rationale: the target's `last_fetched_at` is already loaded there, so the report needs no search through earlier attempts.
  Date/Author: 2026-12-25.
- Decision: keep the empty revision `88bcc7cf3f97`.
  Rationale: removing it would break a database stamped with it.
  Date/Author: 2026-12-25.

## Outcomes & Retrospective

On 400 unchanged synthetic pages the second pass returned 400 `304` responses and 0 body bytes, against 1,124,680 bytes on the Phase 0 code. The share on real sites is still to be measured.

## Context and Orientation

A crawl target (`db/models/crawler_frontier.py`) is one URL in the PostgreSQL queue. `crawler/worker/jobs/jobs.py` runs one target: it reads the row, fetches through `crawler/policy_and_politeness/policy_coordinator.py`, parses, and finalizes in `crawler/worker/jobs/utility.py`. A validator is the `ETag` or `Last-Modified` value a server uses to tell whether a page changed.

## Plan of Work

`_next_validators` in `crawler/worker/jobs/utility.py` decides which pair to store. `complete_target` in `crawler/scheduler/repository.py` writes it with the target transition. `crawler/worker/reporting.py` computes the share.

## Concrete Steps

    poetry run alembic upgrade head
    poetry run pytest tests/crawler/worker/test_postgres_pipeline.py tests/crawler/fetcher -q

## Validation and Acceptance

The tests above pass with `TEST_DATABASE_URL` and `DATABASE_URL` set to a migrated disposable database. A skip is not acceptance. Ruff is clean, Pyright reports no more than 41 errors, and the migration survives upgrade, `downgrade -1` and upgrade.

## Idempotence and Recovery

Tests remove their own rows. The benchmark replaces its `fakeweb-*` rows and disables every other source, so it needs a disposable database. To force a full fetch of a target, set its `etag` and `last_modified_at` to null.
