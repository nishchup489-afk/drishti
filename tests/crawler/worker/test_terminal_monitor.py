"""Exercise the standalone dashboard without a terminal or database."""

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from unittest.mock import AsyncMock, call

from rich.text import Text
from textual.widgets import DataTable, Label, Static

from crawler import monitor


def snapshot(*ids: int) -> monitor.Snapshot:
    now = datetime(2026, 12, 15, 3, 0, tzinfo=timezone.utc)
    return monitor.Snapshot(
        at=now, completed=90, frontier={"queued_due": 3, "leases_expired": 1}, workers=[],
        failures=[
            {"attempt_id": number, "started_at": now.isoformat(), "outcome": "failed", "http_status": 503,
             "source": "docs", "url": f"https://example.org/{number}"}
            for number in ids
        ],
    )


async def test_failed_refresh_keeps_snapshot_and_recovers(monkeypatch):
    load = AsyncMock(side_effect=[snapshot(1), TimeoutError(), snapshot(2)])
    monkeypatch.setattr(monitor, "load_snapshot", load)
    dashboard = monitor.Monitor(refresh=15, source_id=5)

    async with dashboard.run_test(size=(70, 26)) as pilot:
        await dashboard.workers.wait_for_complete()
        status = dashboard.query_one("#status", Label)
        failures = dashboard.query_one("#failures", DataTable)
        assert "Updated 03:00:00 UTC" in str(status.content)
        assert failures.row_count == 1

        await pilot.press("r")
        await dashboard.workers.wait_for_complete()
        assert "Stale · last snapshot 03:00:00 UTC" in str(status.content)
        assert failures.get_row("1")

        await pilot.press("r")
        await dashboard.workers.wait_for_complete()
        assert "Updated 03:00:00 UTC" in str(status.content)
        assert failures.get_row("2")
        assert load.await_args_list == [call(5), call(5), call(5)]


async def test_refresh_preserves_selected_attempt_and_inspector_opens(monkeypatch):
    load = AsyncMock(side_effect=[snapshot(2, 1), snapshot(3, 2, 1), snapshot(4, 3, 2, 1)])
    monkeypatch.setattr(monitor, "load_snapshot", load)
    read = AsyncMock(return_value={
        "url": "https://example.org/1", "source": "docs", "outcome": "failed", "http_status": 503,
        "started_at": None, "finished_at": None, "error": "Service unavailable",
        "events": [{"at": "2026-12-15T03:00:00+00:00", "stage": "FETCH", "outcome": "failed"}],
    })
    monkeypatch.setattr(monitor, "inspect_attempt", read)
    @asynccontextmanager
    async def read_only():
        yield None

    monkeypatch.setattr(monitor, "read_only_session", read_only)
    dashboard = monitor.Monitor(refresh=15, source_id=None)

    async with dashboard.run_test(size=(70, 26)) as pilot:
        await dashboard.workers.wait_for_complete()
        await pilot.press("down", "r")
        await dashboard.workers.wait_for_complete()
        await pilot.press("enter")
        await dashboard.workers.wait_for_complete()
        assert isinstance(dashboard.screen, monitor.AttemptScreen)
        read.assert_awaited_once_with(None, 1)
        detail = dashboard.screen.query_one("#attempt-detail", Static).content
        assert isinstance(detail, Text)
        assert "Service unavailable" in detail.plain
        assert "03:00:00  FETCH  failed" in detail.plain

        dashboard.action_refresh_snapshot()
        await dashboard.workers.wait_for_complete()
        await pilot.press("escape")
        assert not isinstance(dashboard.screen, monitor.AttemptScreen)
        assert dashboard.query_one("#failures", DataTable).row_count == 4
