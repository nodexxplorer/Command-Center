from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class EmailMessage(Base, TimestampMixin):
    """Stores email summaries and metadata ONLY (never raw email bodies or attachments)."""

    __tablename__ = "email_messages"
    __table_args__ = (
        Index("ix_email_messages_category_received", "category", "received_at"),
        Index("ix_email_messages_thread_id", "thread_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    gmail_message_id: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    thread_id: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    sender: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    subject: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    category: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="for_information",
    )  # needs_reply | for_information | ignore
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    suggestions_json: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=list,
    )
    skipped_by_rule: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    has_attachments_skipped: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_replied: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class EmailDraft(Base, TimestampMixin):
    """Reply drafts bound to an exact SHA-256 hash of (recipient, subject, body).

    If recipient, subject, or body changes after approval, approved_hash no longer matches
    and approval MUST be requested again before sending.
    """

    __tablename__ = "email_drafts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    gmail_draft_id: Mapped[str] = mapped_column(String(120), nullable=True)
    thread_id: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    recipient: Mapped[str] = mapped_column(String(300), nullable=False)
    subject: Mapped[str] = mapped_column(String(500), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="draft",
    )  # draft | pending_approval | approved | sent
    approved_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    approval_request_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
