# Tech stack: 1.6 Adaptive recrawl

The current feature. The stack of Drishti is in [universal/techstack.md](universal/techstack.md), and the whole plan is in [universal/1.6_plan.md](universal/1.6_plan.md).

**New dependencies: none.**

## What is there already

| Part | Where | What it gives us |
| --- | --- | --- |
| Next visit | `next_fetch_at` in `db/models/crawler_frontier.py` | The time at which an address is due |
| Fixed interval | `crawl_interval_seconds` in `db/models/source.py` | One value for each site |
| Place to change | `crawler/scheduler/repository.py` | Sets the next visit after a successful one |
| Real changes | `change` table, `db/models/version_change.py` | `real`, `small`, `parser` or `unsure` for each new version, with its address |
| Who fills it | `crawler/change_recorder.py`, run by the indexer | New rows a few seconds after the crawl |
| Visits | `crawl_attempt` | Every check, also those without a change |
| Test world | `tests/benchmarks/bench_freshness.py` | Fake sites with known change rates and simulated days |

## Likely to be new

- Four columns in `crawl_target` for each page: its interval, checks, real changes and the date of the last one. One column in `change` for the place of a change. Both with a migration.
- The function that computes the interval, with the step rule and the estimate. It gets plain values and returns seconds, so that the simulation and the crawler use the same code.
- Reading `lastmod` in `crawler/parser/sitemap.py`. Today only the addresses are read.
- A simulation in `tests/benchmarks/`.

## Limits

- Saving a page must not get slower, and no comparison of texts belongs there.
- The next visit is still set in the transaction that ends the lease.
- Retries after an error keep their own rule.
