"""replayed versions

Revision ID: d3f6b8c02e95
Revises: c5e8a13b7d24
Create Date: 2026-12-28 20:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd3f6b8c02e95'
down_revision: Union[str, Sequence[str], None] = 'c5e8a13b7d24'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add both columns. PostgreSQL does not rewrite the table for a constant default."""
    op.add_column('document_version', sa.Column(
        'replayed', sa.Boolean(), server_default=sa.text('false'), nullable=False))
    op.add_column('document_version', sa.Column('confirmed_extractor_version', sa.Integer(), nullable=True))


def downgrade() -> None:
    """Drop the columns. The versions stay, but nothing says which ones a replay made."""
    op.drop_column('document_version', 'confirmed_extractor_version')
    op.drop_column('document_version', 'replayed')
