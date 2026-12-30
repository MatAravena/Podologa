"""add citas.calendar_pendiente (rescheduled, but the Google event hasn't moved yet)

Revision ID: 017
Revises: 016
Create Date: 2026-12-30
"""
from alembic import op
import sqlalchemy as sa

revision = '017'
down_revision = '016'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'citas',
        sa.Column('calendar_pendiente', sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column('citas', 'calendar_pendiente')
