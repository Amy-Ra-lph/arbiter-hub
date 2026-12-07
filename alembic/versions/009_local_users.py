"""add local_users table for standalone mode

Revision ID: 009
Revises: 008
Create Date: 2026-12-06 12:00:00.000000

"""

from alembic import op

revision = "009"
down_revision = "008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Only used when ARBITER_IDP_TYPE=local; safe to create unconditionally.
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS local_users (
            id UUID PRIMARY KEY,
            username VARCHAR(255) NOT NULL UNIQUE,
            password_hash VARCHAR(255) NOT NULL,
            scopes VARCHAR(1024) NOT NULL DEFAULT '',
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now()
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS local_users")
