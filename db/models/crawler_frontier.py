from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from db.core.base import Base


class CrawlTarget(Base):
    __tablename__ = "crawl_target"

    __table_args__ = (
        CheckConstraint("depth >= 0", name="ck_crawl_target_depth"),
        UniqueConstraint(
            "source_id",
            "normalized_url",
            name="uq_crawl_target_source_url",
        ),
        CheckConstraint(
            "kind IN ('page', 'sitemap', 'rss', 'api')",
            name="ck_crawl_target_kind",
        ),
        CheckConstraint(
            "state IN ('queued', 'leased', 'blocked', 'disabled')",
            name="ck_crawl_target_state",
        ),
        CheckConstraint(
            "failure_count >= 0",
            name="ck_crawl_target_failure_count",
        ),
        Index(
            "ix_crawl_target_frontier",
            "state",
            "next_fetch_at",
            "priority",
        ),
        Index(
            "ix_crawl_target_host_due",
            "host",
            text("priority DESC"),
            "depth",
            "next_fetch_at",
            "id",
            postgresql_where=text("state = 'queued'"),
        ),
        Index(
            "ix_crawl_target_lease",
            "lease_until",
            postgresql_where=text("state = 'leased'"),
        ),
    )

    # Primary Key
    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(),
        primary_key=True,
    )

    # Owning Source
    source_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("source.id"),
        nullable=False,
        index=True,
    )

    # Hostname of normalized_url, maintained by PostgreSQL.
    host: Mapped[str] = mapped_column(
        Text,
        Computed(
            "coalesce(lower(substring(normalized_url from '^[a-z]+://([^/:?#]+)')), '')",
            persisted=True,
        ),
        nullable=False,
    )

    # Actual URL to request
    fetch_url: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    # Normalized URL for deduplication
    normalized_url: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    # Target Type
    depth: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )

    kind: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'page'"),
    )

    # Frontier State
    state: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'queued'"),
    )

    # Fetch Priority
    priority: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )

    # Next Eligible Fetch
    next_fetch_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    # Worker Lease Expiration
    lease_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Consecutive Failures
    failure_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )

    # a server-generated identifier representing a particular version of a web resource.
    etag: Mapped[str | None] = mapped_column(
        Text , nullable=True
    )

    # when the website reports that its content changed.
    last_modified_at : Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True
    )

    # Last Successful/Attempted Fetch
    last_fetched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # The attempt whose WARC record is this page's newest full copy.
    # Checked at commit, so a target and its attempts can be deleted together,
    # but an attempt cannot be deleted while it holds the newest copy.
    raw_attempt_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "crawl_attempt.id",
            name="fk_crawl_target_raw_attempt",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        nullable=True,
    )

    # Last parsed 200. A 304 does not change it. Null forces a full download.
    last_full_fetch_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Parent Discovery Target
    discovered_from_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "crawl_target.id",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
