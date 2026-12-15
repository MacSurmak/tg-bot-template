"""Add `is_banned` flag to `users` table for universal banning across all auth modes.

Revision ID: 0002_add_user_is_banned
Revises: 0001_initial_core
Create Date: 2026-12-15 16:00:00+00:00
"""

from __future__ import annotations

from typing import Final

import sqlalchemy as sa
from alembic import op

revision: Final[str] = "0002_add_user_is_banned"
down_revision: Final[str] = "0001_initial_core"
branch_labels: Final[str | None] = None
depends_on: Final[str | None] = None


def upgrade() -> None:
    """Adds non-null `is_banned` boolean column and index to `users`."""
    op.add_column(
        "users",
        sa.Column(
            "is_banned",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.create_index("ix_users_is_banned", "users", ["is_banned"], unique=False)


def downgrade() -> None:
    """Drops the `is_banned` index and column from `users`."""
    op.drop_index("ix_users_is_banned", table_name="users")
    op.drop_column("users", "is_banned")
