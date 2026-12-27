# History 1.1 — HTTP validators and content fingerprints

## Why use ETag for revisits?

An `ETag` is an opaque value the server assigns to a particular HTTP representation. Drishti can save it from a response and send it back in `If-None-Match` on a later GET. If the server considers the representation unchanged, it can return `304 Not Modified` without a body. That saves the download and lets Drishti skip parsing and fingerprinting for that attempt. Preserve the tag as received, including its quotes and any `W/` prefix. `If-None-Match` uses weak comparison, so weak ETags work for revalidation. [RFC 9110 on ETags](https://www.rfc-editor.org/rfc/rfc9110.html#section-8.8.3) · [RFC 9110 on If-None-Match](https://www.rfc-editor.org/rfc/rfc9110.html#section-13.1.2)

A Drishti-generated SHA-256 digest of the previous document is only meaningful to Drishti. The server compares `If-None-Match` against the tags it issued. Even a digest of the raw response would only match if it happened to equal the server's tag. Comparing Drishti's own fingerprints requires receiving and processing the new body first, so it cannot save that transfer.

## Where Last-Modified and SHA-256 fit

- **`Last-Modified`** supplies a fallback when a server gives a usable date and no ETag. Send it in `If-Modified-Since`. HTTP dates have one-second resolution and depend on the server's timestamps. When both request conditions are present, `If-None-Match` takes precedence. [RFC 9110 on Last-Modified](https://www.rfc-editor.org/rfc/rfc9110.html#section-8.8.2) · [RFC 9110 on If-Modified-Since](https://www.rfc-editor.org/rfc/rfc9110.html#section-13.1.3)
- **SHA-256** stays in the document pipeline. When a server sends `200 OK`, Drishti can fingerprint the normalized content it extracted and compare it with what it stored. A changed ETag can accompany identical extracted content, for example when the response template changes. The fingerprint also covers ordinary GETs when neither validator is available. [Fingerprint code](../../../crawler/processing/fingerprint.py) · [Document change classification](../../../crawler/worker/jobs/utility.py)

## What was built

December 25, 2026 · Status: done

The validators are stored on the crawl target because the fetcher needs them before a document is parsed or written. A sitemap can produce only links, and one feed can produce several documents. The full rules are in [ADR-0058](../../../docs/fetcher/ADR-0058-conditional-get-validators-on-the-target.md).

1. The worker reads `etag` and `last_modified_at` with the claimed target. [Job](../../../crawler/worker/jobs/jobs.py) · [Target model](../../../db/models/crawler_frontier.py)
2. The coordinator sends them as `If-None-Match` and `If-Modified-Since` on the first hop, never to a redirect target. [Coordinator](../../../crawler/policy_and_politeness/policy_coordinator.py)
3. On `304` the worker skips parsing, updates `last_fetched_at` and records `not_modified`. [Response handling](../../../crawler/worker/jobs/resources.py)
4. On `200` it parses the page. If the content is identical, the SHA-256 fingerprint labels it unchanged and nothing is stored.
5. The finalize transaction saves the validators for the next visit (`_next_validators`). [Finalize](../../../crawler/worker/jobs/utility.py)

The crawler report shows the share of revisits that returned `304`. [Metric definition](../../../docs/monitoring-and-telemetry/overview.md#revisits-that-return-304)

## Cases that needed care

- **Redirects.** The final page's ETag does not belong to the URL Drishti requests next time, so it is not saved.
- **A page that disappears and returns.** A `404` marks its documents unavailable. If the old ETag were kept, the returning page would answer `304`, parsing would be skipped, and the page would stay unavailable. A `404` or `410` clears the validators.
- **Non-ASCII ETags.** HTTPX cannot send them back, so they are treated as missing.

## Measured result

[`fake_web_load.py --recrawl`](../../../tests/benchmarks/fake_web_load.py) crawls a synthetic web, makes every page due again, and crawls the unchanged pages once more. The same workload ran on the Phase 0 commit `969f8dd` and on this change: 400 pages on 40 hosts, 2 workers, PostgreSQL 18 on Windows.

| Second pass | Phase 0 | With conditional GET |
| --- | --- | --- |
| Page responses | 400 | 400 |
| `304` responses | 0 | 400 (100%) |
| Page body bytes | 1,124,680 | 0 |

Every fake page has an ETag and the fake server always honours it, so 100% is the best case. Response headers are not counted. The next section has the share on real sites.

```powershell
$env:BENCH_DATABASE_URL = "postgresql+asyncpg://.../drishti_test"
poetry run python tests/benchmarks/fake_web_load.py --recrawl --hosts 40 --pages 10 --concurrency 20 --workers 2 --seconds 20
```

The benchmark disables every source in the database it uses. Point it only at a disposable one.

## Can the 304 be trusted?

[EXP-0012](../../../docs/fetcher/EXP-0012-trust-in-304-answers.md) revisited 96 pages on 10 real documentation sites. 56 answered `304`, a full download confirmed every one, and the revisit used 81% fewer body bytes. No page changed during the 28 minutes of the test, so it does not show how these sites behave after an edit.

On fake servers that wrongly answer `304`, the stored copy stayed outdated for up to 58.5 of 60 simulated days. [ADR-0059](../../../docs/fetcher/ADR-0059-verify-unchanged-answers-with-full-downloads.md) therefore requires a full download at least every 15 days. It was built with [checklist 1.2](../1.2/raw-page-storage.md).

## Migrations

Revision `8df47c1f3b7c` adds both columns. Revision `88bcc7cf3f97` before it is empty. It stays because a database may already be stamped with it.
