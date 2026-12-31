# Tech stack: Drishti

True for every feature. What the current feature uses is in [techstack.md](../techstack.md). The exact versions are in [pyproject.toml](../pyproject.toml).

| Part | We use |
| --- | --- |
| Language | Python 3.14, Poetry |
| Database | PostgreSQL (18 locally, 17 in CI), SQLAlchemy async, asyncpg, Alembic |
| Download | HTTPX, async |
| Parsing | Beautiful Soup, lxml, defusedxml |
| Originals | WARC files on the local disk, FastWARC |
| Checked data | Pydantic |
| Commands and screens | Typer, Rich, Textual |
| Tests | pytest, pytest-asyncio |
| Checks | Ruff, Pyright, pip-audit, gitleaks |

## Packages

| Package | Job |
| --- | --- |
| `crawler` | Choose, download, parse and save pages. All `drishti` commands |
| `indexer` | Build the search index and fill the `change` table |
| `db` | Tables and migrations |
| `config` | Settings and the list of sites |
| `core` | Small shared helpers |

## Rules

- PostgreSQL is also the queue. No Redis, Kafka or other service.
- Every new table or column needs an Alembic migration that goes up and down.
- Use what is here first. A new dependency needs a reason in an ADR, and `pip-audit` has to pass.
- Change dependencies with Poetry, never by hand in `poetry.lock`.
