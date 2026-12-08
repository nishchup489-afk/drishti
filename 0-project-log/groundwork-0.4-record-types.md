# Groundwork 0.4 — Record types

December 7, 2026

The fetch, parse and write stages now pass versioned, immutable records instead of mutable dataclasses and dicts. All four live in one module, [`crawler/records.py`](../crawler/records.py), and every record carries `schema_version`. Codex wrote most of this change, and Claude finished it: the remaining failing tests, the test catalogue and this record.

## The records

| Record | Replaces | Built by | Used by |
| --- | --- | --- | --- |
| `FetchRecord` | `FetchResult` dataclass in `policy_coordinator.py` | `PolicyCoordinator.fetch()` | the worker job, `plan_response()`, `parse_resource()` |
| `ParsedDocument` | the dataclass in `crawler/parser/schemas.py` | the HTML, feed and JSON API parsers | normalization and processing |
| `Version` | the `ProcessedDocument` handed to the writer | `_store_processed_documents()` | `store_document()` |
| `Change` | nothing | `_store_processed_documents()` when content changed | attempt telemetry |

- **Immutable.** Records are frozen Pydantic models with `extra="forbid"`. Metadata is deep-frozen on the way in: mappings become read-only `MappingProxyType`s and lists become tuples, and non-JSON values are refused. Headers on a `FetchRecord` are read-only too. `metadata_dict()` returns a plain, mutable copy for code that has to change it or write it to JSONB.
- **Versioned.** `schema_version` is `Literal[1]` and must be a real integer: `2`, `"1"` and `True` are all rejected. A later version bump adds a new literal, so old records still validate.
- **Validated copies.** Pydantic's `model_copy(update=...)` skips validation, which could put a mutable list back into a frozen record. `_Record.model_copy()` re-validates whenever there is an update.
- **Compatible constructors.** The positional constructors of the former dataclasses still work, and `FetchResult` and `crawler.parser.schemas.ParsedDocument` remain importable as aliases. Callers that used `dataclasses.replace()` on a parsed document now use `model_copy(update=...)`.
- **Fetch time.** `FetchRecord.fetched_at` is set when the response is built. The worker reports it as `fetch_finished_at` and passes it into `Version.fetched_at`. It is not stored in a `document` column yet.
- **Change records.** When the writer stores new content, the attempt's telemetry entry for that document gains a `change`: `{document_id, canonical_url, kind: created | updated, previous_content_hash, content_hash, detected_at, schema_version}`. Unchanged recrawls add none. These records are the seed for Phase 1's history tables, which do not exist yet.

## Behaviour that changed

Bad parser output is now rejected when the record is built, not later in processing. A non-string `body` or code block raises `ValidationError` from the parser, so the processor's `PROCESSING_ERROR` path no longer sees it. Four tests that asserted the old dataclass behaviour were updated, along with their entries in [`tests/test_case.md`](../tests/test_case.md):

- `test_complete_html_pipeline`: metadata lists now come back as tuples.
- `test_does_not_mutate_source_metadata`: compares `source.metadata_dict()`.
- `test_rejects_bad_code_block_types`: expects `ValidationError` from building the record.
- `test_malformed_body_becomes_processing_error` was renamed `test_malformed_body_is_rejected_by_the_record`.

## Tests

[`tests/crawler/test_records.py`](../tests/crawler/test_records.py) checks that each record round-trips through JSON (a binary body as base64), freezes headers and nested metadata, re-validates copies and rejects unsupported schema versions. `test_unchanged_recrawl_counts_fetch_but_no_document_write` in the Postgres pipeline tests checks that a first write records a `created` change and an unchanged recrawl records none.

Full suite, with `TEST_DATABASE_URL` set: **771 passed, 37 subtests passed, 0 skipped**. The separately run `test_database_writer.py` passed 9 of 9.
