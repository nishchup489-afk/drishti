from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import JSONB

from db.core.base import Base


class CrawlAttempt(Base):
    __tablename__ = "crawl_attempt"

    telemetry: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        Index("ix_crawl_attempt_started_at", "started_at"),
        Index(
            "ix_crawl_attempt_unfinished",
            "crawl_target_id",
            postgresql_where=text("finished_at IS NULL"),
        ),
        CheckConstraint(
            "outcome IS NULL OR outcome IN "
            "('success', 'failed', 'blocked', 'not_modified')",
            name="ck_crawl_attempt_outcome",
        ),
        CheckConstraint(
            "bytes_received >= 0",
            name="ck_crawl_attempt_bytes",
        ),
        CheckConstraint(
            "http_status BETWEEN 100 AND 599",
            name="ck_crawl_attempt_http_status",
        ),
        CheckConstraint(
            "finished_at IS NULL OR finished_at >= started_at",
            name="ck_crawl_attempt_time",
        ),
        CheckConstraint(
            "num_nulls(warc_file, warc_offset, warc_length) IN (0, 3)",
            name="ck_crawl_attempt_warc_pointer",
        ),
        Index(
            "ix_crawl_attempt_target_started",
            "crawl_target_id",
            "started_at",
        ),
        # Finds all records of one WARC file, for `drishti raw clean`
        Index(
            "ix_crawl_attempt_warc_file",
            "warc_file",
            postgresql_where=text("warc_file IS NOT NULL"),
        ),
    )

    # Unique attempt ID
    id: Mapped[int] = mapped_column(
        BigInteger,
        Identity(),
        primary_key=True,
    )

    # Target being fetched
    crawl_target_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("crawl_target.id"),
        nullable=False,
    )

    # Attempt start time
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    # Attempt completion time
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # HTTP response status
    http_status: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    # Attempt outcome
    outcome: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    # Error description
    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    # Response body size in bytes
    bytes_received: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
    )

    # WARC record of this visit: file name in the WARC folder, first byte, byte count
    warc_file: Mapped[str | None] = mapped_column(Text, nullable=True)
    warc_offset: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    warc_length: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    # Digest of the page body, "sha256:<base32>"; a revisit repeats its original's
    payload_digest: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Set on a revisit record: the attempt that stored the original it refers to
    warc_refers_to_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("crawl_attempt.id", name="fk_crawl_attempt_warc_refers_to"),
        nullable=True,
    )
