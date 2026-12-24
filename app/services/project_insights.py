from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.project import Project
from app.models.task import Task


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def find_stale_prs(db: Session, *, days: int | None = None) -> list[Task]:
    threshold_days = days if days is not None else get_settings().stale_pr_days
    cutoff = datetime.now(UTC) - timedelta(days=threshold_days)
    prs = list(
        db.scalars(
            select(Task).where(Task.source == "github_pr", Task.status == "open")
        ).all()
    )
    return [pr for pr in prs if _as_utc(pr.updated_at) <= cutoff]


def find_quiet_projects(db: Session, *, days: int | None = None) -> list[Project]:
    threshold_days = days if days is not None else get_settings().quiet_project_days
    cutoff = datetime.now(UTC) - timedelta(days=threshold_days)
    projects = list(
        db.scalars(select(Project).where(Project.status == "active")).all()
    )
    quiet: list[Project] = []
    for proj in projects:
        ref_time = proj.last_activity_at or proj.updated_at
        if _as_utc(ref_time) <= cutoff:
            quiet.append(proj)
    return quiet


def draft_changelog(db: Session, *, project_id: int | None = None, since_days: int = 7) -> str:
    """Draft a concise markdown changelog from merged pull requests."""
    cutoff = datetime.now(UTC) - timedelta(days=since_days)
    stmt = select(Task).where(
        Task.source == "github_pr",
        Task.status == "done",
    )
    if project_id is not None:
        stmt = stmt.where(Task.project_id == project_id)

    prs = [
        pr
        for pr in db.scalars(stmt).all()
        if "[merged]" in pr.title.lower()
        and pr.completed_at is not None
        and _as_utc(pr.completed_at) >= cutoff
    ]
    if not prs:
        return f"Changelog (last {since_days} days): No merged pull requests."

    lines = [f"Changelog (last {since_days} days):"]
    for pr in prs:
        clean_title = pr.title.replace(" [merged]", "").strip()
        lines.append(f"- {clean_title}")
    return "\n".join(lines)


def build_weekly_report(db: Session) -> str:
    """Build the weekly report: done, stuck, and next."""
    now = datetime.now(UTC)
    week_ago = now - timedelta(days=7)

    all_tasks = list(db.scalars(select(Task)).all())
    done_this_week = [
        t for t in all_tasks
        if t.status == "done" and t.completed_at is not None and _as_utc(t.completed_at) >= week_ago
    ]
    overdue = [
        t for t in all_tasks
        if t.status == "open" and t.due_at is not None and _as_utc(t.due_at) < now
    ]
    stale_prs = find_stale_prs(db)
    quiet_projects = find_quiet_projects(db)
    next_up = [
        t for t in all_tasks
        if t.status == "open" and t not in overdue
    ][:5]

    lines = [f"Weekly Project Report — {now.strftime('%Y-%m-%d')}"]

    lines.append(f"\nDone ({len(done_this_week)}):")
    if done_this_week:
        for t in done_this_week[:10]:
            lines.append(f"• {t.title}")
    else:
        lines.append("• Nothing completed in the last 7 days.")

    stuck_count = len(overdue) + len(stale_prs) + len(quiet_projects)
    lines.append(f"\nStuck ({stuck_count}):")
    for t in overdue[:5]:
        lines.append(f"• [Overdue] {t.title}")
    for pr in stale_prs[:5]:
        lines.append(f"• [Stale PR ≥{get_settings().stale_pr_days}d] {pr.title}")
    for p in quiet_projects[:5]:
        lines.append(f"• [Quiet project ≥{get_settings().quiet_project_days}d] {p.name}")
    if stuck_count == 0:
        lines.append("• Nothing stuck right now.")

    lines.append(f"\nNext ({len(next_up)}):")
    if next_up:
        for t in next_up:
            lines.append(f"• #{t.id} {t.title}")
    else:
        lines.append("• No open tasks queued.")

    return "\n".join(lines)


def format_projects_summary(db: Session) -> str:
    projects = list(db.scalars(select(Project).order_by(Project.name.asc())).all())
    if not projects:
        return "No projects tracked yet. Run /sync after configuring GITHUB_REPOS."
    lines = [f"Projects ({len(projects)}):"]
    for p in projects:
        lines.append(f"• {p.name} — {p.progress_pct:.0f}% done [{p.priority}] ({p.status})")
    return "\n".join(lines)
