from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, utc_now


class ActionLog(Base):
    """Immutable audit log of every action evaluated by the permission check."""

    __tablename__ = "action_logs"
    __table_args__ = (
        Index("ix_action_logs_created_at", "created_at"),
        Index("ix_action_logs_action_decision", "action", "decision"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    action: Mapped[str] = mapped_column(String(120), nullable=False)
    actor: Mapped[str] = mapped_column(String(80), nullable=False, default="system")
    source: Mapped[str] = mapped_column(String(80), nullable=False, default="internal")
    decision: Mapped[str] = mapped_column(String(32), nullable=False)  # allow | require_approval | deny | dry_run
    status: Mapped[str] = mapped_column(String(32), nullable=False)  # executed | proposed | blocked | pending_approval | dropped | failed
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    triggered_by_untrusted_content: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    dry_run: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    payload_summary: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=dict,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        nullable=False,
    )
