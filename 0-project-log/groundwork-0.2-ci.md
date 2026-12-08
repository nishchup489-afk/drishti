# Groundwork 0.2 — CI

December 7, 2026

Every push to `main` and every pull request now runs two GitHub Actions workflows. Status badges for both are in the README.

## What runs

[`ci.yml`](../.github/workflows/ci.yml) has two jobs:

- **lint** installs the Poetry lockfile on Python 3.14 and runs `ruff check .` and mypy.
- **test** starts a PostgreSQL 17 service with a database named `drishti_ci_test`. It migrates the empty database up, one step down and up again. Then it runs `pytest tests/crawler` and `pytest tests/indexer`. `DATABASE_URL` and `TEST_DATABASE_URL` both point at that database. `test_live_pipeline.py` is skipped because it reaches the real web.

[`secret-scanning.yml`](../.github/workflows/secret-scanning.yml) is adapted from Developer's Eye. gitleaks scans the full history, and a second job fails if any `.env` file is tracked other than the `.env.example` and `.env.local.example` templates. The Developer's Eye check for a reporting key in `backend/.env.example` was dropped because Drishti has no such file.

## Lint and type-check choices

- **Ruff** now has a config in `pyproject.toml`. It checks only error-level rules: syntax, undefined names, and unused or misplaced imports (`E4`, `E7`, `E9`, `F`). The code's one-line style (`E701`, `E702`, `E731`) is allowed on purpose. With Ruff's wider default rule set the repo had 488 findings, mostly style.
- **Unused imports removed** in 16 files. Two unused imports stay, each with a `noqa`: `jobs.checkpoint` and `writer.delete_search_index`. Tests patch both names on those modules, so removing either breaks the tests.
- **Mypy as a ratchet.** mypy reports 79 existing errors in 21 files, mostly missing annotations and `Optional` access. One example is `build_job_handler`, whose declared handler type omits the `politeness_manager` keyword. CI allows up to 79 errors and fails on the 80th. Fixing them lowers the number in `ci.yml`. Blocking on zero errors now would have meant a large retyping change unrelated to CI.
- `ruff` and `mypy` were added to the Poetry dev group.

## Not done

- **Required before merge.** Only a branch-protection rule on `main` can make the checks required, and that is a repository setting, not a file. Until it is set, failures show on the pull request but do not block the merge. Set it under Settings → Rules, or with `gh api`, once the first run is green.
- **First run on GitHub.** The workflows were written, and Ruff, mypy (79 errors) and the full suite (781 passed) were run locally. Whether the hosted jobs pass shows only after this push.
