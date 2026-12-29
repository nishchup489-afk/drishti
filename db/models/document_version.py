from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Identity, Index, Integer, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from db.core.base import Base


class DocumentVersion(Base):
    """One text that a document has had. The newest version equals the document's text."""

    __tablename__ = "document_version"

    __table_args__ = (
        # Its index also finds all versions of one document
        UniqueConstraint("document_id", "version_no", name="uq_document_version_number"),
        Index("ix_document_version_fetched_at", "fetched_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    document_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("document.id", ondelete="CASCADE"), nullable=False)

    # 1 is the oldest version
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)

    # When the page with this text was downloaded. In a row without an attempt and without
    # an extractor version, which was copied from a document older than this table, it is a
    # time by which the page had this text.
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)

    # As in document, with "headings" and "code_blocks", but without who acquired it
    metadata_: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB, nullable=False)

    # EXTRACTOR_VERSION of the parser that made this text; null if unknown
    extractor_version: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # The newest parser version that read this same text from the original again, in
    # `drishti replay --apply`. Null if none did.
    confirmed_extractor_version: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # True if a replay made this text from the same original as the version before. Then
    # only the parser changed. A change of the page never has this mark.
    replayed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))

    # The visit that brought this text, and its original response; null if unknown
    crawl_attempt_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("crawl_attempt.id", ondelete="SET NULL"), nullable=True)
