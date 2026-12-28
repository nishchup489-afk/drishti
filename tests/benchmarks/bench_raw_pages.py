"""Measure the size and write time of raw pages in WARC files. Sends nothing to the network.

Usage (from the repository root), with a folder of saved response bodies, one per file:
    python tests/benchmarks/bench_raw_pages.py path/to/bodies

Each body is written as an original, checked as before a conditional request, and
then answered with a 304. Everything goes to a temporary folder that is removed at
the end; the bodies are only read.
"""
import argparse
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

# Headers of a typical documentation site, so that they are part of the measured size.
HEADERS = {
    "Date": "Fri, 02 Jan 2026 03:04:05 GMT", "Content-Type": "text/html; charset=utf-8",
    "Connection": "keep-alive", "Server": "nginx", "Vary": "Accept-Encoding",
    "Last-Modified": "Wed, 31 Dec 2025 10:00:00 GMT", "ETag": '"6954f1a0-1c2d4"',
    "Cache-Control": "max-age=600", "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "X-Content-Type-Options": "nosniff", "Age": "120", "Via": "1.1 varnish",
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("bodies", type=Path)
    parser.add_argument("--rounds", type=int, default=5, help="Write every body this many times")
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from crawler.policy_and_politeness.robots_policy import RobotsDecision
    from crawler.writer.raw_pages import RawPageWriter
    from tests.http_doubles import fetch_result

    bodies = [body for path in sorted(args.bodies.iterdir()) if (body := path.read_bytes())]
    if not bodies:
        raise SystemExit("The folder holds no bodies")

    def answer(number, status, body):
        url = f"https://docs.example/guide/page-{number}.html"
        return fetch_result(RobotsDecision.ALLOW, "Fetched", url, url, status_code=status, headers=HEADERS, body=body)

    measured = {"original": [], "revisit": []}
    checks = []
    with tempfile.TemporaryDirectory() as folder:
        writer = RawPageWriter(Path(folder))

        def store(kind, fetched, original):
            size = sum(path.stat().st_size for path in Path(folder).iterdir())
            started = time.perf_counter()
            raw = writer.write(fetched, original)
            elapsed = (time.perf_counter() - started) * 1000
            measured[kind].append((elapsed, sum(path.stat().st_size for path in Path(folder).iterdir()) - size))
            return raw

        for _ in range(args.rounds):
            for number, body in enumerate(bodies):
                original = store("original", answer(number, 200, body), None)
                started = time.perf_counter()
                assert writer.can_read(original)
                checks.append((time.perf_counter() - started) * 1000)
                store("revisit", answer(number, 304, b""), original)
        writer.close()

    report = {"pages": len(bodies), "rounds": args.rounds,
              "body_bytes_per_page": round(statistics.mean(map(len, bodies)))}
    for kind, rows in measured.items():
        times, sizes = sorted(row[0] for row in rows), [row[1] for row in rows]
        report[kind] = {"bytes_per_page": round(statistics.mean(sizes)), "bytes_median": round(statistics.median(sizes)),
                        "write_ms_mean": round(statistics.mean(times), 2), "write_ms_median": round(statistics.median(times), 2),
                        "write_ms_p95": round(times[int(len(times) * 0.95)], 2)}
    checks.sort()
    report["check_original"] = {"ms_mean": round(statistics.mean(checks), 2), "ms_median": round(statistics.median(checks), 2),
                                "ms_p95": round(checks[int(len(checks) * 0.95)], 2), "ms_max": round(checks[-1], 2)}
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
