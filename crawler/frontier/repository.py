"""
Receive a database session and one validated target.
Convert the Pydantic object into a dictionary using model_dump().
Build a PostgreSQL INSERT statement using insert(CrawlTarget).
On a duplicate (source_id, normalized_url), raise the existing queued
target's priority by INLINK_PRIORITY_BOOST instead of inserting it again.
Return how many rows were newly inserted (boosts are not counted).
"""




from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy import func, literal_column, select

from db.models.crawler_frontier import CrawlTarget
from db.models.source import Source
from db.schemas.crawler_frontier import CrawlTargetCreate
from crawler.frontier.scope import CrawlScope, DEFAULT_MAX_PAGES


BATCH_SIZE = 500

# Each repeat discovery of an already-queued URL adds this to its priority: a
# cheap stand-in for Nutch's OPIC, where pages many others link to rise.
# Path classes in calculate_priority() are 10 apart, so ten extra inlinks lift
# a page one class.
INLINK_PRIORITY_BOOST = 1


async def enqueue_targets(
    session: AsyncSession,
    targets: list[CrawlTargetCreate],
    *,
    max_pages: int = DEFAULT_MAX_PAGES,
) -> int:
    """
    Insert multiple crawl targets into PostgreSQL.

    - Processes targets in batches of 500.
    - A duplicate (source_id, normalized_url) raises the queued row's
      priority by INLINK_PRIORITY_BOOST in the same statement.
    - Returns the number of newly inserted targets.
    - Transaction management belongs to the caller.
        """
    if not targets:
        return 0
    if type(max_pages) is not int or max_pages < 1:
        raise ValueError("max_pages must be a positive integer")

    # Deduplicate while preserving the first occurrence.
    unique_targets = {}

    for target in targets:
        key = (target.source_id, target.normalized_url)
        unique_targets.setdefault(key, target)

    # Sort by the same key used by the database uniqueness constraint.
    ordered_targets = [
        unique_targets[key]
        for key in sorted(unique_targets)
    ]

    bounded_targets = []
    for source_id in sorted({target.source_id for target in ordered_targets}):
        # All enqueue callers share this transaction lock, including separate workers.
        await session.execute(select(func.pg_advisory_xact_lock(
            func.hashtextextended(f"frontier-source:{source_id}", 0)
        )))
        candidates = [target for target in ordered_targets if target.source_id == source_id]
        # Config, page count and already-known URLs in one read, taken after
        # the lock so the count cannot go stale before the insert (ADR-0056).
        count = (
            select(func.count(CrawlTarget.id))
            .where(CrawlTarget.source_id == source_id)
            .scalar_subquery()
        )
        known = (
            select(func.array_agg(CrawlTarget.normalized_url))
            .where(
                CrawlTarget.source_id == source_id,
                CrawlTarget.normalized_url.in_([target.normalized_url for target in candidates]),
            )
            .scalar_subquery()
        )
        state = (await session.execute(
            select(Source.config, count, known).where(Source.id == source_id)
        )).one_or_none()
        if state is None or state[0] is None:
            raise ValueError(f"Source {source_id} does not exist")
        config, count, known_urls = state
        source_limit = min(max_pages, CrawlScope.from_config(config).max_pages)
        remaining = max(0, source_limit - count)
        existing = set(known_urls or ())
        # Known URLs cost no budget: they go through the upsert only to be
        # boosted, even when the source is full. New URLs get what is left.
        new = [target for target in candidates if target.normalized_url not in existing][:remaining]
        kept = existing | {target.normalized_url for target in new}
        bounded_targets.extend(target for target in candidates if target.normalized_url in kept)
    ordered_targets = bounded_targets

    inserted_count = 0

    for start in range(0, len(ordered_targets), BATCH_SIZE):
        batch = ordered_targets[start:start + BATCH_SIZE]

        dataset = [
            target.model_dump()
            for target in batch
        ]

        stmt = insert(CrawlTarget).values(dataset)
        stmt = (
            stmt.on_conflict_do_update(
                index_elements=[
                    CrawlTarget.source_id,
                    CrawlTarget.normalized_url,
                ],
                # Only priority changes: state, schedule, lease and failures
                # are untouched, so a boost never re-queues anything. Leased,
                # blocked and disabled rows are not boosted, and a page that
                # links to itself does not boost itself.
                set_={"priority": CrawlTarget.priority + INLINK_PRIORITY_BOOST},
                where=(CrawlTarget.state == "queued")
                & CrawlTarget.id.is_distinct_from(stmt.excluded.discovered_from_id),
            )
            # xmax is 0 only on a freshly inserted row, not on an updated one.
            .returning(literal_column("crawl_target.xmax = 0"))
        )

        result = await session.execute(stmt)
        inserted_count += sum(1 for inserted in result.scalars().all() if inserted)

    return inserted_count


async def enqueue_target(session: AsyncSession, target: CrawlTargetCreate) -> bool:
    """Single-target compatibility entry point; uses the same source budget."""
    return bool(await enqueue_targets(session, [target]))
