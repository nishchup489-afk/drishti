# History 1.4 — Page versions

December 28, 2026 · Status: done.

## What was built

Drishti keeps the text of every version of a page. [ADR-0061](../../../docs/document-writer/ADR-0061-keep-every-version-of-a-pages-text.md) has the rules and the reasons.

1. The table `document_version` holds one row per text. `document` still holds the newest one. [Model](../../../db/models/document_version.py)
2. Finalize saves a version when a page is new or its text changed, in the same transaction as the document. [Writer](../../../crawler/writer/documents.py)
3. Each new version stores which extractor made it. [Constant](../../../crawler/processing/processing.py)
4. The migration copies every existing document as its version 1. [Migration](../../../db/migrations/versions/c5e8a13b7d24_document_versions.py)
5. `drishti versions <url>` lists the versions and says whether the original is still stored. [Lookup](../../../crawler/page_versions.py)

## Measured result

Finalize takes 0.8 to 0.9 ms longer for a new or changed page, about 6%. An unchanged page costs the same as before. At full load, with only new pages, the crawler was 1% slower, which is within the noise.

A version takes 6 to 8 KB on disk for a page with 12.7 KB of text. **A page that shows a new date on every visit costs that much on every visit.**

The migration of 100,000 documents and 1,000,000 attempts took 12 seconds and 813 MB.

## Differences from the checklist

- No `previous_version_id`: the previous version has the next lower number.
- The raw-storage pointer is the attempt. `drishti raw clean` moves records, and a copied position would go stale.
- `extractor_version` is on versions, not on `document`. The checklist asks for both in 1.3.

## Cases that needed care

- **The writer only knows that something changed.** That includes the author or a date. The insert therefore compares the hash with the newest version.
- **Two writers could take the same number.** The row lock of the upsert lasts until commit, and the insert is a new statement, so it sees the version of the first writer.
- **Building the statement cost more than running it.** SQLAlchemy built it again for every page. Now it is built once and takes arrays as parameters, which cut it from 1.0 ms to 0.4 ms.
- **The date of an old document is not always known.** If no visit certainly brought the text, the date means "the page had this text by then".
- **A cleanup moves originals.** The version refers to the visit, so it still finds them.

## Migration

Revision `c5e8a13b7d24`. Stop the crawlers, make a backup, run `poetry run alembic upgrade head`, then start the crawlers with the new code. Downgrading deletes all older texts.
