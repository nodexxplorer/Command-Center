"""Phase 1 foundation: action_logs and system_state tables.

Revision ID: 0001_phase1_foundation
Revises:
Create Date: 2026-12-22
"""
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_phase1_foundation"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "action_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("action", sa.String(length=120), nullable=False),
        sa.Column("actor", sa.String(length=80), nullable=False, server_default="system"),
        sa.Column("source", sa.String(length=80), nullable=False, server_default="internal"),
        sa.Column("decision", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "triggered_by_untrusted_content",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("dry_run", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "payload_summary",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_action_logs_created_at", "action_logs", ["created_at"], unique=False)
    op.create_index(
        "ix_action_logs_action_decision",
        "action_logs",
        ["action", "decision"],
        unique=False,
    )

    op.create_table(
        "system_state",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "kill_switch_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "dry_run_mode",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column("pause_reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("updated_by", sa.String(length=80), nullable=False, server_default="system"),
        sa.Column("last_worker_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )

    now = datetime.now(UTC)
    system_state_table = sa.table(
        "system_state",
        sa.column("id", sa.Integer),
        sa.column("kill_switch_enabled", sa.Boolean),
        sa.column("dry_run_mode", sa.Boolean),
        sa.column("pause_reason", sa.Text),
        sa.column("updated_by", sa.String),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    op.bulk_insert(
        system_state_table,
        [
            {
                "id": 1,
                "kill_switch_enabled": False,
                "dry_run_mode": True,
                "pause_reason": "",
                "updated_by": "migration",
                "created_at": now,
                "updated_at": now,
            }
        ],
    )


def downgrade() -> None:
    op.drop_table("system_state")
    op.drop_index("ix_action_logs_action_decision", table_name="action_logs")
    op.drop_index("ix_action_logs_created_at", table_name="action_logs")
    op.drop_table("action_logs")
