"""Run a repeatable synthetic crawler baseline against disposable PostgreSQL."""

import argparse
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def ratio(numerator, denominator):
    return round(numerator / denominator, 3) if denominator > 0 else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=40, help="override duration for a smoke test")
    parser.add_argument("--hosts", type=int, default=400)
    parser.add_argument("--pages-per-host", type=int, default=125)
    parser.add_argument("--output", type=Path, help="also write the JSON report to this path")
    args = parser.parse_args()
    if min(args.seconds, args.hosts, args.pages_per_host) < 1:
        parser.error("--seconds, --hosts, and --pages-per-host must be positive integers")

    command = [
        sys.executable, str(ROOT / "tests/benchmarks/fake_web_load.py"),
        "--balanced", "--workers", "2", "--concurrency", "40", "--batch-size", "20",
        "--gap", "2", "--latency-ms", "500", "--poll-seconds", "1",
        "--hosts", str(args.hosts), "--pages", str(args.pages_per_host), "--seconds", str(args.seconds),
    ]
    result = subprocess.run(command, cwd=ROOT, stdout=subprocess.PIPE, encoding="utf-8")
    if not result.stdout.strip():
        return result.returncode or 1
    raw = json.loads(result.stdout)
    before, after = raw["database_before"], raw["database_after"]
    workload = after["workload"]
    peak_ram = [{"pid": row["pid"], "peak_rss_bytes": row["peak_rss_bytes"]} for row in raw["worker_stats"]]
    sql_statements = sum(row["sql_statements"] for row in raw["worker_stats"])
    pages = workload["pages_fetched"]
    net_documents = after["document_rows"] - before["document_rows"]
    revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True)
    status = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True)
    report = {
        "kind": "synthetic",
        "revision": revision.stdout.strip() or None,
        "dirty_worktree": bool(status.stdout.strip()) if status.returncode == 0 else None,
        "requested_seconds": args.seconds,
        "pages_per_host": args.pages_per_host,
        "pages_fetched": pages,
        "documents_stored": workload["documents_stored"],
        "pages_per_hour": ratio(pages * 3600, raw["run_seconds"]),
        "documents_stored_per_hour": ratio(workload["documents_stored"] * 3600, raw["run_seconds"]),
        "attempt_success_percent": ratio(workload["successful_attempts"] * 100, workload["finished_attempts"]),
        "workers": raw["workers"],
        "worker_memory": peak_ram,
        "sql_statements_per_page": ratio(sql_statements, pages) if len(peak_ram) == raw["workers"] else None,
        "database_growth_bytes_per_100k_documents": ratio(
            (after["database_bytes"] - before["database_bytes"]) * 100_000, net_documents,
        ),
        "benchmark": raw,
    }
    output = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output, encoding="utf-8")
    print(output, end="")
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
