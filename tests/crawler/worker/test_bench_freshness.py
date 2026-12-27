"""The freshness benchmark must detect a wrong 304 and never reach the network from a test."""
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from crawler.records import FetchRecord, RobotsDecision

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "tests" / "benchmarks" / "bench_freshness.py"
BASE = "https://docs.example/"


@pytest.fixture
def bench(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    import bench_freshness
    return bench_freshness


def _run(*arguments, database="postgresql+asyncpg://localhost/unused_test"):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, arguments)], capture_output=True, text=True,
                          env={**os.environ, "BENCH_DATABASE_URL": database})


def test_synthetic_run_scores_honest_and_lying_servers(tmp_path):
    database = os.environ.get("TEST_DATABASE_URL")
    if not database:
        pytest.skip("Set TEST_DATABASE_URL to a migrated, dedicated PostgreSQL test database")
    result = _run("synthetic", "--days", 28, "--interval-days", 14, "--dir", tmp_path, database=database)
    assert result.returncode == 0, result.stderr
    output = tmp_path / "synthetic-28-days-every-14.json"
    assert "Honest server" in result.stdout and str(output) in result.stdout
    rows = {(row["scenario"], row["refresh_days"]): row for row in json.loads(output.read_text())}
    assert rows["honest", "never"]["false_unchanged"] == 0
    assert rows["honest", "never"]["true_unchanged"] > 0
    assert rows["always_304", "never"]["false_unchanged"] > 0
    # Every visit is at least 7 days after the last, so nothing is taken on trust.
    assert rows["always_304", 7]["not_modified"] == 0


def test_synthetic_refuses_a_database_not_named_test(tmp_path):
    result = _run("synthetic", "--dir", tmp_path, database="postgresql+asyncpg://localhost/drishti")
    assert result.returncode == 1 and "containing test" in result.stderr


def test_live_files_inside_the_repository_are_refused():
    result = _run("live", "first", "--dir", ROOT / "logs")
    assert result.returncode == 1 and "outside the repository" in result.stderr


@pytest.mark.parametrize(("again", "saved", "message"), [
    (True, False, "No first pass"), (False, True, "already holds"), (True, True, "before the next pass"),
], ids=["again-without-first", "first-twice", "too-soon"])
async def test_live_refuses_the_wrong_pass(bench, tmp_path, again, saved, message):
    if saved:
        (tmp_path / "state.json").write_text(json.dumps({"finished": datetime.now(timezone.utc).isoformat()}))
    with pytest.raises(SystemExit, match=message):
        await bench.live(tmp_path, [], again=again)


class _Coordinator:
    allowed_hosts = ("docs.example",)

    def __init__(self, *responses):
        self.responses, self.sent = list(responses), []

    async def fetch(self, session, url, *, if_none_match=None, if_modified_since=None):
        self.sent.append((if_none_match, if_modified_since))
        status, headers, body = self.responses.pop(0)
        return FetchRecord(decision=RobotsDecision.ALLOW, reason=f"Fetched HTTP {status}", requested_url=url,
                           final_url=url, redirect_chain=(url,), status_code=status,
                           headers={"content-type": "text/html", **headers}, body=body)


def _page(text, build=""):
    return f"<html><head><title>Guide</title></head><body><main><p>{text}</p></main><!--{build}--></body></html>".encode()


@pytest.mark.parametrize(("checked", "headers", "raw", "content", "robots"), [
    (_page("Old text"), {}, 0, 0, 0),
    (_page("Old text", build="2"), {}, 1, 0, 0),
    (_page("New text"), {}, 1, 1, 0),
    (_page("Old text"), {"x-robots-tag": "noindex"}, 0, 0, 1),
], ids=["same", "markup-only", "content", "robots-header"])
async def test_live_audit_checks_every_304_with_a_full_download(bench, tmp_path, checked, headers, raw, content, robots):
    host = {"source": {"base_url": BASE, "config": {}}, "stopped": None, "pages": {}}
    tag = {"etag": 'W/"1"'}
    coordinator = _Coordinator((200, tag, _page("Old text")), (304, tag, b""), (200, {**tag, **headers}, checked))
    await bench.audit_host(host, coordinator, None, tmp_path, 0)
    await bench.audit_host(host, coordinator, None, tmp_path, 1)
    assert coordinator.sent == [(None, None), ('W/"1"', None), (None, None)]

    report = bench.live_report({"passes": ["first", "second"], "hosts": {"docs": host}})
    assert report["hosts"][0]["weak_etag"] == 1
    result, = report["conditional_passes"]
    assert result["http_304"] == 1 and result["bytes"] == 0
    assert (result["after_304_raw_differs"], result["after_304_content_differs"],
            result["after_304_robots_header_differs"]) == (raw, content, robots)
    assert len(result["304_but_different"]) == int(raw or robots)


@pytest.mark.parametrize("status", [403, 429])
async def test_live_audit_stops_using_a_host_that_refuses(bench, tmp_path, status):
    host = {"source": {"base_url": BASE, "config": {}}, "stopped": None, "pages": {}}
    links = b"".join(b'<a href="/p%d">page</a>' % number for number in range(5))
    first = _page("Text").replace(b"<main>", b"<main>" + links)
    coordinator = _Coordinator((200, {}, first), (status, {}, b""))
    await bench.audit_host(host, coordinator, None, tmp_path, 0)
    assert len(coordinator.sent) == 2 and str(status) in host["stopped"]


async def test_live_passes_need_no_database_and_announce_the_hosts_first(bench, tmp_path, monkeypatch, capsys):
    from crawler.fetcher.fetch import HTTPXHopFetcher
    from crawler.fetcher.schemas import OneHopResponse
    from crawler.policy_and_politeness.policy_coordinator import PolicyCoordinator
    from db.core.session import engine

    announced, requested = [], []

    async def fake_dns(self, url):
        return ["93.184.216.34"]

    async def fake_fetch(self, *, url, if_none_match=None, if_modified_since=None, **_):
        if not requested:
            announced.append(capsys.readouterr().out)
        requested.append(url)
        if url.endswith("/robots.txt"):
            return OneHopResponse(200, {"content-type": "text/plain"}, b"User-agent: *\nDisallow: /private\n")
        if if_none_match:
            return OneHopResponse(304, {"etag": if_none_match})
        body = _page("Text").replace(b"<main>", b'<main><a href="/open">a</a><a href="/private/x">b</a>')
        return OneHopResponse(200, {"content-type": "text/html", "etag": '"1"'}, body)

    def no_database(*_, **__):
        raise AssertionError("live must not use the database")

    monkeypatch.setattr(PolicyCoordinator, "_approved_ips", fake_dns)
    monkeypatch.setattr(HTTPXHopFetcher, "fetch_once", fake_fetch)
    monkeypatch.setattr(type(engine), "connect", no_database)
    monkeypatch.setattr(bench, "LIVE_REQUEST_GAP_SECONDS", 0)
    monkeypatch.setattr(bench, "LIVE_PASS_GAP_SECONDS", 0)
    sources = [{"slug": "docs", "base_url": BASE, "config": {}}]

    await bench.live(tmp_path, sources, again=False)
    assert "Contacting 1 hosts, up to 10 pages" in announced[0] and "docs.example" in announced[0]
    # The disallowed page is never requested, and robots.txt is fetched once.
    assert requested == [f"{BASE}robots.txt", BASE, f"{BASE}open"]

    report = await bench.live(tmp_path, sources, again=True)
    assert "Contacting 1 hosts, 2 pages" in capsys.readouterr().out
    assert report["hosts"][0]["requests"] == [{"pass": 0, "count": 3}, {"pass": 1, "count": 5}]
    assert report["conditional_passes"][0]["after_304_compared"] == 2
    bench.print_live(report)
    assert "304 wrong: text had changed" in capsys.readouterr().out
