# Working on Drishti

This file adds what agents tend to get wrong. Drishti is a polite, history-aware crawler: PostgreSQL frontier, async HTTP fetch, parsers, and a separate indexer. Python 3.14, Poetry, Alembic. Packages are `config`, `core`, `crawler`, `db`, and `indexer`. There is no `crawler/src`, `backend/`, or `tox.ini`.

## Before you finish

- Run `poetry run ruff check .` and `poetry run pyright crawler indexer db core config`. CI allows 41 existing Pyright errors and fails the job when the count rises. Fix errors your change adds. Do not raise the baseline in `.github/workflows/ci.yml`.
- Run the tests you touched: `poetry run pytest tests/crawler/worker/test_foo.py -q`. `asyncio_mode` is `auto`, and `addopts` sets `--import-mode=importlib` because test files share basenames.
- Persistence tests need `TEST_DATABASE_URL` and `DATABASE_URL` pointed at the same migrated database. The driver is `postgresql+asyncpg` and the database name must contain `test`. `tests/conftest.py` loads `TEST_*` keys from `config/.env.local`; a variable already set in the shell wins. A skipped database test is not a pass. Never point these variables at the crawl database.
- A migration also needs `poetry run alembic upgrade head`, `poetry run alembic downgrade -1`, and `poetry run alembic upgrade head` on that disposable database. The version table is `drishti_alembic_version`.
- CI runs `tests/crawler` except `tests/crawler/worker/test_live_pipeline.py`, then `tests/indexer`. Do not add a live-web test to the default suite. Dependency changes also have to pass `pip-audit` on the main group.
- Review your own diff. Remove unused parameters, dead code, leftover debugging, and comments that restate the code.

## Code

- Make the smallest change that solves the issue. A feature lands when a real crawl job needs it. Do not add settings, modes, parameters, or plugin hooks for needs nobody has yet.
- Prefix new modules, functions, constants, and attributes with `_` unless callers must use the name. Do not re-export private APIs.
- Ruff selects `E4`, `E7`, `E9`, and `F`, and ignores `E701`, `E702`, `E731`, and `E741`. Compact one-line `if`, `for`, and `lambda` bodies are intentional. Do not reformat a file to satisfy rules CI does not run.
- Write comments for a reader who has never seen the code. Explain what the lines do and why. Most lines need no comment.
- A module may open with a one-line docstring. Document classes and functions that callers use. Describe parameters in prose. No `:param:` lists.
- Log with lazy percent formatting: `logger.warning("Database deadlock, retry %d/%d in %.2fs", attempt, max_attempts, delay)`. Do not log secrets, cookies, or full response bodies.
- Use `assert` for invariants and `if` for conditions that can actually happen. Make new boolean parameters keyword-only.
- Stages pass frozen records from `crawler/records.py`. Parsers and processors do not write the frontier.
- Keep network I/O outside the lease transaction. Finalize in the replayable transaction. Retry PostgreSQL deadlock `40P01` only around that whole transaction, and do not repeat the fetch.
- The crawler identifies itself as `DevelopersEyeBot` (`config/crawler.py`). It obeys robots.txt, backs off on 429 and 5xx, and refuses private and internal addresses. Do not add fingerprint spoofing, CAPTCHA solving, residential proxies, or logged-in crawling. When a site blocks a fetch, record the block and back off.
- New tables and columns go through Alembic in `db/migrations`. Import the model from `db/models` so metadata includes it. Migrations skip tables that are not in Drishti's metadata, because a shared database may hold another app's tables.
- Runtime settings live in `config/`. Presets live in `RUN_MODES` in `config/crawler.py`. Shell environment variables override `config/.env`. Do not commit `config/.env`, `config/.env.local`, or anything under `logs/`.
- Change dependencies with Poetry. Do not edit `poetry.lock` by hand.

## Tests

- Cover every line you add, including error branches. Where a branch cannot be exercised, mark it `# pragma: no cover`.
- Test through public APIs. If behavior is only reachable through a private function, reconsider whether it needs its own test.
- Use `pytest.mark.parametrize` instead of looping over inputs inside one test, so that one bad input fails on its own.
- Offline tests use literal HTML, XML, or JSON and test doubles for network and persistence. Worker tests may still run the real parser and processor.
- Use `example.com` or any `.example` domain, never a real one, even in URLs that are never fetched.
- A database test skips when `TEST_DATABASE_URL` is unset and fails when the DSN is not `postgresql+asyncpg` or the database name lacks `test`.
- `tests/crawler/worker/test_live_pipeline.py` fetches a real host and rolls the session back. Run it only when someone asked for a live check. Its docstring still mentions a backend package this repo does not have.

## Documentation

- Decisions, incidents, and experiments are Markdown under `docs/<area>/`: `overview.md`, `ADR-NNNN-*.md`, `INC-NNNN-*.md`, `EXP-NNNN-*.md`. Start from `0-project-log/_templates/`. Copy new "Rules for future changes" into that area's `overview.md`.
- Do not hand-edit `0-project-log/index.md`. Refresh it with `python scripts/update_project_log_index.py`.
- Do not add a changelog. Release notes are not kept in this tree.
- Say what something is. Link to the overview or ADR that already holds the detail.
- The generated nav in `tests/README.md` still links to Developer's Eye paths such as `crawler/src/crawler` and `backend/`. Those paths are not this checkout. Link the packages above.
- README sections marked as drafts, including the plugin protocols and the crawl-definition YAML, are not implemented APIs. Do not code or document them as if they were.

## Git and GitHub

- The default branch is `main`. One change per pull request. Keep cosmetic changes out of functional commits.
- Open an issue that says what you want to change, then a focused pull request with tests. Explain why in the pull request. The diff already shows the files.
- A commit message is a title. Add a body only when the why does not fit in it.
- When a review asks for changes, update the existing pull request instead of opening a new one.

# ExecPlans

When writing a change that crosses packages, adds a table, or changes what a crawl stores, write an execution plan as described in `PLAN.md` and keep that file current while you implement it.