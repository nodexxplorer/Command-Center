from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.reminder import Reminder


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def format_local_time(dt: datetime) -> str:
    tz = ZoneInfo(get_settings().timezone)
    return _as_utc(dt).astimezone(tz).strftime("%Y-%m-%d %H:%M %Z")


def create_reminder(
    db: Session,
    *,
    title: str,
    due_at: datetime,
    recurrence: str = "none",
    notes: str = "",
) -> Reminder:
    """Persist a reminder in UTC so restarts never lose it."""
    due_utc = _as_utc(due_at).astimezone(UTC)
    rem = Reminder(
        title=title.strip()[:300],
        due_at=due_utc,
        recurrence=recurrence if recurrence in ("none", "daily", "weekly", "monthly") else "none",
        status="scheduled",
        notes=notes,
    )
    db.add(rem)
    db.commit()
    db.refresh(rem)
    return rem


def build_reminder_markup(reminder_id: int) -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [
                {"text": "Done", "callback_data": f"rem_done:{reminder_id}"},
                {"text": "Snooze 1 hour", "callback_data": f"rem_snooze1h:{reminder_id}"},
                {"text": "Tomorrow", "callback_data": f"rem_tomorrow:{reminder_id}"},
            ]
        ]
    }


def _next_recurrence(due_utc: datetime, recurrence: str) -> datetime | None:
    if recurrence == "daily":
        return due_utc + timedelta(days=1)
    if recurrence == "weekly":
        return due_utc + timedelta(weeks=1)
    if recurrence == "monthly":
        return due_utc + timedelta(days=30)
    return None


def apply_reminder_action(db: Session, *, reminder_id: int, action: str) -> Reminder | None:
    rem = db.get(Reminder, reminder_id)
    if rem is None:
        return None
    now = datetime.now(UTC)

    if action == "done":
        next_due = _next_recurrence(_as_utc(rem.due_at), rem.recurrence)
        if next_due is not None:
            rem.due_at = next_due
            rem.status = "scheduled"
        else:
            rem.status = "done"
    elif action == "snooze1h":
        rem.due_at = now + timedelta(hours=1)
        rem.status = "scheduled"
    elif action == "tomorrow":
        rem.due_at = now + timedelta(days=1)
        rem.status = "scheduled"

    db.commit()
    db.refresh(rem)
    return rem


def collect_due_reminders(db: Session, *, now: datetime | None = None) -> list[Reminder]:
    """Fetch all scheduled reminders whose UTC due_at has arrived."""
    cutoff = _as_utc(now) if now is not None else datetime.now(UTC)
    rows = list(
        db.scalars(
            select(Reminder)
            .where(Reminder.status == "scheduled")
            .order_by(Reminder.due_at.asc())
        ).all()
    )
    return [r for r in rows if _as_utc(r.due_at) <= cutoff]


def mark_reminders_sent(db: Session, reminders: list[Reminder], *, sent_at: datetime | None = None) -> None:
    ts = _as_utc(sent_at) if sent_at is not None else datetime.now(UTC)
    for rem in reminders:
        rem.status = "sent"
        rem.last_sent_at = ts
    db.commit()


def format_due_reminders_payload(reminders: list[Reminder]) -> tuple[str, dict[str, Any] | None]:
    """If multiple reminders are missed (e.g. after downtime), send ONE summary instead of a flood."""
    if len(reminders) == 1:
        r = reminders[0]
        text = f"Reminder: {r.title}\nScheduled: {format_local_time(r.due_at)}"
        if r.recurrence != "none":
            text += f" (repeats {r.recurrence})"
        return text, build_reminder_markup(r.id)

    lines = [f"Missed reminders summary ({len(reminders)}):"]
    for r in reminders:
        lines.append(f"• #{r.id} {r.title} ({format_local_time(r.due_at)})")
    lines.append("\nReply /tasks or handle them one by one.")
    return "\n".join(lines), None
