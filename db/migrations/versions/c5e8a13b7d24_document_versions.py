"""document versions

Revision ID: c5e8a13b7d24
Revises: b7d2c9e41f06
Create Date: 2026-12-28 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'c5e8a13b7d24'
down_revision: Union[str, Sequence[str], None] = 'b7d2c9e41f06'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add the table and copy the text of each document as its version 1."""
    op.create_table(
        'document_version',
        sa.Column('id', sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column('document_id', sa.BigInteger(), nullable=False),
        sa.Column('version_no', sa.Integer(), nullable=False),
        sa.Column('fetched_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('content_hash', sa.Text(), nullable=False),
        sa.Column('title', sa.Text(), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('body', sa.Text(), nullable=True),
        sa.Column('metadata', postgresql.JSONB(), nullable=False),
        sa.Column('extractor_version', sa.Integer(), nullable=True),
        sa.Column('crawl_attempt_id', sa.BigInteger(), nullable=True),
    )
    # No crawler may change a document between the copy and the end of the migration.
    op.execute("LOCK TABLE document IN SHARE ROW EXCLUSIVE MODE")
    # An attempt certainly brought the stored text if it recorded that it changed this
    # document to this hash. If the text went away and came back, the newest one counts.
    # Then the time of its download is known. Otherwise updated_at is the best date:
    # the document had this text by then, and it may have had it earlier.
    op.execute("""
        INSERT INTO document_version (document_id, version_no, fetched_at, content_hash,
                                      title, description, body, metadata, crawl_attempt_id)
        SELECT d.id, 1, coalesce(origin.fetched_at, d.updated_at), d.content_hash,
               d.title, d.description, d.body,
               d.metadata - 'acquisition_provenance' - 'content_source_id', origin.attempt_id
        FROM document d
        LEFT JOIN (
            SELECT DISTINCT ON (document_id, content_hash) *
            FROM (
                SELECT a.id AS attempt_id, a.finished_at,
                       (a.telemetry ->> 'fetch_finished_at')::timestamptz AS fetched_at,
                       (entry -> 'change' ->> 'document_id')::bigint AS document_id,
                       entry -> 'change' ->> 'content_hash' AS content_hash,
                       entry -> 'change' ->> 'previous_content_hash' AS previous_hash
                FROM crawl_attempt a
                CROSS JOIN LATERAL jsonb_path_query(a.telemetry, '$.documents[*] ? (exists (@.change))') AS entry
                WHERE a.outcome = 'success'
            ) AS change
            -- An equal hash means that only the author, a date or other metadata changed.
            WHERE previous_hash IS DISTINCT FROM content_hash
            ORDER BY document_id, content_hash, finished_at DESC, attempt_id DESC
        ) AS origin ON origin.document_id = d.id AND origin.content_hash = d.content_hash
    """)
    # Filling a table is faster without indexes and foreign keys, so they come last.
    op.create_primary_key('document_version_pkey', 'document_version', ['id'])
    op.create_unique_constraint('uq_document_version_number', 'document_version', ['document_id', 'version_no'])
    op.create_index('ix_document_version_fetched_at', 'document_version', ['fetched_at'])
    op.create_foreign_key(
        'document_version_document_id_fkey', 'document_version', 'document',
        ['document_id'], ['id'], ondelete='CASCADE',
    )
    op.create_foreign_key(
        'document_version_crawl_attempt_id_fkey', 'document_version', 'crawl_attempt',
        ['crawl_attempt_id'], ['id'], ondelete='SET NULL',
    )


def downgrade() -> None:
    """Drop the table. All older texts are lost."""
    op.drop_table('document_version')
