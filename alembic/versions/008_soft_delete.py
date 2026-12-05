"""add soft-delete column to workloads

Revision ID: 008
Revises: 007
Create Date: 2026-12-05 12:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

revision = "008"
down_revision = "007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # IF NOT EXISTS: safe for DBs already patched with manual ALTER TABLE
    op.execute(
        "ALTER TABLE workloads ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMP WITH TIME ZONE"
    )


def downgrade() -> None:
    op.drop_column("workloads", "deleted_at")
