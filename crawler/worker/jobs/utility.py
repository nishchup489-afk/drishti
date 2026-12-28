from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from sqlalchemy import Integer, Text, and_, column, func, or_, select, update, values
from sqlalchemy.orm import aliased
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from db.models.crawler_frontier import CrawlTarget
from db.models.documents import Document
from db.models.source import Source
from db.schemas.crawler_frontier import CrawlTargetCreate
from crawler.frontier.repository import enqueue_targets
from crawler.frontier.urls import normalize_url
from crawler.frontier.scope import CrawlScope, DEFAULT_MAX_PAGES
from crawler.parser.schemas import ParseResult
from crawler.policy_and_politeness.host_policy import is_allowed_host
from crawler.policy_and_politeness.robots_policy import USER_AGENT
from crawler.processing.normalize.normalize import normalize_document
from crawler.processing.schemas import ProcessingResult, SkipReason
from crawler.records import Change, RawRecord, Version
from crawler.scheduler.priority import calculate_priority
from crawler.scheduler.repository import complete_target, fail_target
from crawler.worker.jobs.schemas import JobOutcome, JobResult, TargetAction
from crawler.worker.jobs.constants import _AGENT_SCOPE, _DIRECTIVE_SPLIT, _RETRY_AFTER_CAP_SECONDS
from crawler.writer.attempts import finish_attempt
from crawler.writer.documents import is_structured_record, page_owned, store_documents
from crawler.worker.telemetry import event


def _parse_last_modified(value: str | None) -> datetime | None:
    if not value:
        return None

    try:
        parsed = parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def _header(headers: Mapping[str, str], name: str) -> str | None:
    """Response headers are case-insensitive."""
    return next((value for key, value in headers.items() if key.casefold() == name.casefold()),
                None)


def _x_robots_directives(headers: Mapping[str, str]) -> tuple[str, ...]:
    """Read noindex/nofollow/none from unscoped or own-bot X-Robots-Tag.

    This is an MVP directive parser, not a complete X-Robots-Tag implementation.
    A comma-separated agent scope is carried to following tokens.
    """
    raw = _header(headers, "x-robots-tag")
    if not raw:
        return ()

    own_bot = USER_AGENT.split("/", 1)[0].casefold()
    scope: str | None = None
    found: list[str] = []
    for clause in raw.split(","):
        clause = clause.strip().casefold()
        if not clause:
            continue
        match = _AGENT_SCOPE.fullmatch(clause)
        if match:
            scope, clause = match.groups()
        if scope not in (None, own_bot, "*"):
            continue
        for directive in _DIRECTIVE_SPLIT.split(clause):
            if directive in {"noindex", "nofollow", "none"}:
                found.append(directive)
    return tuple(dict.fromkeys(found))


def _add_x_robots(parsed: ParseResult, headers: Mapping[str, str]) -> ParseResult:
    """Merge response-header directives into parsed-document metadata."""
    directives = _x_robots_directives(headers)
    if not directives:
        return parsed
    updated = []
    for document in parsed.documents:
        metadata = dict(document.metadata)
        existing = metadata.get("robots_directives", ())
        if isinstance(existing, str):
            existing = (existing,)
        if not isinstance(existing, (tuple, list, set, frozenset)):
            existing = ()
        metadata["robots_directives"] = [
            *[value for value in existing if isinstance(value, str)],
            *directives,
        ]
        updated.append(document.model_copy(update={"metadata": metadata}))
    return replace(parsed, documents=tuple(updated))


def _page_nofollow(parsed: ParseResult) -> bool:
    """A page-wide robots nofollow directive prevents link discovery enqueueing."""
    for document in parsed.documents:
        raw = document.metadata.get("robots_directives", ())
        if isinstance(raw, str):
            raw = (raw,)
        if not isinstance(raw, (tuple, list, set, frozenset)):
            continue
        tokens = {
            directive
            for value in raw if isinstance(value, str)
            for directive in _DIRECTIVE_SPLIT.split(value.casefold())
        }
        if tokens & {"nofollow", "none"}:
            return True
    return False


def _create_discovered_targets(
    parsed: ParseResult,
    *,
    target_id: int,
    source_id: int,
    allowed_hosts: tuple[str, ...],
    max_links: int,
    parent_depth: int = 0,
    scope: CrawlScope | None = None,
    target_kind: str = "page",
) -> list[CrawlTargetCreate]:
    """Create only in-scope, followed URL candidates; no DNS/network here."""
    scope = scope or CrawlScope()
    if _page_nofollow(parsed):
        return []

    output: list[CrawlTargetCreate] = []
    seen: set[str] = set()
    for link in parsed.discovered_links:
        if link.nofollow:
            continue
        try:
            normalized = normalize_url(link.url)
        except (ValueError, TypeError):
            continue
        if normalized in seen or not is_allowed_host(normalized, list(allowed_hosts)):
            continue
        is_seed = (target_kind == "sitemap" and link.kind == "page") or (target_kind != "sitemap" and link.kind == "sitemap")
        
        depth = 0 if is_seed else parent_depth + 1
        if depth > scope.max_depth or (link.kind == "page" and not scope.allows(normalized, depth)):
            continue
        # is_seed above only resets depth. A discovered link is never a source
        # seed, so it is ranked by its kind and path, never at seed priority.
        try:
            priority = calculate_priority(normalized, kind=link.kind)
        except ValueError:
            continue
        seen.add(normalized)
        output.append(CrawlTargetCreate(
            source_id=source_id,
            fetch_url=normalized,
            normalized_url=normalized,
            kind=link.kind,
            priority=priority,
            discovered_from_id=target_id,
            depth=depth,
        ))
        if len(output) >= max_links:
            break
    return output


def _noindex_urls(parsed: ParseResult, processed: ProcessingResult) -> set[str]:
    """Remove indexed copies of pages that now explicitly forbid indexing.

    Existing canonical identity hints are included when safely normalized.
    The schema does not currently record full canonical-URL alias history.
    """
    rejected = {s.url for s in processed.skipped if s.reason == SkipReason.NOINDEX}
    urls: set[str] = set()
    for document in parsed.documents:
        # A noindex header on a feed or API response covers that response, so its
        # records are not stored, but the pages they point to stay as they are.
        # WordPress sends noindex on every feed.
        if document.url not in rejected or is_structured_record(document.metadata):
            continue
        try:
            normalized = normalize_document(document)
            urls.update({normalized.url, normalized.canonical_url})
        except (ValueError, TypeError):
            continue
    return urls


async def _mark_missing_resource(session, row, *, target_id, attempt_id, http_status):
    unavailable_ids = (
        await session.scalars(
            update(Document)
            .where(or_(
                # A missing feed says nothing about its articles,
                # and a missing article is gone even if a feed wrote it.
                Document.canonical_url == row.normalized_url,
                and_(Document.last_crawl_target_id == target_id, page_owned()),
            ))
            .values(
                is_available=False,
                unavailable_http_status=http_status,
                unavailable_at=func.coalesce(
                    Document.unavailable_at,
                    func.clock_timestamp(),
                ),
            )
            .returning(Document.id)
        )
    ).all()

    event(session, attempt_id, "STORE", "not_stored", {
        "unavailable_document_ids": unavailable_ids,
        "http_status": http_status,
        "reason": "Documents marked unavailable; indexer owns removal",
    })


async def _apply_noindex(session, parsed, processed):
    noindex = _noindex_urls(parsed, processed)

    if noindex:
        # Lock existing documents in deterministic order.
        unavailable_ids = (
            await session.scalars(
                select(Document.id)
                .where(Document.canonical_url.in_(noindex))
                .order_by(Document.id)
                .with_for_update()
            )
        ).all()

        if unavailable_ids:
            await session.execute(
                update(Document)
                .where(Document.id.in_(unavailable_ids))
                .values(
                    is_available=False,
                    unavailable_http_status=None,
                    unavailable_at=func.coalesce(
                        Document.unavailable_at,
                        func.clock_timestamp(),
                    ),
                )
            )


def _lock_keys_statement(keys: list[str]):
    """Take every advisory lock in one round trip, in the given (sorted) order."""
    key = column("key", Text)
    ordered = values(key, column("position", Integer), name="lock_keys").data(
        [(value, position) for position, value in enumerate(keys)])
    return (select(func.pg_advisory_xact_lock(func.hashtextextended(ordered.c.key, 0)))
            .select_from(ordered).order_by(ordered.c.position))


def _lookup_statement(documents):
    """For each (canonical_url, content_hash): the stored hash at that URL and
    one other document with the same content, in one round trip."""
    incoming = values(column("canonical_url", Text), column("content_hash", Text), name="incoming").data(
        [(d.canonical_url, d.content_hash) for d in documents])
    other = aliased(Document)
    duplicate = (select(other.id)
                 .where(other.content_hash == incoming.c.content_hash,
                        other.canonical_url != incoming.c.canonical_url)
                 .limit(1).scalar_subquery())
    return (select(incoming.c.canonical_url, Document.id.is_not(None), Document.content_hash, duplicate)
            .select_from(incoming)
            .outerjoin(Document, Document.canonical_url == incoming.c.canonical_url))


async def _store_processed_documents(session, processed, *, source_id, target_id, attempt_id, measurements, fetched_at):
    documents_saved = documents_stored = skipped = 0
    documents = processed.documents
    if not documents:
        return documents_saved, documents_stored, skipped
    # Serialize observations of the same identity/hash across workers.
    lock_keys = sorted({key for d in documents for key in
                        ("canonical:" + d.canonical_url, "content:" + d.content_hash)})
    await session.execute(_lock_keys_statement(lock_keys))
    stored_state = {url: (exists, content_hash, duplicate)
                    for url, exists, content_hash, duplicate in await session.execute(_lookup_statement(documents))}
    versions = []
    for document in documents:
        version = Version.model_validate(document)
        if fetched_at is not None:
            version = version.model_copy(update={"fetched_at": fetched_at})
        versions.append(version)
    writes = await store_documents(session, versions, source_id=source_id, crawl_target_id=target_id,
                                   crawl_attempt_id=attempt_id)

    # Replay the batch in order, as the former one-at-a-time loop saw it: a
    # repeated URL sees the earlier write, and content written earlier in the
    # batch counts as a duplicate of a later document with the same hash.
    current = {url: (exists, content_hash) for url, (exists, content_hash, _) in stored_state.items()}
    written_hashes: dict[str, tuple[str, int]] = {}
    for document, version, stored in zip(documents, versions, writes):
        exists, previous_hash = current[document.canonical_url]
        duplicate = stored_state[document.canonical_url][2]
        if duplicate is None:
            earlier = written_hashes.get(document.content_hash)
            if earlier is not None and earlier[0] != document.canonical_url:
                duplicate = earlier[1]
        decision = "unchanged" if exists and previous_hash == document.content_hash else "updated" if exists else "new"
        document_id = stored.document_id
        kept = not stored.content_selected
        if not kept:
            current[document.canonical_url] = (True, document.content_hash)
            written_hashes.setdefault(document.content_hash, (document.canonical_url, document_id))
        if kept:
            decision = "kept_existing"
        event(session, attempt_id, "DEDUP", "duplicate" if duplicate and not kept else decision,
              {"canonical_url": document.canonical_url, "matching_document_id": duplicate,
               "decision": decision, "content_hash": document.content_hash,
               "reason": "Acquisition would replace higher-quality content or revive a removed page" if kept
               else "Matching content at another canonical URL; retained by current writer" if duplicate
               else "Canonical URL content hash comparison"})
        if kept:
            skipped += 1
        else:
            documents_saved += 1
        documents_stored += int(stored.content_changed)
        observation = {"id": document_id, "decision": decision,
                       "duplicate_of": duplicate, "canonical_url": version.canonical_url}
        if stored.content_changed:
            change = Change(
                document_id=document_id,
                canonical_url=version.canonical_url,
                kind="updated" if exists else "created",
                previous_content_hash=previous_hash if exists else None,
                content_hash=version.content_hash,
            )
            observation["change"] = change.model_dump(mode="json", exclude_none=True)
        measurements["documents"].append(observation)
    return documents_saved, documents_stored, skipped


def _next_validators(
    http_status: int | None,
    headers: Mapping[str, str],
    *,
    parsed: bool,
    redirected: bool,
    stored: tuple[str | None, datetime | None],
) -> tuple[str | None, datetime | None] | None:
    """Return the (ETag, Last-Modified) pair to store, or None to keep the stored one.

    The pair must describe the URL we will request next and the content we last
    stored, because a later 304 skips parsing.
    """
    # The documents become unavailable. A 304 could never bring them back.
    if http_status in (404, 410):
        return None, None

    etag = _header(headers, "etag")
    # HTTPX sends header text as ASCII only, so another ETag cannot be sent back.
    if not etag or not etag.isascii():
        etag = None
    last_modified = _parse_last_modified(_header(headers, "last-modified"))

    if http_status == 200 and parsed:
        # After a redirect the headers describe the final URL, not this target's.
        return (None, None) if redirected else (etag, last_modified)
    if http_status == 304 and not redirected:
        # A 304 may leave out validators that did not change.
        return etag or stored[0], last_modified or stored[1]
    return None


async def _transition_target(session, *, action, target_id, expected_lease_until, interval_seconds,
                             retry_after_seconds, validator_updates=None,
                             original_attempt_id=None, full_download=None):
    if action == "complete":
        transitioned = await complete_target(
            session, target_id, expected_lease_until, interval_seconds,
            validator_updates=validator_updates,
            original_attempt_id=original_attempt_id, full_download=full_download,
        )
    elif action == "retry":
        transitioned = await fail_target(
            session, target_id, expected_lease_until,
        )
        if transitioned and retry_after_seconds is not None:
            wait = max(0, min(int(retry_after_seconds), _RETRY_AFTER_CAP_SECONDS))
            await session.execute(
                update(CrawlTarget)
                .where(CrawlTarget.id == target_id)
                .values(next_fetch_at=func.greatest(
                    CrawlTarget.next_fetch_at,
                    func.clock_timestamp() + func.make_interval(
                        0, 0, 0, 0, 0, 0, wait
                    ),
                ))
            )
    else:
        transitioned = await session.scalar(
            update(CrawlTarget)
            .where(
                CrawlTarget.id == target_id,
                CrawlTarget.state == "leased",
                CrawlTarget.lease_until == expected_lease_until,
                CrawlTarget.lease_until > func.clock_timestamp(),
            )
            .values(
                state="blocked" if action == "block" else "disabled",
                lease_until=None,
            )
            .returning(CrawlTarget.id)
        ) is not None
    return transitioned


async def _finalize(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    target_id: int,
    source_id: int,
    expected_lease_until: datetime,
    attempt_id: int,
    action: TargetAction,
    outcome: JobOutcome,
    message: str,
    http_status: int | None,
    body_bytes: int,
    retry_after_seconds: float | None,
    interval_seconds: int,
    parsed: ParseResult | None,
    processed: ProcessingResult | None,
    targets: list[CrawlTargetCreate],
    elapsed: float,
    measurements: dict | None = None,
    max_pages: int = DEFAULT_MAX_PAGES,
    fetched_at: datetime | None = None,
    events: tuple = (),
    response_headers: Mapping[str, str] | None = None,
    redirected: bool = False,
    raw: RawRecord | None = None,
) -> JobResult:
    """Atomically transition the target and persist all related job output.

    Lease ownership is checked twice: first with FOR UPDATE, then inside
    scheduler's conditional UPDATE. If it was lost, no documents/links write.
    """
    documents_saved = documents_stored = 0
    links_enqueued = 0
    skipped = len(processed.skipped) if processed else 0
    discovered = len(parsed.discovered_links) if parsed else 0
    storage_started = time.perf_counter()
    measurements = dict(measurements or {})
    measurements["documents"] = []
    measurements["documents_stored"] = 0

    async with session_factory() as session:
        # Events are queued as the transaction runs and flushed together at
        # commit, not one INSERT per query that would autoflush (ADR-0056).
        # This session is local to finalize, so nothing else sees the setting.
        session.autoflush = False
        async with session.begin():
            # Lock the target, read the clock and the source switch in one statement.
            head = (await session.execute(
                select(CrawlTarget, func.clock_timestamp(), Source.is_enabled)
                .join(Source, Source.id == CrawlTarget.source_id)
                .where(CrawlTarget.id == target_id)
                .with_for_update(of=CrawlTarget)
            )).one_or_none()
            row, database_now, enabled = head if head is not None else (None, None, None)
            # Progress events held back from the fetch, with their real times.
            for stage, event_outcome, details, at in events:
                event(session, attempt_id, stage, event_outcome, details, at=at)
            active = (
                row is not None
                and row.source_id == source_id
                and row.state == "leased"
                and row.lease_until == expected_lease_until
                and row.lease_until is not None
                and row.lease_until > database_now
            )
            if active:
                # A source may have been disabled during the HTTP request.
                if not enabled:
                    action = "disable"
                    outcome = "disabled"
                    message = "Source was disabled while job was running"
                    parsed = None
                    processed = None
                    targets = []

            if not active:
                measurements.update(result="stale", reason="Lease lost or expired; output discarded")
                event(session, attempt_id, "FINALIZE", "stale", {"reason": "Lease lost or expired; output discarded"})
                # The attempt belongs to this job, so it is safe to finish.
                # No document/URL writes are made after losing the lease.
                await finish_attempt(
                    session, attempt_id, "failed", http_status=http_status,
                    bytes_received=body_bytes,
                    error_message="Lease lost or expired; discarded stale crawl result",
                    telemetry=measurements,
                )
                return JobResult(
                    target_id=target_id, attempt_id=attempt_id, outcome="stale",
                    http_status=http_status, message="Lease expired or was reassigned",
                    duration_seconds=elapsed,
                )

            # The target is row-locked. Validate/transition it before the writes.
            validator_updates = refers_to_id = None
            if action == "complete" and row is not None:
                validator_updates = _next_validators(
                    http_status, response_headers or {}, parsed=processed is not None,
                    redirected=redirected, stored=(row.etag, row.last_modified_at),
                )
                if raw is not None and raw.revisit:
                    refers_to_id = row.raw_attempt_id
            if http_status == 304:
                # Without a readable original, the next visit must download the page.
                full_download = None if raw is not None else False
            else:
                full_download = True if raw is not None else None
            transitioned = await _transition_target(
                session, action=action, target_id=target_id,
                expected_lease_until=expected_lease_until, interval_seconds=interval_seconds,
                retry_after_seconds=retry_after_seconds,
                validator_updates=validator_updates,
                original_attempt_id=attempt_id if raw is not None and not raw.revisit else None,
                full_download=full_download)

            if not transitioned:
                measurements.update(result="stale", reason="Lease expired before target transition")
                event(session, attempt_id, "FINALIZE", "stale", {"reason": "Lease expired before target transition"})
                await finish_attempt(
                    session, attempt_id, "failed", http_status=http_status,
                    bytes_received=body_bytes,
                    error_message="Lease expired before target transition",
                    telemetry=measurements,
                )
                return JobResult(
                    target_id=target_id, attempt_id=attempt_id, outcome="stale",
                    http_status=http_status,
                    message="Lease expired before completion",
                    duration_seconds=elapsed,
                )

            if action == "complete" and http_status in (404, 410):
                await _mark_missing_resource(session, row, target_id=target_id,
                                             attempt_id=attempt_id, http_status=http_status)

            if action == "complete" and parsed is not None and processed is not None:
                await _apply_noindex(session, parsed, processed)

                documents_saved, documents_stored, kept_existing = await _store_processed_documents(
                    session, processed, source_id=source_id, target_id=target_id,
                    attempt_id=attempt_id, measurements=measurements, fetched_at=fetched_at)
                skipped += kept_existing
                if targets:
                    links_enqueued = await enqueue_targets(session, targets, max_pages=max_pages)

            measurements.update(stored=documents_saved, documents_stored=documents_stored,
                                links_discovered=discovered,
                                links_enqueued=links_enqueued, storage_ms=round((time.perf_counter() - storage_started) * 1000, 2),
                                result=outcome, reason=message, target_action=action)
            event(session, attempt_id, "STORE", "persisted" if documents_saved else "not_stored",
                  {"documents": measurements["documents"], "duration_ms": measurements["storage_ms"], "reason": message})
            if parsed is not None:
                event(session, attempt_id, "DISCOVER", "complete", {"discovered": discovered, "enqueued": links_enqueued})
            event(session, attempt_id, "FINALIZE", outcome, {"reason": message, "action": action})

            # All operations above use this same transaction. Errors roll back
            # target transition, documents, link insertions and attempt update.
            done = await finish_attempt(
                session, attempt_id,
                outcome if outcome in {"success", "failed", "blocked", "not_modified"} else "blocked",
                http_status=http_status,
                bytes_received=body_bytes,
                error_message=message if outcome not in {"success", "not_modified"} else None,
                telemetry=measurements,
                raw=raw if action == "complete" else None, raw_refers_to_id=refers_to_id,
            )
            if not done:
                raise RuntimeError(f"Attempt {attempt_id} missing or already finished")

    return JobResult(
        target_id=target_id,
        attempt_id=attempt_id,
        outcome=outcome,
        http_status=http_status,
        documents_saved=documents_saved,
        documents_skipped=skipped,
        links_discovered=discovered,
        links_enqueued=links_enqueued,
        message=message,
        duration_seconds=elapsed,
    )

