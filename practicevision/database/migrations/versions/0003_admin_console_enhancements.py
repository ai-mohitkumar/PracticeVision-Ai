"""Add admin console columns for user activity, license notes/validation, and audit targets.

Revision ID: 0003_admin_console_enhancements
Revises: 0002_activation_licensing
Create Date: 2026-12-06 01:55:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_admin_console_enhancements"
down_revision: str | Sequence[str] | None = "0002_activation_licensing"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(sa.Column("last_active_at", sa.DateTime(timezone=True), nullable=True))

    with op.batch_alter_table("activation_licenses") as batch_op:
        batch_op.add_column(sa.Column("notes", sa.Text(), nullable=True))
        batch_op.add_column(
            sa.Column("last_validated_at", sa.DateTime(timezone=True), nullable=True)
        )

    with op.batch_alter_table("activation_audit_events") as batch_op:
        batch_op.add_column(sa.Column("target_id", sa.String(length=128), nullable=True))
        batch_op.add_column(
            sa.Column(
                "result",
                sa.String(length=32),
                nullable=False,
                server_default="success",
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("activation_audit_events") as batch_op:
        batch_op.drop_column("result")
        batch_op.drop_column("target_id")

    with op.batch_alter_table("activation_licenses") as batch_op:
        batch_op.drop_column("last_validated_at")
        batch_op.drop_column("notes")

    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_column("last_active_at")
