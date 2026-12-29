"""change table

Revision ID: e7a4c1d90b36
Revises: d3f6b8c02e95
Create Date: 2026-12-29 18:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e7a4c1d90b36'
down_revision: Union[str, Sequence[str], None] = 'd3f6b8c02e95'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create the empty table. The indexer fills it, also for versions that exist already."""
    op.create_table(
        'change',
        sa.Column('document_id', sa.BigInteger(), nullable=False),
        sa.Column('to_version', sa.Integer(), nullable=False),
        sa.Column('from_version', sa.Integer(), nullable=False),
        sa.Column('detected_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('crawl_target_id', sa.BigInteger(), nullable=True),
        sa.Column('kind', sa.Text(), nullable=False),
        sa.Column('lines_added', sa.Integer(), nullable=False),
        sa.Column('lines_removed', sa.Integer(), nullable=False),
        sa.Column('noise', sa.ARRAY(sa.Text()), server_default=sa.text("'{}'"), nullable=False),
        sa.Column('rules_version', sa.Integer(), nullable=False),
        sa.CheckConstraint('from_version = to_version - 1', name='ck_change_neighbours'),
        sa.CheckConstraint("kind IN ('real', 'small', 'parser', 'unsure')", name='ck_change_kind'),
        sa.ForeignKeyConstraint(['crawl_target_id'], ['crawl_target.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['document_id', 'from_version'], ['document_version.document_id', 'document_version.version_no'],
                                name='fk_change_from_version', ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['document_id', 'to_version'], ['document_version.document_id', 'document_version.version_no'],
                                name='fk_change_to_version', ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('document_id', 'to_version'),
    )


def downgrade() -> None:
    """Drop the table. Nothing is lost, because every row can be computed again."""
    op.drop_table('change')
