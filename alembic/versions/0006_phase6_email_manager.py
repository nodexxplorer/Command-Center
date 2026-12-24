"""Phase 6 email manager: email_messages (summaries/metadata only) and email_drafts tables.

Revision ID: 0006_phase6_email_manager
Revises: 0005_phase5_second_brain
Create Date: 2026-12-24
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_phase6_email_manager"
down_revision: str | None = "0005_phase5_second_brain"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "email_messages",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("gmail_message_id", sa.String(length=120), nullable=False),
        sa.Column("thread_id", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("sender", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("subject", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("category", sa.String(length=32), nullable=False, server_default="for_information"),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "suggestions_json",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("skipped_by_rule", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "has_attachments_skipped",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("is_replied", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("gmail_message_id"),
    )
    op.create_index(
        "ix_email_messages_category_received",
        "email_messages",
        ["category", "received_at"],
        unique=False,
    )
    op.create_index("ix_email_messages_thread_id", "email_messages", ["thread_id"], unique=False)

    op.create_table(
        "email_drafts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("gmail_draft_id", sa.String(length=120), nullable=True),
        sa.Column("thread_id", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("recipient", sa.String(length=300), nullable=False),
        sa.Column("subject", sa.String(length=500), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("approved_hash", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("approval_request_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("email_drafts")
    op.drop_index("ix_email_messages_thread_id", table_name="email_messages")
    op.drop_index("ix_email_messages_category_received", table_name="email_messages")
    op.drop_table("email_messages")
