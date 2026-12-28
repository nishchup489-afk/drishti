"""index attempts by warc file

Revision ID: b7d2c9e41f06
Revises: 4c1e7a9d2b60
Create Date: 2026-12-28 04:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b7d2c9e41f06'
down_revision: Union[str, Sequence[str], None] = '4c1e7a9d2b60'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Let a cleanup find the records of one WARC file without reading every attempt."""
    op.create_index(
        'ix_crawl_attempt_warc_file', 'crawl_attempt', ['warc_file'],
        postgresql_where=sa.text('warc_file IS NOT NULL'),
    )


def downgrade() -> None:
    op.drop_index('ix_crawl_attempt_warc_file', table_name='crawl_attempt')
