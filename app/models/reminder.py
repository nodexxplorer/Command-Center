from datetime import datetime

from sqlalchemy import DateTime, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class Reminder(Base, TimestampMixin):
    """DB-backed one-off and recurring reminders (stored in UTC, shown in Africa/Lagos)."""

    __tablename__ = "reminders"
    __table_args__ = (Index("ix_reminders_status_due_at", "status", "due_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recurrence: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="none",
    )  # none | daily | weekly | monthly
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="scheduled",
    )  # scheduled | sent | done | snoozed
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
