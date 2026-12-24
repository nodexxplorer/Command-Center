from datetime import UTC, datetime
import logging
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.agent_run import AgentRun
from app.services.gemini_client import BriefingRanking, GeminiError, rank_morning_briefing
from app.services.github_client import GitHubFetchError, fetch_open_github_items
from app.services.google_calendar import CalendarFetchError, fetch_todays_calendar_events
from app.services.kill_switch import is_kill_switch_enabled
from app.services.task_service import list_due_and_overdue_tasks
from app.services.telegram_client import send_telegram_message

logger = logging.getLogger(__name__)


def _today_key() -> str:
    tz = ZoneInfo(get_settings().timezone)
    return datetime.now(tz).strftime("%Y-%m-%d")


def _format_plain_briefing(facts: dict[str, Any], failures: list[str], *, date_str: str) -> str:
    lines = [f"Morning Briefing — {date_str}"]

    events = facts.get("events", [])
    overdue = facts.get("overdue_tasks", [])
    due_today = facts.get("due_today_tasks", [])
    issues = facts.get("github_issues", [])
    prs = facts.get("github_prs", [])

    total = len(events) + len(overdue) + len(due_today) + len(issues) + len(prs)
    if total == 0:
        lines.append("Nothing due today and no open GitHub items.")
    else:
        if events:
            lines.append(f"\nToday's calendar ({len(events)}):")
            for ev in events[:5]:
                lines.append(f"• {ev['summary']} ({ev['start']})")
        if overdue:
            lines.append(f"\nOverdue tasks ({len(overdue)}):")
            for t in overdue[:5]:
                lines.append(f"• #{t['id']} {t['title']}")
        if due_today:
            lines.append(f"\nDue today ({len(due_today)}):")
            for t in due_today[:5]:
                lines.append(f"• #{t['id']} {t['title']}")
        if issues:
            lines.append(f"\nOpen issues ({len(issues)}):")
            for i in issues[:5]:
                lines.append(f"• {i['repo']}#{i['number']} {i['title']}")
        if prs:
            lines.append(f"\nOpen PRs ({len(prs)}):")
            for p in prs[:5]:
                lines.append(f"• {p['repo']}#{p['number']} {p['title']}")

    if failures:
        lines.append("\nSources with errors:")
        for fail in failures:
            lines.append(f"• {fail}")

    return "\n".join(lines)


def _format_ranked_briefing(
    ranking: BriefingRanking,
    facts: dict[str, Any],
    failures: list[str],
    *,
    date_str: str,
) -> str:
    lines = [f"Morning Briefing — {date_str}"]
    if ranking.summary_line:
        lines.append(ranking.summary_line)

    if ranking.top_three:
        lines.append("\nTop 3 today:")
        for idx, item in enumerate(ranking.top_three, start=1):
            lines.append(f"{idx}. {item.title} — {item.reason}")
    else:
        return _format_plain_briefing(facts, failures, date_str=date_str)

    if failures:
        lines.append("\nSources with errors:")
        for fail in failures:
            lines.append(f"• {fail}")

    return "\n".join(lines)


async def build_morning_briefing(db: Session, *, date_str: str | None = None) -> tuple[str, dict[str, Any], list[str]]:
    """Fetch each source independently, build facts, ask Gemini to rank top 3, fallback to plain list."""
    day = date_str or _today_key()
    failures: list[str] = []

    # 1. Local tasks (overdue & due today)
    overdue_tasks, due_today_tasks = list_due_and_overdue_tasks(db)

    # 2. Google Calendar (independent fetch)
    events_payload: list[dict[str, str]] = []
    try:
        events = await fetch_todays_calendar_events(db)
        events_payload = [
            {"summary": e.summary, "start": e.start, "end": e.end}
            for e in events
        ]
    except CalendarFetchError as exc:
        failures.append(f"Google Calendar: {exc}")
    except Exception as exc:
        logger.warning("Google Calendar fetch failed: %s", exc)
        failures.append("Google Calendar: unexpected error")

    # 3. GitHub issues & PRs (independent fetch)
    issues_payload: list[dict[str, Any]] = []
    prs_payload: list[dict[str, Any]] = []
    try:
        issues, prs = await fetch_open_github_items()
        issues_payload = [{"repo": i.repo, "number": i.number, "title": i.title} for i in issues]
        prs_payload = [{"repo": p.repo, "number": p.number, "title": p.title} for p in prs]
    except GitHubFetchError as exc:
        failures.append(f"GitHub: {exc}")
    except Exception as exc:
        logger.warning("GitHub fetch failed: %s", exc)
        failures.append("GitHub: unexpected error")

    facts: dict[str, Any] = {
        "date": day,
        "events": events_payload,
        "overdue_tasks": [{"id": t.id, "title": t.title, "priority": t.priority} for t in overdue_tasks],
        "due_today_tasks": [{"id": t.id, "title": t.title, "priority": t.priority} for t in due_today_tasks],
        "github_issues": issues_payload,
        "github_prs": prs_payload,
    }

    has_items = any(
        (
            events_payload,
            overdue_tasks,
            due_today_tasks,
            issues_payload,
            prs_payload,
        )
    )

    if not has_items:
        return _format_plain_briefing(facts, failures, date_str=day), facts, failures

    # 4. Ask Gemini to rank top 3; fall back cleanly to plain list on failure.
    try:
        ranking = await rank_morning_briefing(db, facts)
        message = _format_ranked_briefing(ranking, facts, failures, date_str=day)
    except (GeminiError, Exception) as exc:
        logger.warning("Gemini briefing ranking failed, using plain list: %s", exc)
        message = _format_plain_briefing(facts, failures, date_str=day)

    return message, facts, failures


async def run_daily_briefing(db: Session, *, date_str: str | None = None) -> dict[str, Any]:
    """Idempotent daily morning briefing job keyed by YYYY-MM-DD."""
    if is_kill_switch_enabled(db):
        return {"status": "paused", "sent": False}

    day = date_str or _today_key()
    idem_key = f"morning_briefing:{day}"

    run = AgentRun(
        run_type="morning_briefing",
        idempotency_key=idem_key,
        status="running",
    )
    db.add(run)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return {"status": "duplicate_skipped", "idempotency_key": idem_key, "sent": False}

    db.refresh(run)

    try:
        message, facts, failures = await build_morning_briefing(db, date_str=day)
        owner_id = get_settings().telegram_owner_id
        sent = False
        if owner_id > 0:
            sent = await send_telegram_message(owner_id, message)

        run.status = "succeeded"
        run.summary = message[:1000]
        run.details_json = {"failures": failures, "sent": sent, "counts": {k: len(v) for k, v in facts.items() if isinstance(v, list)}}
        run.finished_at = datetime.now(UTC)
        db.commit()
        return {"status": "sent" if sent else "generated", "idempotency_key": idem_key, "message": message, "failures": failures}
    except Exception as exc:
        run.status = "failed"
        run.error_message = str(exc)
        run.finished_at = datetime.now(UTC)
        db.commit()
        raise
