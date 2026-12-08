# Drishti Crawler Modes — Recommended Settings

- [ ]

*Dec 7, 2026 · @nish*

Use balanced for normal crawls and the 10M/week run. The other six modes cover a weak machine, rate-limited sites, slow sites, one-site crawls, big machines and debugging. Explicit flags always override a mode's values.

## Pick a mode

| Mode | Use it when | Expected pages/s | Basis |
| --- | --- | --- | --- |
| balanced | Default. 4+ cores, 8 GB+, hundreds of hosts | 35–45 total | Measured |
| low-end | 2 cores, 4 GB, laptop or small VM | 12–19 | Estimated from measured curves |
| polite | Sites return 429, 403 or challenge pages | About busy hosts ÷ 5.7 | Estimated from measured curves |
| slow-sites | Typical response takes 1–2 s | About 23 per 40 slots at 1.5 s | Measured at concurrency 40 |
| focused | One large site or a handful of hosts | About 0.38 per host | Measured (host limit) |
| max | 8+ cores and 300+ busy hosts | About 19 per worker on real pages | Estimated from measured curves |
| dev | Debugging, reading logs, tests | About 3 | Measured (current defaults) |

"Expected" assumes real pages (about 50 KB with about 50 links). Estimated rows need a 1-hour check before you trust them.

## Mode settings

Every mode keeps --lease-seconds 300 and --job-timeout-seconds 240, and runs with --forever except in tests. "Workers" is the number of runner processes you start, not a runner flag.

| Mode | Workers | --concurrency | --batch-size | --min-interval-seconds | --poll-seconds | DB_POOL_SIZE | DB_MAX_OVERFLOW |
| --- | --- | --- | --- | --- | --- | --- | --- |
| balanced | 2 | 40 | 20 | 2 | 1.0 | 5 | 5 |
| low-end | 1 | 20 | 10 | 2 | 1.0 | 3 | 2 |
| polite | 1–2 | 30 | 10 | 5 | 0.5 | 5 | 5 |
| slow-sites | 2 | 60 | 30 | 2 | 1.0 | 5 | 5 |
| focused | 1 | number of hosts | min(5, hosts) | 2, or the site's Crawl-delay | 0.5 | 2 | 2 |
| max | cores − 2 | 40 | 20 | 2 | 1.0 | 5 | 5 |
| dev | 1 | 2 | 5 | 2 | 1.0 | 2 | 2 |

balanced, one worker's command (start it twice):

```bash
DB_POOL_SIZE=5 DB_MAX_OVERFLOW=5 \
python -m crawler.worker.runner --forever \
  --concurrency 40 --batch-size 20 --poll-seconds 1.0 \
  --min-interval-seconds 2 --lease-seconds 300 --job-timeout-seconds 240
```

## Notes per mode

- balanced: measured 45 pages/s with 2 workers on 2 cores with realistic pages, about 2.7× the 16.5 pages/s that 10M/week needs. Needs about 70+ hosts with queued pages at all times; 150+ is safer.
- low-end: also set Postgres shared_buffers to 512 MB–1 GB. About 15 pages/s on real pages is about 9M a week, so use it for short tests, not the 7-day run.
- polite: more concurrency does not help here; more hosts do. 100 hosts at a 5 s gap gave 17.7 pages/s even at concurrency 80. Put repeat offenders in HOST_MIN_INTERVAL_SECONDS (politeness_policy.py) at 10 s. Retry-After and the 60 s backoff already apply automatically.
- slow-sites: pages/s ≈ concurrency ÷ (latency + 0.15 s). At 1.5 s latency, 40 slots measured 23 pages/s, so 60 slots should reach about 35.
- focused: one host gives at most one page per gap + fetch time, about 0.38 pages/s or 33k pages a day at a 2 s gap. Slots beyond the host count sit idle. Never go below the site's robots.txt Crawl-delay.
- max: Postgres max_connections must be at least workers × 10 + 20. Below about 300 busy hosts, the extra workers wait on politeness instead of crawling.
- dev: these are today's CLI defaults. Low speed makes logs readable.

## Setting reference

Concurrency, host count and the politeness gap decide throughput. Most other settings are about recovery, not speed.

| Setting | Where | What it does | Safe range | Measured effect on speed |
| --- | --- | --- | --- | --- |
| concurrency | RunnerConfig, --concurrency | Jobs one worker runs at once | 2–60 | Biggest lever: 3.2 → 40 pages/s from 2 to 40; flat above 40 (one CPU core full) |
| batch_size | RunnerConfig, --batch-size | Most jobs claimed per runner loop; actual claim is min(free slots, batch) | 5 to concurrency | 1 caps a worker at 4.7 pages/s. 5, 20 and 40 all gave 37–40 |
| min_interval_seconds | --min-interval-seconds, HOST_MIN_INTERVAL_SECONDS | Gap after each request to the same host | 2–10; never below Crawl-delay | 100 hosts: 39 pages/s at 1 s, 17.7 at 5 s |
| Workers (processes) | How many runners you start | Each process uses one core for parsing | 1 to cores − 1 | 40 → 56 pages/s from 1 to 2; 3 gave 53 on 2 cores |
| DB_POOL_SIZE + DB_MAX_OVERFLOW | Environment, read in db/core/settings.py | Postgres connections per worker; each page needs about 7–8 commits | 2+2 to 5+5 | 1+0: 28, 2+2: 39, 5+5: 42, 10+10: 43 pages/s |
| poll_seconds | RunnerConfig, --poll-seconds | Longest wait before trying to claim again; the loop also wakes when any job finishes | 0.2–1.0 | None when busy (0.2 and 1.0 equal). Probably helps host-limited runs at 0.5 (not measured) |
| lease_seconds | RunnerConfig, --lease-seconds | How long a claimed URL stays reserved; the reaper requeues it after expiry | 120–600 | None. Too short throws away finished work |
| job_timeout_seconds | RunnerConfig, --job-timeout-seconds | Deadline for one job; frees a hung slot | 60 to lease − 15 | None normally |
| source_id | RunnerConfig, --source-id | Only claim targets from one source | None for real runs | Lowers speed to that source's host limit |
| forever | RunnerConfig, --forever | Keep claiming; otherwise run one claim and exit | True for crawls | False stops after one batch |

Fixed in code (not flags today): max_concurrent_per_host = 1 (runner.py), HOST_HOLD_SECONDS = 60 and MAX_WAIT_SECONDS = 30 (politeness), DEFAULT_TIMEOUT_SECONDS = 15 and DEFAULT_MAX_BODY_BYTES = 2 MB (policy coordinator), MIN_CLAIM_GAP_SECONDS = 0.05 and REAP_INTERVAL_SECONDS = 30 (runner).

## Custom configs and the mode command

A custom config should start from a mode and override only what differs. These formulas and rules keep a custom setup from silently running slow.

### Sizing formulas (job time ≈ fetch latency + 0.15 s of database work)

- Pages/s is the smallest of three limits:
  - slots: workers × concurrency ÷ job time
  - hosts: busy hosts ÷ (gap + job time)
  - CPU: about 19 pages/s per worker on real pages (about 40 on tiny pages)
- Concurrency per worker: target pages/s per worker × job time × 1.5
- Batch size: about concurrency ÷ 2, never below 5; with few hosts and several workers, about hosts ÷ workers
- Workers: cores − 1 (leave a core for Postgres), and no more than target pages/s ÷ 15
- Busy hosts needed: target pages/s × (gap + job time); seed about twice that, since sites run out of pages unevenly
- Postgres connections: workers × (pool + overflow) + indexer + 10 must stay under max_connections (default 100)

### Rules the command should enforce or warn on

- Error: job_timeout_seconds > lease_seconds - 15 (already checked in RunnerConfig)
- Error: min_interval_seconds below a host's robots.txt Crawl-delay
- Warn: batch_size < 5 (caps a worker at about 5 pages/s)
- Warn: batch_size > concurrency (has no effect; the claim is capped at free slots)
- Warn: concurrency above the number of hosts in scope (idle slots)
- Warn: total connections above Postgres max_connections
- Warn: source_id set with --forever on a large run (one source = one host's speed)

Precedence: explicit flag > mode value > RunnerConfig default. Print the final resolved values at startup and save them with the run's report, so every benchmark records exactly what ran.

Watch out: the database pool is read when the module is imported. db/core/session.py builds the engine from environment variables at import time, so a mode set inside RunnerConfig cannot change DB_POOL_SIZE. Either set the environment variables before importing db.core.session, or create the engine lazily when the worker starts.

How the command handles it: a run that needs more than one worker or a different pool starts one child runner per worker with DB_POOL_SIZE and DB_MAX_OVERFLOW set, and the parent only supervises. On Windows, Ctrl+C reaches every process in the console, so a normal stop is clean, but SIGTERM forwarding uses terminate(), which is a hard kill there. A killed child's claimed URLs are not released; the reaper requeues them when their lease expires (up to lease_seconds later).

Later: the M3 YAML job files replace this command; modes then become the job file's defaults.

## Evidence

The numbers above come from 33 runs of Drishti's real worker (commit 33306c8) on 2026-12-07, using tests/benchmarks/fake_web_load.py with only DNS and HTTP faked. All 33 runs exited cleanly with zero politeness overlaps.

Test conditions: 2 vCPU, 7 GB RAM, Postgres 16 on the same machine, 40 s per run with 5 s warm-up, about 50k queued targets, indexer not running. Unless noted: 1 worker, 400 hosts, 500 ms latency, 2 s gap, 3 KB pages, no links, pool 2+2.

| Test | What changed | Pages/s | System CPU |
| --- | --- | --- | --- |
| Concurrency | 2 / 5 / 10 / 20 / 40 / 80 / 120 | 3.2 / 7.7 / 14.9 / 26.2 / 37.0 / 39.8 / 39.0 | 12% → 62% |
| Hosts (concurrency 80) | 10 / 25 / 50 / 100 / 200 / 400 | 3.8 / 9.6 / 19.2 / 37.2 / 39.7 / 39.8 | 11% → 62% |
| Gap (100 hosts, concurrency 80) | 0.5 / 1 / 2 / 5 s | 36.9 / 39.2 / 37.2 / 17.7 | 33–63% |
| Batch size (concurrency 40) | 1 / 5 / 20 / 40 | 4.7 / 37.9 / 40.2 / 37.0 | 17–65% |
| DB pool (concurrency 80) | 1+0 / 2+2 / 5+5 / 10+10 / 20+20 | 28.2 / 39.0 / 42.2 / 43.4 / 39.5 | 47–66% |
| Workers (concurrency 40 each) | 1 / 2 / 3 | 37.0 / 56.1 / 53.2 | 66% / 95% / 99% |
| Latency (concurrency 40) | 150 / 500 / 1500 ms | 36.9 / 37.0 / 23.2 | 52–62% |
| Page weight (concurrency 80) | 50 KB / 50 links / both | 30.1 / 24.5 / 18.8 | about 61% |
| Poll interval | 1.0 s at concurrency 2, batch 5 (today's defaults) | 3.1 | 11% |
| Poll interval | 1.0 s at concurrency 40, batch 5 | 37.4 | 66% |
| Best measured | 2 workers, concurrency 40, batch 20, pool 5+5, 50 links | 44.9 | 96% |

Each page needed about 7.4–8.2 Postgres commits. That's the main database cost per page, and batching the checkpoint writes is the obvious way to cut it.

Limits of these numbers: the fake fetcher skips the real per-request DNS + TCP + TLS setup (create_pinned_client opens a new connection every time), and runs were short. Treat them as upper bounds for the code, and confirm each mode with a 1-hour real-web run. The raw results are in drishti_sweep_results.csv and the script in drishti_config_sweep.py.
