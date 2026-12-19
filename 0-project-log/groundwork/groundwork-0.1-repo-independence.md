# Groundwork 0.1 — Repo independence

December 7, 2026

Drishti runs as a standalone, general-purpose crawler and indexer with its own PostgreSQL schema and Python environment. Developer’s Eye uses Drishti to crawl and index coding-related content. The [Groundwork 0.1 checklist](../../CHECKLIST.md#01-repo-independence) is complete through the database cutover rehearsal.

## Model and migration ownership

Chose Drishti’s [`db/models/`](../../db/models/) as the home for crawler and indexer models. The move includes the crawler modules `crawl_attempt`, `crawl_host`, `crawler_frontier`, `documents`, `robot_cache`, and `source`, along with index data, vocabulary, and monitoring. Drishti also owns the [database settings](../../db/core/settings.py) and [async session factory](../../db/core/session.py) used by its workers.

| Area | Tables |
| --- | --- |
| Crawl scheduling and policy | `source`, `crawl_target`, `crawl_host`, `robots_cache` |
| Fetch results and content | `crawl_attempt`, `document` |
| Worker monitoring | `crawl_event`, `crawl_worker`, `indexer_worker` |
| Index and vocabulary | `search_index`, `search_terms`, `vocabulary_change` |

Drishti’s [Alembic baseline `0001`](../../db/migrations/versions/0001_drishti_postgresql_baseline.py) creates all 12 tables, enables `pg_trgm`, and installs the host-registration trigger. Drishti records its revision in `drishti_alembic_version`. Developer’s Eye’s shared deployment uses its existing migration chain, from `715c87a9c745` through `a7d3e9f1c2b4`, tracked in `alembic_version`. Drishti’s baseline was upgraded, downgraded, and reapplied on disposable PostgreSQL. `alembic check` found no pending schema changes.

## Standalone dependencies and setup

- Removed the Developer’s Eye `backend` path dependency from [`pyproject.toml`](../../pyproject.toml) and regenerated [`poetry.lock`](../../poetry.lock). A subsequent `poetry lock` run in a clean clone reproduced the committed lockfile byte for byte.
- Rewrote [Getting started](../../README.md#getting-started) to cover the database configuration, dependency installation, migration, source bootstrap, crawler, and indexer. The setup uses a standalone Drishti clone.

## Backend imports, monitoring, and reporting

- The inventory found 15 crawler modules and 10 indexer modules importing from Developer’s Eye at the old submodule pin, `851b0b2`. They used backend models, sessions, runtime helpers, category rules, and crawler monitoring and reporting.
- Updated Developer’s Eye’s submodule to `33306c8` and adapted its Docker build, test runner, benchmarks, and setup instructions to the standalone package layout. Installed Drishti workers and report modules loaded with backend imports blocked and found all 389 packaged seed sources.
- Drishti supplies its own crawler monitoring and reporting, indexer reporting, and worker heartbeats. Developer’s Eye’s dashboard keeps its backend-local HTTP report builders and reads the shared tables. Its indexer loads product-specific categories through `INDEXER_CATEGORIZER=backend.search.categories:categorize`.

## Clean-clone verification

Cloned `33306c8` from GitHub into a fresh directory, installed 38 locked dependencies with Poetry, and confirmed that the Developer’s Eye backend package was absent. Applied revision `0001` to disposable PostgreSQL and ran the crawler and indexer test suites. **735 tests and 37 subtests passed.** One Developer’s Eye API test was skipped because the standalone environment lacks FastAPI.

Ran the normal crawler and indexer commands against a separate disposable database. A one-page crawl of [The Python Tutorial](https://docs.python.org/3/tutorial/) returned HTTP 200, stored one document with 6,165 characters, and created an index entry with 432 searchable terms. The smoke source disabled sitemap discovery and link traversal.

## Developer’s Eye database handoff

- **Reads.** Developer’s Eye uses a read-only pool for search, suggestions, BM25 corpus refresh, and dashboards. Its application connection handles product-owned writes such as search telemetry and relevance judging.
- **Drishti writes.** The crawler, indexer, and maintenance paths use Drishti’s writer connection for crawl and index data, event retention, category repair, and source caps. The roles use the same logical database, which lets dashboard queries read corpus and application data together.
- **Rehearsal.** Restored a disposable copy of the local Developer’s Eye database containing 152,708 documents. Fifteen search and dashboard endpoints passed. Both API roles were denied writes to `document`, `search_index`, and `crawl_event`. Relevance save and candidate capture succeeded, and Drishti’s writer verified crawl and index writes, event retention, category repair, and source caps. The backend test runs passed 464 tests.

Production still uses its existing connections. The local Compose configuration passed validation, and the full container build remains unverified because the Docker daemon was unavailable. The rollout and rollback steps and role grants are recorded in Developer’s Eye’s `deploy/database-cutover.md`.
