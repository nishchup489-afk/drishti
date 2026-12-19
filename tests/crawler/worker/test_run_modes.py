"""Run modes: flag > mode > default precedence, warnings, and the worker supervisor."""
import asyncio
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from config.crawler import RUN_MODES, RunnerConfig
from crawler.policy_and_politeness.politeness_policy import DEFAULT_MIN_INTERVAL_SECONDS
from crawler.worker import runner

ROOT = Path(__file__).resolve().parents[3]


def resolve(*argv, cpu_count=8, current_pool=(2, 2)):
    return runner.resolve_run(runner.parse_args(list(argv)), cpu_count=cpu_count, current_pool=current_pool)


def test_every_documented_mode_has_a_flag():
    assert set(RUN_MODES) == {"balanced", "low-end", "polite", "slow-sites", "focused", "max", "dev"}
    for name in RUN_MODES:
        assert resolve(f"--{name}").mode == name


def test_load_benchmark_offers_the_same_modes():
    sys.path.insert(0, str(ROOT / "tests" / "benchmarks"))
    try:
        import fake_web_load
    finally:
        sys.path.pop(0)
    assert fake_web_load.RUN_MODE_NAMES == tuple(RUN_MODES)


def test_max_gives_the_max_values():
    run = resolve("--max", cpu_count=8)
    assert (run.workers, run.config.concurrency, run.config.batch_size) == (6, 40, 20)
    assert (run.min_interval_seconds, run.config.poll_seconds) == (2.0, 1.0)
    assert (run.db_pool_size, run.db_max_overflow) == (5, 5)
    assert run.config.forever and run.needs_supervisor
    assert run.connections_needed == 6 * 10 + 10


def test_typed_flag_beats_the_mode_and_keeps_the_rest():
    run = resolve("--balanced", "--concurrency", "60")
    balanced = RUN_MODES["balanced"]
    assert run.config.concurrency == 60
    assert run.workers == balanced.workers
    assert run.config.batch_size == balanced.batch_size
    assert run.min_interval_seconds == balanced.min_interval_seconds
    assert run.config.poll_seconds == balanced.poll_seconds
    assert (run.db_pool_size, run.db_max_overflow) == (balanced.db_pool_size, balanced.db_max_overflow)


def test_no_flags_gives_exactly_todays_defaults():
    run = resolve(current_pool=(2, 2))
    assert run.config == RunnerConfig()
    assert run.min_interval_seconds == DEFAULT_MIN_INTERVAL_SECONDS
    assert (run.mode, run.workers, run.db_pool_size, run.db_max_overflow) == ("custom", 1, 2, 2)
    assert not run.needs_supervisor
    # Today's defaults claim 5 but run 2, which the doc says to flag.
    assert len(run.warnings) == 1 and "above concurrency=2" in run.warnings[0]


def test_no_flags_keeps_whatever_pool_the_environment_set():
    run = resolve(current_pool=(7, 3))
    assert (run.db_pool_size, run.db_max_overflow, run.pool_changed) == (7, 3, False)


def test_once_overrides_the_modes_forever():
    assert resolve("--dev").config.forever is True
    assert resolve("--dev", "--once").config.forever is False


def test_max_on_a_two_core_machine_runs_one_worker():
    assert resolve("--max", cpu_count=2).workers == 1


def test_max_with_typed_workers():
    assert resolve("--max", "--workers", "4", cpu_count=16).workers == 4


def test_pool_flags_override_the_mode_and_force_a_supervisor():
    run = resolve("--dev", "--db-pool-size", "8", "--db-max-overflow", "0", current_pool=(2, 2))
    assert (run.db_pool_size, run.db_max_overflow) == (8, 0)
    assert run.workers == 1 and run.pool_changed and run.needs_supervisor


def test_single_worker_already_on_the_right_pool_runs_in_process():
    # This is how a supervised child sees itself: no respawn.
    run = resolve(*runner.child_arguments(resolve("--balanced"), "INFO"), current_pool=(5, 5))
    assert run.mode == "custom" and run.workers == 1 and not run.needs_supervisor


def test_lease_validation_still_errors():
    with pytest.raises(ValueError, match="lease expiration"):
        resolve("--lease-seconds", "60", "--job-timeout-seconds", "240")


def test_two_modes_at_once_are_rejected(capsys):
    with pytest.raises(SystemExit) as error:
        runner.parse_args(["--balanced", "--max"])
    assert error.value.code == 2
    assert "not allowed with" in capsys.readouterr().err


@pytest.mark.parametrize("argv, message", [
    (("--workers", "0"), "workers"),
    (("--db-pool-size", "0"), "db_pool_size"),
    (("--db-max-overflow", "-1"), "db_max_overflow"),
    (("--min-interval-seconds", "0"), "min_interval_seconds"),
])
def test_invalid_values_error(argv, message):
    with pytest.raises(ValueError, match=message):
        resolve(*argv)


def test_warnings():
    small = resolve("--batch-size", "2", "--concurrency", "2")
    assert any("below 5" in warning for warning in small.warnings)
    over = resolve("--batch-size", "10", "--concurrency", "4")
    assert any("above concurrency" in warning for warning in over.warnings)
    one_source = resolve("--balanced", "--source-id", "3")
    assert any("source_id=3" in warning for warning in one_source.warnings)
    assert not any("source_id" in warning for warning in resolve("--source-id", "3").warnings)
    assert resolve("--balanced").warnings == ()


def test_connection_warning():
    assert runner.connection_warning(30, 100) is None
    assert "80 of 100" in runner.connection_warning(80, 100)
    assert "max_connections=100" in runner.connection_warning(130, 100)


def test_worst_exit_code():
    assert runner.worst_exit_code([0, 0]) == 0
    assert runner.worst_exit_code([0, 1, 2]) == 2
    assert runner.worst_exit_code([1, -15]) == 143


def test_child_gets_plain_flags_and_the_pool_by_environment():
    run = resolve("--balanced", "--concurrency", "60")
    arguments = runner.child_arguments(run, "DEBUG")
    assert not any(f"--{name}" in arguments for name in RUN_MODES)
    assert arguments[:3] == ["--forever", "--workers", "1"]
    assert arguments[arguments.index("--concurrency") + 1] == "60"
    environment = runner.child_environment(run)
    assert (environment["DB_POOL_SIZE"], environment["DB_MAX_OVERFLOW"]) == ("5", "5")
    assert environment[runner.SUPERVISED_ENV] == "1"


def test_worker_cli_exits_successfully_after_ctrl_c(monkeypatch):
    cleaned_up = False

    async def interrupt(config, *, min_interval_seconds):
        nonlocal cleaned_up
        try:
            signal.raise_signal(signal.SIGINT)
            await asyncio.sleep(0)
        finally:
            cleaned_up = True

    monkeypatch.setenv(runner.SUPERVISED_ENV, "1")
    monkeypatch.setattr(runner, "setup_logging", lambda _: None)
    monkeypatch.setattr(runner, "main", interrupt)
    assert runner.cli(["--forever"]) == 0
    assert cleaned_up


def test_balanced_supervisor_starts_two_children_once_and_they_exit(tmp_path):
    """No network: the database URL points at a closed local port.

    Read each process's log in a scratch working directory.
    """
    python_path = os.environ.get("PYTHONPATH")
    environment = {
        **os.environ,
        "DATABASE_URL": "postgresql+asyncpg://drishti:unused@127.0.0.1:1/test_drishti",
        "CRAWLER_LOG_TO_FILE": "true",
        "PYTHONPATH": os.pathsep.join(filter(None, [str(ROOT), python_path])),
    }
    environment.pop(runner.SUPERVISED_ENV, None)
    result = subprocess.run(
        [sys.executable, "-m", "crawler.worker.runner", "--balanced"],
        cwd=tmp_path, env=environment, capture_output=True, text=True, timeout=120,
    )
    logs = [path.read_text(encoding="utf-8") for path in (tmp_path / "logs").glob("crawler-*.log")]
    assert len(logs) == 3, logs
    supervisor, = [log for log in logs if "mode=balanced" in log]
    assert "db_pool=5+5 workers=2 mode=balanced" in supervisor
    assert "SUPERVISOR started workers=2" in supervisor
    assert "Could not read Postgres max_connections" in supervisor
    assert "SUPERVISOR stopped exit_codes=[1, 1] exit=1" in supervisor
    for log in logs:
        if log != supervisor:
            assert "db_pool=5+5 workers=1 mode=custom" in log
            assert "SOURCE SYNC failed; worker startup aborted" in log
    assert result.returncode == 1
