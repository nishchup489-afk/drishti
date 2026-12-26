# Groundwork 0.5 — Crawl priority

December 7, 2026

Discovered URLs now get a real crawl priority, and every repeat discovery of an already-queued URL raises it. Before this, `calculate_priority()` existed in [`crawler/scheduler/priority.py`](../../crawler/scheduler/priority.py) but nothing called it. Every discovered target was stored at the column default of 0, so within a host the claim fell back to BFS depth alone.

## Priority on discovery

[`_create_discovered_targets()`](../../crawler/worker/jobs/utility.py) calls `calculate_priority()` for every link it keeps: sitemap 90, API 85, reference paths 80, guide paths 70, RSS 60, other pages 50. A discovered link is never ranked as a seed (100). Pages listed in a sitemap still restart at depth 0, but they are ranked by their path, so a 10,000-page sitemap cannot flood the frontier at seed priority. A link that `calculate_priority()` rejects, for example one with credentials in the URL, is skipped like any other invalid link.

## Inlink boost

[`enqueue_targets()`](../../crawler/frontier/repository.py) changed from `ON CONFLICT DO NOTHING` to an upsert that adds `INLINK_PRIORITY_BOOST` (1) to an existing row's priority. Each extra link to a queued URL then lifts it a little, a cheap version of Nutch's OPIC. Path classes are 10 apart, so ten extra inlinks move a page up one class.

- **Still one statement.** The boost lives in the `ON CONFLICT ... DO UPDATE` of the batch insert, so a batch of up to 500 links costs one round trip, the same as before.
- **Only priority changes.** `state`, `next_fetch_at`, `lease_until`, `failure_count` and `depth` are not in the `SET`, so a boost can never re-queue a target or reset its schedule.
- **Only queued rows are boosted.** The conflict update has `WHERE state = 'queued'`, so leased, blocked and disabled targets are left alone.
- **No self-boost.** The update also requires `id IS DISTINCT FROM excluded.discovered_from_id`, so a page linking to itself does not raise its own priority.
- **Known URLs reach the upsert.** Before, URLs already in the frontier were dropped before the insert. Now they go through it to be boosted, even when the source has reached `max_pages`, and they do not use up the budget. New URLs are still capped by what is left.
- **Insert count unchanged in meaning.** `RETURNING xmax = 0` separates inserted rows from boosted ones, so `links_enqueued` and `enqueue_target()` still count only new targets.

## Claim order

The claim already ordered a host's due targets by `priority DESC, depth, next_fetch_at, id` ([`crawler/scheduler/repository.py`](../../crawler/scheduler/repository.py)), so it did not change. Depth now only breaks ties between equal priorities. Hosts are still chosen by `next_allowed_at`, for politeness and fairness, not by the priority of their targets.

## Concurrent-claims test scoped to its own sources

`test_parallel_workers_drain_without_duplicates_or_idle_claims[1-60]` and `[6-10]` in [`test_concurrent_claims.py`](../../tests/crawler/scheduler/test_concurrent_claims.py) were timing out at 60 seconds against the shared test database. Their `drain()` helper decides whether work is left with a query on `state = 'queued' AND next_fetch_at <= now()` and no source filter. The test pauses every other source, so due rows that belong to those sources can never be claimed, but they still counted as work left, and the workers looped until the timeout. The check now only counts the test's own sources. The scheduler tests went from 2 failures after 2 minutes to 10 passing in 2.3 seconds.

## Tests

- [`tests/crawler/frontier/test_crawl_priority.py`](../../tests/crawler/frontier/test_crawl_priority.py). Offline: the priority each kind of discovered link gets, sitemap pages ranked by path, the compiled upsert SQL, and known URLs reaching the upsert when the source is full. Database: a discovered URL is stored at priority 80, a repeat discovery adds k each time and changes nothing else, leased, blocked and disabled rows are not boosted, and self-links do not boost.
- [`tests/crawler/scheduler/test_claim_priority.py`](../../tests/crawler/scheduler/test_claim_priority.py). Database: a deep high-priority target is claimed before a shallow low-priority one, depth only breaks ties, and an inlink boost moves a target ahead in the claim order.
- Two offline tests in [`test_scope.py`](../../tests/crawler/frontier/test_scope.py) were updated: they asserted that known URLs never reach the insert.

The database tests skip without `TEST_DATABASE_URL`. With it set, all of them ran and passed. Most of this change landed in `aa582ea` together with Groundwork 0.1. The test fix, one test assertion and this record came after.

## Open questions

- Discovery runs again on every recrawl, so the boost counts discovery events, not distinct linking pages. A page in a site-wide menu gains 1 each time any page is recrawled.
- The boost has no cap, so such a page can rise past seed priority. A ceiling, or boosting only on a URL's first discovery from each parent, would bound it.
