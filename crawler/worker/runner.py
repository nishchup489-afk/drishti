"""Developer's Eye - database-backed crawler worker runner.

Runner responsibilities:
  1. Claim targets from the PostgreSQL frontier and COMMIT before network I/O.
  2. Dispatch each claimed target to crawler.worker.jobs.process_job().
  3. --forever: keep every slot busy, refilling one as soon as it frees up.
     One periodic reaper across all processes recovers expired leases.
  4. --once: run one recovery, one claim and one batch, then exit.

The job handler owns fetch/parse/process, attempt records, and finalization.
It must validate lease ownership before committing results.

IMPORTANT: This is NOT the rollback-only live-pipeline test. It commits
frontier lease updates, and the job handler may commit documents.

Required public contract in crawler/worker/jobs.py:

    async def process_job(target: CrawlTargetRead) -> JobResult:
        ...

The implementation of process_job must use its own database sessions. Never
share the claim transaction's AsyncSession across concurrent jobs.

Examples (from repository root after setting PYTHONPATH):
    python -m crawler.worker.runner --once
    python -m crawler.worker.runner --once --batch-size 5 --concurrency 2
    python -m crawler.worker.runner --forever --poll-seconds 10
    python -m crawler.worker.runner --balanced                  # preset; implies --forever
    python -m crawler.worker.runner --balanced --concurrency 60 # typed flags beat the preset

A mode that needs several workers or a different database pool makes this
process a supervisor: it starts one child runner per worker with
DB_POOL_SIZE/DB_MAX_OVERFLOW set, because db.core.session builds the engine at
import time. Presets live in config.crawler.RUN_MODES.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import selectors
import sys
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from config.crawler import MAX_MODE_SPARE_CORES, RUN_MODES, RunnerConfig
from config.crawler_logging import setup_logging
from crawler.policy_and_politeness.politeness_policy import DEFAULT_MIN_INTERVAL_SECONDS
from crawler.policy_and_politeness.shared_politeness import SharedPolitenessManager
from db.core.session import DATABASE_UNAVAILABLE_ERRORS, SessionFactory, engine
from db.schemas.crawler_frontier import CrawlTargetRead
from crawler.scheduler.repository import claim_targets, recover_expired_leases
from crawler.worker.telemetry import WorkerMonitor, active_targets
from crawler.worker.recovery import recover_failed_claim
from sqlalchemy import func, select

logger = logging.getLogger("crawler.worker.runner")

# A job handler is responsible for making the crawl outcome durable.
# JobResult can be used as the return type once jobs.py is implemented.
JobHandler = Callable[[CrawlTargetRead], Awaitable[Any]]

# Application-owned advisory lock keys.
_REAPER_LOCK_KEY = 7331090043
_SEED_LOCK_KEY = 7331090044
REAP_INTERVAL_SECONDS = 30.0
# Spaces out claims under load, so finishing 100 jobs is not 100 claim queries.
MIN_CLAIM_GAP_SECONDS = 0.05
DATABASE_RETRY_SECONDS = 5.0


@dataclass(slots=True)
class BatchReport:
    recovered: int = 0
    claimed: int = 0
    succeeded: int = 0
    failed: int = 0
    timed_out: int = 0
    outcomes: Counter[str] = field(default_factory=Counter)
    elapsed_seconds: float = 0.0


async def claim_slots(config: RunnerConfig, limit: int) -> list[CrawlTargetRead]:
    """Commit new claims in a short transaction; all slow work comes after.

    Never return live SQLAlchemy ORM objects beyond the session. Copy them to
    immutable-ish Pydantic read schemas while the session is still open.
    """
    async with SessionFactory() as session:
        async with session.begin():
            rows = await claim_targets(
                session=session,
                limit=limit,
                lease_seconds=config.lease_seconds,
                source_id=config.source_id,
            )
            return [CrawlTargetRead.model_validate(row) for row in rows]


async def reap_expired_leases() -> int:
    """Recover expired leases; only one process does this at a time."""
    recovered = 0
    while True:
        async with SessionFactory() as session:
            async with session.begin():
                if not await session.scalar(select(func.pg_try_advisory_xact_lock(_REAPER_LOCK_KEY))):
                    return recovered
                count = await recover_expired_leases(session)
        recovered += count
        if count < 500:
            return recovered


async def reap_forever(interval: float = REAP_INTERVAL_SECONDS) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            recovered = await reap_expired_leases()
            if recovered:
                logger.info("REAPER recovered=%s", recovered)
        except DATABASE_UNAVAILABLE_ERRORS:
            logger.warning("Lease reaper skipped a cycle", exc_info=True)


async def claim_batch(config: RunnerConfig) -> tuple[int, list[CrawlTargetRead]]:
    """One-shot mode: recover once, then claim what can start immediately."""
    recovered = await reap_expired_leases()
    # Do not lease more than can start immediately. Pending tasks behind a
    # semaphore would burn their lease while waiting.
    return recovered, await claim_slots(config, min(config.batch_size, config.concurrency))


async def execute_target(
    target: CrawlTargetRead,
    *,
    job_handler: JobHandler,
    semaphore: asyncio.Semaphore,
    config: RunnerConfig,
    report: BatchReport,
) -> None:
    """Run a single claimed job, recording the outcome, not finalizing it.

    The job handler is responsible for its own database transactions and
    attempt records. Runner failures are left to lease-expiry recovery.
    """
    async with semaphore:
        started = time.perf_counter()
        targets = active_targets.get()
        if targets is not None:
            targets[target.id] = {"target_id": target.id, "source_id": target.source_id, "url": target.fetch_url}
        logger.info(
            "START target=%s source=%s url=%s lease_until=%s",
            target.id, target.source_id, target.fetch_url, target.lease_until,
        )

        try:
            # A deadline prevents one hung job from blocking the entire batch.
            # Jobs must finalize before the actual lease expires.
            async with asyncio.timeout(config.job_timeout_seconds):
                result = await job_handler(target)

            if result is None or not hasattr(result, "outcome"):
                raise TypeError(
                    "process_job must return a JobResult with an 'outcome' field"
                )

            outcome = str(getattr(result.outcome, "value", result.outcome))
            report.outcomes[outcome] += 1

            if outcome in {"success", "not_modified"}:
                report.succeeded += 1
            elif outcome in {"failed", "error"}:
                report.failed += 1

            logger.info(
                "DONE target=%s outcome=%s status=%s docs=%s links=%s "
                "duration=%.2fs",
                target.id,
                outcome,
                getattr(result, "http_status", None),
                getattr(result, "documents_saved", 0),
                getattr(result, "links_enqueued", 0),
                time.perf_counter() - started,
            )

        except TimeoutError:
            await record_runner_failure(target, "timeout", "Job deadline exceeded; retry scheduled")
            report.timed_out += 1
            report.failed += 1
            logger.error(
                "TIMEOUT target=%s after=%ss; lease will be recovered "
                "after expiration if job did not finalize",
                target.id, config.job_timeout_seconds,
            )

        except Exception as exc:
            await record_runner_failure(target, "worker", f"{type(exc).__name__}: {exc}"[:1000])
            report.failed += 1
            logger.exception(
                "CRASH target=%s; lease recovery will retry if not finalized",
                target.id,
            )

        finally:
            if targets is not None:
                targets.pop(target.id, None)

        # Do not catch asyncio.CancelledError: shutdown cancels tasks;
        # the lease expiry mechanism requeues unfinished claims.


async def run_batch(
    *,
    config: RunnerConfig,
    job_handler: JobHandler,
) -> BatchReport:
    """Claim one committed batch and execute its jobs concurrently."""
    started = time.perf_counter()
    report = BatchReport()

    report.recovered, targets = await claim_batch(config)
    report.claimed = len(targets)

    logger.info(
        "CLAIM recovered=%s claimed=%s limit=%s concurrency=%s",
        report.recovered, report.claimed, config.batch_size, config.concurrency,
    )

    if targets:
        semaphore = asyncio.Semaphore(config.concurrency)
        await asyncio.gather(*(
            execute_target(
                target,
                job_handler=job_handler,
                semaphore=semaphore,
                config=config,
                report=report,
            )
            for target in targets
        ))

    report.elapsed_seconds = time.perf_counter() - started
    logger.info(
        "BATCH recovered=%s claimed=%s succeeded=%s failed=%s "
        "timed_out=%s outcomes=%s duration=%.2fs",
        report.recovered,
        report.claimed,
        report.succeeded,
        report.failed,
        report.timed_out,
        dict(report.outcomes),
        report.elapsed_seconds,
    )
    return report


async def record_runner_failure(target: CrawlTargetRead, category: str, message: str) -> None:
    await recover_failed_claim(SessionFactory, target.id, target.lease_until, category, message)


async def run_worker(*, config: RunnerConfig, job_handler: JobHandler) -> int:
    try:
        async with WorkerMonitor(config):
            return await _run_worker(config=config, job_handler=job_handler)
    finally:
        await engine.dispose()


async def run_continuous(*, config: RunnerConfig, job_handler: JobHandler) -> int:
    """Keep every slot busy until cancelled; one slow job never holds up others."""
    report = BatchReport()
    semaphore = asyncio.Semaphore(config.concurrency)
    running: set[asyncio.Task] = set()
    reaper = asyncio.create_task(reap_forever())
    logger.info("WORKER START mode=forever concurrency=%s lease=%ss", config.concurrency, config.lease_seconds)

    try:
        while True:
            free = config.concurrency - len(running)
            targets: list[CrawlTargetRead] = []
            if free > 0:
                try:
                    targets = await claim_slots(config, min(free, config.batch_size))
                except DATABASE_UNAVAILABLE_ERRORS:
                    logger.exception("Claim failed; retrying in %.0fs", DATABASE_RETRY_SECONDS)
                    await asyncio.sleep(DATABASE_RETRY_SECONDS)
                    continue
            report.claimed += len(targets)
            for target in targets:
                task = asyncio.create_task(execute_target(
                    target, job_handler=job_handler, semaphore=semaphore, config=config, report=report,
                ))
                running.add(task)
                task.add_done_callback(running.discard)

            if running:
                await asyncio.wait(running, timeout=config.poll_seconds, return_when=asyncio.FIRST_COMPLETED)
                await asyncio.sleep(MIN_CLAIM_GAP_SECONDS)
            elif not targets:
                await asyncio.sleep(config.poll_seconds)
    finally:
        reaper.cancel()
        for task in running:
            task.cancel()
        await asyncio.gather(reaper, *running, return_exceptions=True)
        logger.info("WORKER STOP claimed=%s job_failures=%s", report.claimed, report.failed)


async def _run_worker(
    *,
    config: RunnerConfig,
    job_handler: JobHandler,
) -> int:
    if config.forever:
        return await run_continuous(config=config, job_handler=job_handler)
    report = await run_batch(config=config, job_handler=job_handler)
    return 1 if report.failed else 0


def build_parser() -> argparse.ArgumentParser:
    """Tunable flags default to None, so a typed value can be told from a mode's value."""
    parser = argparse.ArgumentParser(description="Developer's Eye frontier worker")
    run = parser.add_mutually_exclusive_group()
    run.add_argument("--once", action="store_true", help="Claim and run one batch (default without a mode)")
    run.add_argument("--forever", action="store_true", help="Continuously poll for jobs (default with a mode)")
    preset = parser.add_mutually_exclusive_group()
    for name in RUN_MODES:
        preset.add_argument(f"--{name}", dest="mode", action="store_const", const=name,
                            help=f"Use the {name} preset (config/docs/recommended_settings.md)")
    parser.add_argument("--workers", type=int, default=None, help="Runner processes to start")
    parser.add_argument("--batch-size", type=int, default=None)
    parser.add_argument("--concurrency", type=int, default=None)
    parser.add_argument("--lease-seconds", type=int, default=None)
    parser.add_argument("--job-timeout-seconds", type=int, default=None)
    parser.add_argument("--poll-seconds", type=float, default=None)
    parser.add_argument("--min-interval-seconds", type=float, default=None, help="Per-host politeness gap")
    parser.add_argument("--db-pool-size", type=int, default=None, help="Overrides DB_POOL_SIZE")
    parser.add_argument("--db-max-overflow", type=int, default=None, help="Overrides DB_MAX_OVERFLOW")
    parser.add_argument("--source-id", type=int, default=None)
    parser.add_argument("--log-level", default="INFO", choices=("DEBUG", "INFO", "WARNING", "ERROR"))
    return parser


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    return build_parser().parse_args(argv)


@dataclass(frozen=True, slots=True)
class ResolvedRun:
    """What a runner invocation will actually do, after flags, mode and defaults."""

    mode: str  # a RUN_MODES name, or "custom" when no mode flag was given
    config: RunnerConfig
    min_interval_seconds: float
    workers: int
    db_pool_size: int
    db_max_overflow: int
    # The pool differs from the one db.core.session built at import time.
    pool_changed: bool
    warnings: tuple[str, ...]

    @property
    def needs_supervisor(self) -> bool:
        return self.workers > 1 or self.pool_changed

    @property
    def connections_needed(self) -> int:
        return self.workers * (self.db_pool_size + self.db_max_overflow) + CONNECTION_HEADROOM

    def as_dict(self) -> dict[str, Any]:
        config = self.config
        return {
            "mode": self.mode, "workers": self.workers, "concurrency": config.concurrency,
            "batch_size": config.batch_size, "min_interval_seconds": self.min_interval_seconds,
            "poll_seconds": config.poll_seconds, "lease_seconds": config.lease_seconds,
            "job_timeout_seconds": config.job_timeout_seconds, "source_id": config.source_id,
            "forever": config.forever, "db_pool_size": self.db_pool_size,
            "db_max_overflow": self.db_max_overflow, "connections_needed": self.connections_needed,
        }


# Connections kept free for the indexer, migrations and an admin shell.
CONNECTION_HEADROOM = 10
# Below 5, a worker cannot claim fast enough (batch 1 measured 4.7 pages/s).
MIN_USEFUL_BATCH_SIZE = 5


def resolve_run(
    args: argparse.Namespace,
    *,
    cpu_count: int,
    current_pool: tuple[int, int],
) -> ResolvedRun:
    """Merge typed flags over the mode over RunnerConfig defaults. Pure: no I/O.

    current_pool is (DB_POOL_SIZE, DB_MAX_OVERFLOW) as db.core.session read them.
    Raises ValueError for an invalid combination.
    """
    preset = RUN_MODES[args.mode] if args.mode else None
    defaults = RunnerConfig()

    def pick(flag: Any, from_mode: Any, default: Any) -> Any:
        if flag is not None:
            return flag
        return from_mode if preset is not None else default

    if preset is None:
        mode_workers = None
    elif preset.workers is None:
        mode_workers = max(1, cpu_count - MAX_MODE_SPARE_CORES)
    else:
        mode_workers = preset.workers

    workers = pick(args.workers, mode_workers, 1)
    db_pool_size = pick(args.db_pool_size, preset and preset.db_pool_size, current_pool[0])
    db_max_overflow = pick(args.db_max_overflow, preset and preset.db_max_overflow, current_pool[1])
    min_interval = pick(args.min_interval_seconds, preset and preset.min_interval_seconds,
                        DEFAULT_MIN_INTERVAL_SECONDS)
    if workers < 1:
        raise ValueError("workers must be >= 1")
    if db_pool_size < 1:
        raise ValueError("db_pool_size must be >= 1")
    if db_max_overflow < 0:
        raise ValueError("db_max_overflow must be >= 0")
    if min_interval <= 0:
        raise ValueError("min_interval_seconds must be positive")

    config = RunnerConfig(
        batch_size=pick(args.batch_size, preset and preset.batch_size, defaults.batch_size),
        concurrency=pick(args.concurrency, preset and preset.concurrency, defaults.concurrency),
        # Modes keep the default lease and deadline.
        lease_seconds=defaults.lease_seconds if args.lease_seconds is None else args.lease_seconds,
        job_timeout_seconds=(defaults.job_timeout_seconds if args.job_timeout_seconds is None
                             else args.job_timeout_seconds),
        poll_seconds=pick(args.poll_seconds, preset and preset.poll_seconds, defaults.poll_seconds),
        source_id=args.source_id,
        # A mode means a crawl: run forever unless --once says otherwise.
        forever=args.forever or (preset is not None and not args.once),
    )

    warnings: list[str] = []
    if config.batch_size < MIN_USEFUL_BATCH_SIZE:
        warnings.append(f"batch_size={config.batch_size} is below {MIN_USEFUL_BATCH_SIZE}; "
                        "a worker cannot claim fast enough (about 5 pages/s at most)")
    if config.batch_size > config.concurrency:
        warnings.append(f"batch_size={config.batch_size} is above concurrency={config.concurrency}; "
                        "it has no effect, the claim is capped at free slots")
    if config.source_id is not None and config.forever:
        warnings.append(f"source_id={config.source_id} with --forever crawls one source, "
                        "so the run is limited to that source's host speed")

    return ResolvedRun(
        mode=args.mode or "custom",
        config=config,
        min_interval_seconds=float(min_interval),
        workers=workers,
        db_pool_size=db_pool_size,
        db_max_overflow=db_max_overflow,
        pool_changed=(db_pool_size, db_max_overflow) != tuple(current_pool),
        warnings=tuple(warnings),
    )


# Warn once the run would use this share of Postgres max_connections.
CONNECTION_WARN_RATIO = 0.8


def connection_warning(needed: int, max_connections: int) -> str | None:
    if needed > max_connections:
        return (f"this run needs {needed} Postgres connections but max_connections={max_connections}; "
                "workers will time out waiting for connections. Lower --workers or the pool, or raise max_connections")
    if needed >= max_connections * CONNECTION_WARN_RATIO:
        return (f"this run needs {needed} of {max_connections} Postgres connections; "
                "little room is left for the indexer and other clients")
    return None


async def check_connection_budget(needed: int) -> None:
    """Read max_connections once at startup and warn if the run comes close to it."""
    from sqlalchemy import text

    try:
        async with asyncio.timeout(10):
            async with engine.connect() as connection:
                max_connections = int(await connection.scalar(text("SHOW max_connections")))
    except (*DATABASE_UNAVAILABLE_ERRORS, TimeoutError) as exc:
        logger.warning("Could not read Postgres max_connections (%s: %s); this run needs %s connections",
                       type(exc).__name__, exc, needed)
        return
    finally:
        await engine.dispose()
    warning = connection_warning(needed, max_connections)
    if warning:
        logger.warning("RUN CONFIG %s", warning)


def log_run_config(resolved: ResolvedRun) -> None:
    config = resolved.config
    logger.info(
        "RUN CONFIG concurrency=%s batch=%s gap=%ss poll=%ss lease=%ss timeout=%ss source=%s "
        "forever=%s db_pool=%s+%s workers=%s mode=%s connections=%s",
        config.concurrency, config.batch_size, resolved.min_interval_seconds, config.poll_seconds,
        config.lease_seconds, config.job_timeout_seconds, config.source_id, config.forever,
        resolved.db_pool_size, resolved.db_max_overflow, resolved.workers, resolved.mode,
        resolved.connections_needed,
    )
    for warning in resolved.warnings:
        logger.warning("RUN CONFIG %s", warning)


# Set in the environment of every child a supervisor starts.
SUPERVISED_ENV = "DRISHTI_SUPERVISED_WORKER"


def child_arguments(resolved: ResolvedRun, log_level: str) -> list[str]:
    """Plain flags, no mode: the child runs exactly one worker with these values."""
    config = resolved.config
    arguments = [
        "--forever" if config.forever else "--once",
        "--workers", "1",
        "--concurrency", str(config.concurrency),
        "--batch-size", str(config.batch_size),
        "--lease-seconds", str(config.lease_seconds),
        "--job-timeout-seconds", str(config.job_timeout_seconds),
        "--poll-seconds", str(config.poll_seconds),
        "--min-interval-seconds", str(resolved.min_interval_seconds),
        "--log-level", log_level,
    ]
    if config.source_id is not None:
        arguments += ["--source-id", str(config.source_id)]
    return arguments


def child_environment(resolved: ResolvedRun) -> dict[str, str]:
    """The pool travels by environment, so the child's engine is built with it at import."""
    import os
    from pathlib import Path

    root = str(Path(__file__).resolve().parents[2])
    python_path = os.environ.get("PYTHONPATH")
    return {
        **os.environ,
        "DB_POOL_SIZE": str(resolved.db_pool_size),
        "DB_MAX_OVERFLOW": str(resolved.db_max_overflow),
        "PYTHONPATH": root if not python_path else os.pathsep.join([root, python_path]),
        SUPERVISED_ENV: "1",
    }


def worst_exit_code(codes: list[int]) -> int:
    """0 only if every child exited 0. A child killed by signal N counts as 128 + N."""
    normalized = [128 - code if code < 0 else code for code in codes]
    return max(normalized, default=0)


def supervise(resolved: ResolvedRun, log_level: str, *, popen: Callable[..., Any] | None = None) -> int:
    """Start one child runner per worker, pass on SIGTERM, wait for all of them.

    Ctrl+C reaches every process in the console (POSIX process group, Windows
    console), so each child shuts itself down; the supervisor only keeps waiting.
    On Windows terminate() is a hard kill: the child's leased targets are not
    released and come back when their lease expires.
    """
    import signal
    import subprocess

    start = popen or subprocess.Popen
    command = [sys.executable, "-m", "crawler.worker.runner", *child_arguments(resolved, log_level)]
    environment = child_environment(resolved)
    children: list[Any] = []
    try:
        for _ in range(resolved.workers):
            children.append(start(command, env=environment))
    except BaseException:
        for child in children:
            child.terminate()
        raise
    logger.info("SUPERVISOR started workers=%s pids=%s", len(children), [child.pid for child in children])

    def forward(signum: int, frame: Any) -> None:
        logger.info("SUPERVISOR forwarding signal=%s to %s workers", signum, len(children))
        for child in children:
            if child.poll() is None:
                child.terminate()

    previous = signal.signal(signal.SIGTERM, forward)
    codes: list[int] = []
    try:
        for child in children:
            while True:
                try:
                    codes.append(child.wait())
                    break
                except KeyboardInterrupt:
                    logger.info("SUPERVISOR interrupted; waiting for workers to stop")
    finally:
        signal.signal(signal.SIGTERM, previous)
    exit_code = worst_exit_code(codes)
    logger.info("SUPERVISOR stopped exit_codes=%s exit=%s", codes, exit_code)
    return exit_code


def load_job_handler() -> JobHandler:
    """Import the implementation lazily so --help still works if absent."""
    try:
        from crawler.worker.jobs import process_job
    except ImportError as exc:
        raise RuntimeError(
            "Implement and export async process_job(target: CrawlTargetRead) "
            "from crawler.worker.jobs before running the worker. "
            "Your repository's jobs.py currently has no implementation."
        ) from exc

    if not callable(process_job):
        raise TypeError("crawler.worker.jobs.process_job must be callable")
    return process_job


def build_job_handler(
    *,
    min_interval_seconds: float = DEFAULT_MIN_INTERVAL_SECONDS,
    **job_options: Any,
) -> JobHandler:
    """Bind process_job to the politeness limiter all processes share."""
    process_job = load_job_handler()
    politeness = SharedPolitenessManager(
        SessionFactory,
        max_concurrent_per_host=1,
        min_interval_seconds=min_interval_seconds,
    )

    async def handle(target: CrawlTargetRead) -> Any:
        politeness.prepay(target.host)
        try:
            return await process_job(target, politeness_manager=politeness, **job_options)
        finally:
            await politeness.settle()

    return handle


async def sync_sources_once() -> None:
    """Register sources and queue start URLs; other starting workers skip this."""
    from crawler.seed.discovery import discover_initial_targets
    from crawler.seed.seed import seed_sources

    async with engine.connect() as connection:
        if not await connection.scalar(select(func.pg_try_advisory_lock(_SEED_LOCK_KEY))):
            logger.info("SOURCE SYNC skipped; another worker owns it")
            return
        try:
            await seed_sources()
            queued = await discover_initial_targets()
            logger.info("SOURCE SYNC complete queued_start_urls=%s", queued)
        finally:
            await connection.scalar(select(func.pg_advisory_unlock(_SEED_LOCK_KEY)))


async def main(config: RunnerConfig, *, min_interval_seconds: float = DEFAULT_MIN_INTERVAL_SECONDS) -> int:
    from core.shutdown import with_sigterm
    try:
        return await with_sigterm(_main(config, min_interval_seconds=min_interval_seconds))
    finally:
        await engine.dispose()


async def _main(config: RunnerConfig, *, min_interval_seconds: float = DEFAULT_MIN_INTERVAL_SECONDS) -> int:
    try:
        await sync_sources_once()
    except Exception:
        logger.exception("SOURCE SYNC failed; worker startup aborted")
        await engine.dispose()
        return 1

    return await run_worker(
        config=config,
        job_handler=build_job_handler(min_interval_seconds=min_interval_seconds),
    )


def run_async(coroutine: Awaitable[Any]) -> Any:
    if sys.platform == "win32":
        return asyncio.run(coroutine, loop_factory=lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()))
    return asyncio.run(coroutine)


def cli(argv: list[str] | None = None) -> int:
    import os
    from db.core.session import settings as database_settings

    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        resolved = resolve_run(
            args,
            cpu_count=os.cpu_count() or 1,
            current_pool=(database_settings.db_pool_size, database_settings.db_max_overflow),
        )
    except ValueError as exc:
        parser.error(str(exc))

    setup_logging(args.log_level)
    log_run_config(resolved)
    supervised = os.environ.get(SUPERVISED_ENV) == "1"
    if supervised and resolved.needs_supervisor:
        # A child must run as one worker on the pool it was given; anything else would respawn forever.
        logger.error("RUN CONFIG a supervised worker resolved to workers=%s db_pool=%s+%s; refusing to spawn",
                     resolved.workers, resolved.db_pool_size, resolved.db_max_overflow)
        return 2
    if not supervised:
        run_async(check_connection_budget(resolved.connections_needed))
    if resolved.needs_supervisor:
        return supervise(resolved, args.log_level)
    try:
        return run_async(main(resolved.config, min_interval_seconds=resolved.min_interval_seconds))
    except KeyboardInterrupt:
        # asyncio.run has already cancelled the worker and waited for cleanup.
        return 0


if __name__ == "__main__":
    raise SystemExit(cli())
