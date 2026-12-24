from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class ApprovalRequest(Base, TimestampMixin):
    """Stores pending/resolved approval requests for risky actions.

    Enforces single-use owner approval and automatic expiry.
    """

    __tablename__ = "approval_requests"
    __table_args__ = (Index("ix_approval_requests_status_expires_at", "status", "expires_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    action: Mapped[str] = mapped_column(String(120), nullable=False)
    actor: Mapped[str] = mapped_column(String(80), nullable=False, default="assistant")
    source: Mapped[str] = mapped_column(String(80), nullable=False, default="internal")
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    exact_inputs: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=dict,
    )
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="pending",
    )  # pending | approved | rejected | expired | executed
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    execution_result: Mapped[str] = mapped_column(Text, nullable=False, default="")
