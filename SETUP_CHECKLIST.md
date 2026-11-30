# Setup checklist

Standalone Drishti repo (2.0 work starts from the 1.0 code). Verified on 2026-11-29,
Windows 11, Python 3.14.4, Poetry 2.3.4.

## Setup

- [x] Repo layout matches `pyproject.toml`: `crawler/` and `indexer/` sit at the root (not `src/`)
- [x] `backend` path dependency points at `../developers-eye/backend`
      (clone `developers-eye` next to this repo; the crawler still imports its models and DB session)
- [x] `poetry lock` regenerated and `poetry install` succeeds
- [x] Root `.gitignore` keeps `.env`, `.env.local`, `.venv/`, caches and logs out of git
- [x] `.env.example` (runtime: `DATABASE_URL`, `CRAWLER_LOG_TO_FILE`, `BENCH_DATABASE_URL`)
- [x] `.env.local.example` (tests: `TEST_DATABASE_URL`)
- [x] Local `.env` / `.env.local` created from the examples (git-ignored)
- [ ] Fill real values into `.env.local` (`TEST_DATABASE_URL`) and `DATABASE_URL`

## Verification (v1)

- [x] Imports: `crawler.main`, `indexer.service`, `backend`
- [x] `python -m compileall crawler indexer`
- [x] CLIs start: `crawler.main --help`, `crawler.worker.runner --help`, `indexer.worker.runner --help`
- [x] Offline test suite: **670 passed, 57 skipped**, 37 subtests passed
- [x] Standalone DNS policy runner: **73 / 73 passed**
- [ ] PostgreSQL tests: 9 writer tests fail and 57 tests skip until `TEST_DATABASE_URL` is set
      (`tests/crawler/writer/test_database_writer.py`, pipeline/indexer DB cases)
- [ ] Migrate the test DB: `alembic -c ../developers-eye/backend/alembic.ini upgrade head` with `DATABASE_URL` = test DB
- [ ] Live crawl smoke run against a real DB: `crawler.main bootstrap`, then `crawler.worker.runner --once`

## Commands

```powershell
poetry install
poetry run pytest tests -q
poetry run python tests/crawler/policy_and_politeness/test_dns_policy.py
```

## Next

The 2.0 build plan, phase by phase, is in [CHECKLIST.md](CHECKLIST.md).
