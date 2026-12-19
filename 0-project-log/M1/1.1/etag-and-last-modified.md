# History 1.1 — HTTP validators and content fingerprints

## Why use ETag for revisits?

An `ETag` is an opaque value the server assigns to a particular HTTP representation. Drishti can save it from a response and send it back in `If-None-Match` on a later GET. If the server considers the representation unchanged, it can return `304 Not Modified` without a body. That saves the download and lets Drishti skip parsing and fingerprinting for that attempt. Preserve the tag as received, including its quotes and any `W/` prefix. `If-None-Match` uses weak comparison, so weak ETags work for revalidation. [RFC 9110 on ETags](https://www.rfc-editor.org/rfc/rfc9110.html#section-8.8.3) · [RFC 9110 on If-None-Match](https://www.rfc-editor.org/rfc/rfc9110.html#section-13.1.2)

A Drishti-generated SHA-256 digest of the previous document is only meaningful to Drishti. The server compares `If-None-Match` against the tags it issued. Even a digest of the raw response would only match if it happened to equal the server's tag. Comparing Drishti's own fingerprints requires receiving and processing the new body first, so it cannot save that transfer.

## Where Last-Modified and SHA-256 fit

- **`Last-Modified`** supplies a fallback when a server gives a usable date and no ETag. Send it in `If-Modified-Since`. HTTP dates have one-second resolution and depend on the server's timestamps. When both request conditions are present, `If-None-Match` takes precedence. [RFC 9110 on Last-Modified](https://www.rfc-editor.org/rfc/rfc9110.html#section-8.8.2) · [RFC 9110 on If-Modified-Since](https://www.rfc-editor.org/rfc/rfc9110.html#section-13.1.3)
- **SHA-256** stays in the document pipeline. When a server sends `200 OK`, Drishti can fingerprint the normalized content it extracted and compare it with what it stored. A changed ETag can accompany identical extracted content, for example when the response template changes. The fingerprint also covers ordinary GETs when neither validator is available. [Fingerprint code](../../../crawler/processing/fingerprint.py) · [Document change classification](../../../crawler/worker/jobs/utility.py)

## Storage and implementation status

Store the validators on the crawl target because the fetcher needs them before a document is parsed or written. A sitemap can produce only links, and one feed can produce multiple documents. Validators belong to the fetched URL and representation, so a validator learned after a redirect belongs to the final URL and should only be reused for a matching representation. The target model currently has `etag` and `last_modified_at` fields in progress. The worker already recognizes `304` as `not_modified`. Capturing validators from responses and sending them on revisits are tracked in the checklist. [Target model](../../../db/models/crawler_frontier.py) · [Worker response handling](../../../crawler/worker/jobs/resources.py) · [Conditional GET checklist](../../../CHECKLIST.md#11-conditional-get)
