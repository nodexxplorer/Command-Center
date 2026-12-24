from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, utc_now


class Memory(Base, TimestampMixin):
    """Saved note, decision, voice-note transcript, link, or PDF in the Second Brain."""

    __tablename__ = "memories"
    __table_args__ = (Index("ix_memories_created_at", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    source: Mapped[str] = mapped_column(String(120), nullable=False, default="telegram")
    source_type: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="text",
    )  # text | voice | link | pdf
    is_external_content: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    tags: Mapped[str] = mapped_column(String(300), nullable=False, default="")


class MemoryChunk(Base):
    """Overlapping chunk of a Memory with its 768-dim embedding and embedding model name."""

    __tablename__ = "memory_chunks"
    __table_args__ = (
        Index("ix_memory_chunks_memory_id", "memory_id"),
        Index("ix_memory_chunks_embedding_model", "embedding_model"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    memory_id: Mapped[int] = mapped_column(
        ForeignKey("memories.id", ondelete="CASCADE"),
        nullable=False,
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(80), nullable=False)
    embedding_dimensions: Mapped[int] = mapped_column(Integer, nullable=False, default=768)
    # Portable JSON storage for embeddings (also usable alongside pgvector column on Postgres/Supabase).
    embedding_json: Mapped[list[float]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=list,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )
