# Execution plans

This file is how an agent writes and carries out an execution plan in this repository. An execution plan is one change: a design a novice can implement from the plan file alone. The product roadmap is `CHECKLIST.md`. Standing rules for code, tests, and review are in `AGENTS.md`. There is no `.agent/PLANS.md`.

Drishti is a polite web crawler. It stores URLs in PostgreSQL, fetches them over HTTP, parses the responses, and writes documents. A second process builds search rows. The packages are `config`, `core`, `crawler`, `db`, and `indexer`. Python is 3.14. Commands run from the repository root through Poetry.

## How to use one

Write the plan before editing code for a change that crosses packages, adds a table, or changes what a crawl stores. Start from the skeleton at the bottom and fill it from the current tree. Read the modules you name. Do not copy paths from `tests/README.md`; that generated list still points at `crawler/src` and `backend/`, which are not in this checkout.

Carry the plan out in milestone order. Do not stop to ask what the next milestone is. Ask only when the plan leaves a choice open, or when the next step would crawl a real site, run Alembic against the crawl database, or create a git commit. Update `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` at every stop. A later reader should be able to resume from the plan file and the tree, with no memory of the earlier session.

A plan is one pull request's worth of work. Cosmetic edits stay out of it. Do not commit unless the person who asked for the work said to commit.

## Requirements

The plan is self-contained. It holds the terms, file paths, commands, and expected output a newcomer needs. Repeat any assumption. If it depends on another checked-in plan, name that file from the repository root and still restate the parts this work uses.

The plan stays current. When a discovery changes the design, edit the plan in the same work as the code. Each revision still stands on its own.

The plan produces behavior someone can observe. A new column, function, or setting is not done until a test or a command shows the new behavior.

Define any term that is not ordinary English the first time you use it, including how it shows up in this tree. A frontier is the PostgreSQL queue of URLs waiting to be fetched (`db/models/crawler_frontier.py`, `crawler/scheduler/repository.py`). A lease is the time window during which one worker owns one queued URL. A record is a frozen object in `crawler/records.py` passed from fetch to parse to write.

Open with what a person can do after the change that they could not do before, and the command that shows it. Then name the edits and the exact commands. The agent can list, read, search, and run tests. It does not remember earlier milestones. Do not send the reader to a blog. Restate the rule the milestone depends on, and name the checked-in ADR under `docs/` when one already records it.

## Formatting

Write the plan as a Markdown file. Use `#` and `##` headings. Prefer sentences. Use a checkbox list only in `Progress`. Keep tables out unless a short mapping is clearer than a paragraph.

Show commands, transcripts, and code as indented blocks, not as fenced code blocks nested inside a fence. When the plan file contains only the plan, do not wrap the whole file in a fence.

## Milestones

A milestone is a short story: what will exist at the end that does not exist now, the work, the command, and the behavior that proves it. Each milestone can be checked on its own and moves the plan's purpose forward. `Progress` is the granular list. Milestones are the narrative. Keep both.

A prototype milestone is fine when a library or a storage layout is unproven. Label it as a prototype, say how to run it, and say what result keeps it or deletes it. Prefer adding the new path beside the old one, with tests on both, before removing the old path.

## Living sections

These four sections are required:

- `Progress` records every stop. Split a half-finished step into what is done and what remains. Timestamp entries (`2026-12-24 04:00Z`).
- `Surprises & Discoveries` records behavior you did not expect, with a short transcript or test name as evidence.
- `Decision Log` records each choice in the form `Decision`, `Rationale`, and `Date/Author`. When the choice changes an invariant another change must keep, also add an ADR from `0-project-log/_templates/decision.md` and copy its "Rules for future changes" into that area's `overview.md`. Refresh `0-project-log/index.md` with `python scripts/update_project_log_index.py`. Do not hand-edit the index.
- `Outcomes & Retrospective` says what the milestone achieved, what is left, and what the next person should not repeat.

When you revise the plan, update every section the change touches, and add a note at the bottom saying what changed and why.

## Repository rules the plan must repeat

`AGENTS.md` is the full list. The plan still has to state the parts it relies on.

Build the smallest change a real crawl needs. Do not add settings, modes, or plugin hooks for later. The plugin classes and the crawl-definition YAML in `README.md` are proposals, not code.

New private modules, functions, constants, and attributes start with `_`. Log with percent formatting, not f-strings. Comments explain what a line does and why. Stages pass frozen records and do not write the frontier from a parser.

Keep HTTP calls outside the database transaction that owns the lease. Retry PostgreSQL deadlock `40P01` only around that whole transaction, and do not fetch the page again as part of the retry. The crawler sends `DevelopersEyeBot` (`config/crawler.py`), obeys robots.txt, backs off on 429 and 5xx, and refuses private addresses. A plan must not add fingerprint spoofing, CAPTCHA solving, residential proxies, or logged-in crawling.

Schema changes are Alembic revisions in `db/migrations`. Import the new model from `db/models`. The version table is `drishti_alembic_version`. Migrations ignore tables that are not in Drishti's metadata. Add a dependency with Poetry. Do not edit `poetry.lock` by hand.

Tests use `example.com` or another `.example` name, including URLs that are never fetched. Cover every new line, including errors. Use `pytest.mark.parametrize` for separate inputs. Offline tests use literal bytes and stand-ins for the network and the database. A database test skips when `TEST_DATABASE_URL` is unset and fails when the URL is not `postgresql+asyncpg` or the database name lacks `test`. Set `DATABASE_URL` to that same disposable database. `tests/conftest.py` loads `TEST_*` values from `config/.env.local`; a variable already set in the shell wins. A skipped database test is not acceptance.

Do not point `TEST_DATABASE_URL` or Alembic at the database the crawler is filling. Do not run `tests/crawler/worker/test_live_pipeline.py` unless the plan says to fetch a real host.

Before the plan is done, run `poetry run ruff check .` and `poetry run pyright crawler indexer db core config`. CI allows 41 existing Pyright errors. The plan fails if the count goes up. Do not raise the baseline in `.github/workflows/ci.yml`. Run the tests the plan names. CI runs `poetry run pytest -q -ra tests/crawler --ignore=tests/crawler/worker/test_live_pipeline.py` and `poetry run pytest -q -ra tests/indexer`. A migration also runs `poetry run alembic upgrade head`, `poetry run alembic downgrade -1`, and `poetry run alembic upgrade head` on the disposable database. On PowerShell, set a URL for one session with `$env:TEST_DATABASE_URL = "postgresql+asyncpg://postgres@127.0.0.1:5432/drishti_test"`.

Ruff selects `E4`, `E7`, `E9`, and `F`, and ignores `E701`, `E702`, `E731`, and `E741`. Do not reformat a file to satisfy other rules.

## Concrete commands

Run these from the repository root. `poetry run pytest` already uses `asyncio_mode = auto` and `--import-mode=importlib`.

Check one file:

    poetry run pytest tests/crawler/fetcher/test_conditional.py -q

The new test fails before the edit and passes after. Output that counts as success ends in `passed`. A line that says `skipped` because `TEST_DATABASE_URL` is unset does not.

Check a database test after migrating the disposable database named in that URL:

    poetry run alembic upgrade head
    poetry run pytest tests/crawler/worker/test_postgres_pipeline.py -q

`alembic upgrade head` is safe to repeat. `downgrade -1` is only safe on the disposable database. If a migration fails halfway, fix the revision and run `upgrade head` again. Do not stamp over a failure to hide it.

Lint and types:

    poetry run ruff check .
    poetry run pyright crawler indexer db core config

Pyright prints a summary count. Compare it with 41. More than 41 is a failure.

## Idempotence

Steps should be safe to run twice. Tests that write rows must use the disposable database and clean up or roll back. Do not leave workers running, and do not commit `config/.env`, `config/.env.local`, or files under `logs/`.

## Skeleton

    # <What the change lets someone do>

    This plan follows PLAN.md at the repository root. It is a living document. Keep Progress, Surprises & Discoveries, Decision Log, and Outcomes & Retrospective current.

    ## Purpose / Big Picture

    After this change, <who> can <observable behavior>. See it by running <command> from the repository root and observing <output>.

    ## Progress

    - [x] (2026-12-24 04:00Z) Example completed step.
    - [ ] Example remaining step.
    - [ ] Example partial step (done: X; remaining: Y).

    ## Surprises & Discoveries

    - Observation: …
      Evidence: …

    ## Decision Log

    - Decision: …
      Rationale: …
      Date/Author: …

    ## Outcomes & Retrospective

    What this milestone achieved, what is left, and what the next change should not repeat.

    ## Context and Orientation

    Explain the current behavior as if the reader has never seen the tree. Name files by repository-relative path. Define frontier, lease, or any other term you use. Do not say "as in the last plan."

    ## Plan of Work

    In prose, name each file and function to edit and what that edit does. Keep the change small.

    ## Concrete Steps

    Working directory: repository root.

        poetry run pytest tests/crawler/fetcher/test_conditional.py -q

    Show a short expected transcript. Update this section when a command changes.

    ## Validation and Acceptance

    State the behavior: given <input>, the command or test produces <output>. Name the test that fails before the change and passes after. If rows are written, name the disposable database and say that a skip is not acceptance. Include ruff, pyright, and, for a migration, upgrade / downgrade -1 / upgrade.

    ## Idempotence and Recovery

    Say which commands are safe to repeat. For a migration, say how to retry on the disposable database only.

    ## Artifacts and Notes

    Put the shortest transcript or diff that proves the behavior. Indent it.

    ## Interfaces and Dependencies

    Name the modules and signatures that must exist when the milestone is done. For example, in crawler/fetcher/fetch.py:

        async def fetch(self, request: FetchRequest) -> FetchRecord: ...

    Say why this module owns that behavior. Stages still pass frozen records and do not write the frontier from a parser.

A novice should be able to read the plan from top to bottom and produce the observable result. When you change the plan, update the living sections and add a note at the bottom describing the change and why.
