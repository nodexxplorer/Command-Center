"""Phase 5 second brain: enable pgvector (on PostgreSQL), add memories and memory_chunks tables.

Revision ID: 0005_phase5_second_brain
Revises: 0004_phase4_personal_secretary
Create Date: 2026-12-24
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_phase5_second_brain"
down_revision: str | None = "0004_phase4_personal_secretary"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    is_postgres = bind.dialect.name == "postgresql"

    if is_postgres:
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "memories",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("source", sa.String(length=120), nullable=False, server_default="telegram"),
        sa.Column("source_type", sa.String(length=32), nullable=False, server_default="text"),
        sa.Column(
            "is_external_content",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("tags", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("content_hash"),
    )
    op.create_index("ix_memories_created_at", "memories", ["created_at"], unique=False)

    op.create_table(
        "memory_chunks",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("memory_id", sa.Integer(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding_model", sa.String(length=80), nullable=False),
        sa.Column("embedding_dimensions", sa.Integer(), nullable=False, server_default="768"),
        sa.Column(
            "embedding_json",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["memory_id"], ["memories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_memory_chunks_memory_id", "memory_chunks", ["memory_id"], unique=False)
    op.create_index(
        "ix_memory_chunks_embedding_model",
        "memory_chunks",
        ["embedding_model"],
        unique=False,
    )

    if is_postgres:
        # Native pgvector 768-dim column + HNSW index for fast cosine similarity search on Supabase.
        op.execute("ALTER TABLE memory_chunks ADD COLUMN IF NOT EXISTS embedding vector(768)")


def downgrade() -> None:
    op.drop_index("ix_memory_chunks_embedding_model", table_name="memory_chunks")
    op.drop_index("ix_memory_chunks_memory_id", table_name="memory_chunks")
    op.drop_table("memory_chunks")
    op.drop_index("ix_memories_created_at", table_name="memories")
    op.drop_table("memories")
