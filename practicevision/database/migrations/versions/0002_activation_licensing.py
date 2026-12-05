"""Add activation licenses, bound devices, and audit events tables.

Revision ID: 0002_activation_licensing
Revises: 0001_initial_schema
Create Date: 2026-12-06 01:25:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_activation_licensing"
down_revision: str | Sequence[str] | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "activation_licenses",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("key_prefix", sa.String(length=24), nullable=False),
        sa.Column("key_hash", sa.String(length=128), nullable=False),
        sa.Column("key_salt", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("max_devices", sa.Integer(), nullable=False),
        sa.Column("issued_by_user_id", sa.String(length=36), nullable=True),
        sa.Column("assigned_username", sa.String(length=100), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["issued_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key_hash"),
    )
    op.create_index("ix_activation_licenses_key_prefix", "activation_licenses", ["key_prefix"])
    op.create_index("ix_activation_licenses_status", "activation_licenses", ["status"])
    op.create_index("ix_activation_licenses_expires_at", "activation_licenses", ["expires_at"])
    op.create_index(
        "ix_activation_licenses_status_expires",
        "activation_licenses",
        ["status", "expires_at"],
    )

    op.create_table(
        "activation_devices",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("license_id", sa.String(length=36), nullable=False),
        sa.Column("device_id", sa.String(length=128), nullable=False),
        sa.Column("device_label", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["license_id"], ["activation_licenses.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("license_id", "device_id", name="uq_activation_license_device"),
    )
    op.create_index("ix_activation_devices_license_id", "activation_devices", ["license_id"])
    op.create_index("ix_activation_devices_device_id", "activation_devices", ["device_id"])

    op.create_table(
        "activation_audit_events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("license_id", sa.String(length=36), nullable=True),
        sa.Column("actor_user_id", sa.String(length=36), nullable=True),
        sa.Column("device_id", sa.String(length=128), nullable=True),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("detail_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["license_id"], ["activation_licenses.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_activation_audit_events_license_id",
        "activation_audit_events",
        ["license_id"],
    )
    op.create_index(
        "ix_activation_audit_events_event_type",
        "activation_audit_events",
        ["event_type"],
    )
    op.create_index(
        "ix_activation_audit_events_created_at",
        "activation_audit_events",
        ["created_at"],
    )
    op.create_index(
        "ix_activation_audit_license_created",
        "activation_audit_events",
        ["license_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_activation_audit_license_created", table_name="activation_audit_events")
    op.drop_index("ix_activation_audit_events_created_at", table_name="activation_audit_events")
    op.drop_index("ix_activation_audit_events_event_type", table_name="activation_audit_events")
    op.drop_index("ix_activation_audit_events_license_id", table_name="activation_audit_events")
    op.drop_table("activation_audit_events")

    op.drop_index("ix_activation_devices_device_id", table_name="activation_devices")
    op.drop_index("ix_activation_devices_license_id", table_name="activation_devices")
    op.drop_table("activation_devices")

    op.drop_index("ix_activation_licenses_status_expires", table_name="activation_licenses")
    op.drop_index("ix_activation_licenses_expires_at", table_name="activation_licenses")
    op.drop_index("ix_activation_licenses_status", table_name="activation_licenses")
    op.drop_index("ix_activation_licenses_key_prefix", table_name="activation_licenses")
    op.drop_table("activation_licenses")
