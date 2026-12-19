# Groundwork 0.2 — CI

December 9, 2026

Every push to `main` and every pull request now runs two GitHub Actions workflows. Status badges for both are in the README.

## What runs

[`ci.yml`](../../.github/workflows/ci.yml) has three jobs:

- **lint** installs the Poetry lockfile on Python 3.14 and runs Ruff and Pyright.
- **test** starts a PostgreSQL 17 service with a database named `drishti_ci_test`. It migrates the empty database up, one step down and up again. Then it runs `pytest tests/crawler` and `pytest tests/indexer`. `DATABASE_URL` and `TEST_DATABASE_URL` both point at that database. `test_live_pipeline.py` is skipped because it reaches the real web.
- **dependency-audit** installs the locked runtime dependencies into a fresh Poetry environment with no bundled `pip`. It runs a pinned `pip-audit` against that environment. The first audit reported a Soup Sieve vulnerability. Updating the lockfile from 3.0.3 to 4.1.4 cleared the finding.

[`secret-scanning.yml`](../../.github/workflows/secret-scanning.yml) is adapted from Developer's Eye. gitleaks scans the full history, and a second job fails if any `.env` file is tracked other than the `.env.example` and `.env.local.example` templates. The Developer's Eye check for a reporting key in `backend/.env.example` was dropped because Drishti has no such file.

## Lint and type-check choices

- **Ruff** now has a config in `pyproject.toml`. It checks only error-level rules: syntax, undefined names, and unused or misplaced imports (`E4`, `E7`, `E9`, `F`). The code's one-line style (`E701`, `E702`, `E731`) is allowed on purpose. With Ruff's wider default rule set the repo had 488 findings, mostly style.
- **Unused imports removed** in 16 files. Two unused imports stay, each with a `noqa`: `jobs.checkpoint` and `writer.delete_search_index`. Tests patch both names on those modules, so removing either breaks the tests.
- **Pyright error limit.** Pyright replaced mypy in the Poetry dev group and reports 41 existing errors across `crawler`, `indexer`, `db`, `core`, and `config`. CI fails if the total rises above 41 or the checker fails to run. Lower the limit as errors are fixed. The check compares totals, so a new error can pass if another error disappears in the same change.

## Merge protection and verification

- The active [Require CI on main ruleset](https://github.com/nishchup489-afk/drishti/rules/29151411) requires an up-to-date PR and all five GitHub Actions jobs before merge.
- [CI](https://github.com/nishchup489-afk/drishti/actions/runs/48434859606) and [Secret Scanning](https://github.com/nishchup489-afk/drishti/actions/runs/48434859619) passed on the Groundwork PR. The local migration cycle and both suites also passed with 781 tests and 37 subtests on disposable PostgreSQL 18.
