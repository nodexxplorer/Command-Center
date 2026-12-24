from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.task import Task


def create_task(
    db: Session,
    *,
    title: str,
    kind: str = "task",
    priority: str = "medium",
    due_at: datetime | None = None,
    source: str = "telegram",
    notes: str = "",
) -> Task:
    task = Task(
        title=title.strip()[:300],
        kind=kind if kind in ("task", "reminder", "note") else "task",
        status="open",
        priority=priority if priority in ("low", "medium", "high") else "medium",
        due_at=due_at,
        source=source,
        notes=notes,
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return task


def undo_task(db: Session, task_id: int) -> bool:
    """Remove a just-captured task when the owner presses Undo."""
    task = db.get(Task, task_id)
    if task is None:
        return False
    db.delete(task)
    db.commit()
    return True


def complete_task(db: Session, task_id: int) -> Task | None:
    task = db.get(Task, task_id)
    if task is None:
        return None
    task.status = "done"
    task.completed_at = datetime.now(UTC)
    db.commit()
    db.refresh(task)
    return task


def list_open_tasks(db: Session, *, limit: int = 20) -> list[Task]:
    stmt = (
        select(Task)
        .where(Task.status == "open")
        .order_by(Task.due_at.asc().nullslast(), Task.id.asc())
        .limit(limit)
    )
    return list(db.scalars(stmt).all())


def list_due_and_overdue_tasks(db: Session) -> tuple[list[Task], list[Task]]:
    """Return (overdue_tasks, due_today_tasks) using the configured timezone."""
    tz = ZoneInfo(get_settings().timezone)
    now_local = datetime.now(tz)
    start_of_today = datetime.combine(now_local.date(), time.min, tzinfo=tz).astimezone(UTC)
    end_of_today = (datetime.combine(now_local.date(), time.min, tzinfo=tz) + timedelta(days=1)).astimezone(UTC)

    open_tasks = list(
        db.scalars(
            select(Task)
            .where(Task.status == "open", Task.due_at.is_not(None))
            .order_by(Task.due_at.asc())
        ).all()
    )

    overdue: list[Task] = []
    due_today: list[Task] = []
    for task in open_tasks:
        assert task.due_at is not None
        due_utc = task.due_at if task.due_at.tzinfo else task.due_at.replace(tzinfo=UTC)
        if due_utc < start_of_today:
            overdue.append(task)
        elif start_of_today <= due_utc < end_of_today:
            due_today.append(task)

    return overdue, due_today


def format_tasks_list(tasks: list[Task], *, heading: str = "Open tasks") -> str:
    if not tasks:
        return f"{heading}: none."
    lines = [f"{heading} ({len(tasks)}):"]
    for task in tasks:
        due = f" (due {task.due_at.strftime('%Y-%m-%d')})" if task.due_at else ""
        lines.append(f"• #{task.id} [{task.kind}] {task.title}{due}")
    return "\n".join(lines)
