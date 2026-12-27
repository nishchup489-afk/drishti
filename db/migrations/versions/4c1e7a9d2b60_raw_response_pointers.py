"""raw response pointers

Revision ID: 4c1e7a9d2b60
Revises: 8df47c1f3b7c
Create Date: 2026-12-27 05:20:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '4c1e7a9d2b60'
down_revision: Union[str, Sequence[str], None] = '8df47c1f3b7c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add the WARC record of each attempt and the newest full copy of each target."""
    op.add_column('crawl_attempt', sa.Column('warc_file', sa.Text(), nullable=True))
    op.add_column('crawl_attempt', sa.Column('warc_offset', sa.BigInteger(), nullable=True))
    op.add_column('crawl_attempt', sa.Column('warc_length', sa.BigInteger(), nullable=True))
    op.add_column('crawl_attempt', sa.Column('payload_digest', sa.Text(), nullable=True))
    op.add_column('crawl_attempt', sa.Column('warc_refers_to_id', sa.BigInteger(), nullable=True))
    op.create_check_constraint(
        'ck_crawl_attempt_warc_pointer', 'crawl_attempt',
        'num_nulls(warc_file, warc_offset, warc_length) IN (0, 3)',
    )
    op.create_foreign_key(
        'fk_crawl_attempt_warc_refers_to', 'crawl_attempt', 'crawl_attempt',
        ['warc_refers_to_id'], ['id'],
    )
    op.add_column('crawl_target', sa.Column('raw_attempt_id', sa.BigInteger(), nullable=True))
    op.add_column('crawl_target', sa.Column('last_full_fetch_at', sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(
        'fk_crawl_target_raw_attempt', 'crawl_target', 'crawl_attempt',
        ['raw_attempt_id'], ['id'], deferrable=True, initially='DEFERRED',
    )


def downgrade() -> None:
    """Drop the pointers. The WARC files stay on disk."""
    op.drop_constraint('fk_crawl_target_raw_attempt', 'crawl_target', type_='foreignkey')
    op.drop_column('crawl_target', 'last_full_fetch_at')
    op.drop_column('crawl_target', 'raw_attempt_id')
    op.drop_constraint('fk_crawl_attempt_warc_refers_to', 'crawl_attempt', type_='foreignkey')
    op.drop_constraint('ck_crawl_attempt_warc_pointer', 'crawl_attempt', type_='check')
    op.drop_column('crawl_attempt', 'warc_refers_to_id')
    op.drop_column('crawl_attempt', 'payload_digest')
    op.drop_column('crawl_attempt', 'warc_length')
    op.drop_column('crawl_attempt', 'warc_offset')
    op.drop_column('crawl_attempt', 'warc_file')
