from datetime import datetime

from sqlalchemy import (
    ARRAY, BigInteger, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Integer, Text, text)
from sqlalchemy.orm import Mapped, mapped_column

from db.core.base import Base


class VersionChange(Base):
    """What kind of change lies between two neighbouring versions of a document.

    The texts are in document_version, so the changed lines can be computed at any time.
    """

    __tablename__ = "change"

    __table_args__ = (
        ForeignKeyConstraint(["document_id", "from_version"], ["document_version.document_id", "document_version.version_no"],
                             name="fk_change_from_version", ondelete="CASCADE"),
        ForeignKeyConstraint(["document_id", "to_version"], ["document_version.document_id", "document_version.version_no"],
                             name="fk_change_to_version", ondelete="CASCADE"),
        CheckConstraint("from_version = to_version - 1", name="ck_change_neighbours"),
        CheckConstraint("kind IN ('real', 'small', 'parser', 'unsure')", name="ck_change_kind"),
    )

    # Its index also finds all changes of one document
    document_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    to_version: Mapped[int] = mapped_column(Integer, primary_key=True)
    from_version: Mapped[int] = mapped_column(Integer, nullable=False)

    # When the newer text was downloaded. It stays the same if the row is computed again.
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    # The address whose visit brought the newer text; null if unknown
    crawl_target_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("crawl_target.id", ondelete="SET NULL"), nullable=True)

    # "real": the page changed. "small": only noise, or no changed line. "parser": a replay
    # made the newer text from the same original. "unsure": the page or the parser changed.
    kind: Mapped[str] = mapped_column(Text, nullable=False)

    # Without the lines that are only noise
    lines_added: Mapped[int] = mapped_column(Integer, nullable=False)
    lines_removed: Mapped[int] = mapped_column(Integer, nullable=False)

    # Names of the noise rules that hide a part of the change
    noise: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'"))

    # NOISE_RULES_VERSION that decided the kind. An older one is computed again.
    rules_version: Mapped[int] = mapped_column(Integer, nullable=False)
