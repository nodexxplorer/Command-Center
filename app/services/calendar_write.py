from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.calendar_event_record import CalendarEventRecord
from app.models.oauth_credential import OAuthCredential
from app.services.approval_service import create_approval_request
from app.services.crypto import decrypt_secret
from app.services.google_calendar import GOOGLE_EVENTS_URL, _refresh_access_token
from app.services.permissions import PermissionDecision, evaluate_action

GOOGLE_CALENDAR_EVENTS_SCOPE = "https://www.googleapis.com/auth/calendar.events"


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def find_clashing_events(
    existing_events: list[tuple[datetime, datetime, str]],
    start_at: datetime,
    end_at: datetime,
) -> list[str]:
    """Return summaries of any events that overlap [start_at, end_at)."""
    s = _as_utc(start_at)
    e = _as_utc(end_at)
    clashes: list[str] = []
    for ev_start, ev_end, summary in existing_events:
        if _as_utc(ev_start) < e and _as_utc(ev_end) > s:
            clashes.append(summary)
    return clashes


def suggest_two_free_slots(
    existing_events: list[tuple[datetime, datetime, str]],
    *,
    desired_start: datetime,
    duration_minutes: int,
    step_minutes: int = 30,
) -> list[tuple[datetime, datetime]]:
    """Suggest the next two non-overlapping free slots after desired_start."""
    suggestions: list[tuple[datetime, datetime]] = []
    candidate = _as_utc(desired_start) + timedelta(minutes=step_minutes)
    duration = timedelta(minutes=duration_minutes)

    for _ in range(96):  # scan up to 48 hours ahead
        end_candidate = candidate + duration
        if not find_clashing_events(existing_events, candidate, end_candidate):
            suggestions.append((candidate, end_candidate))
            if len(suggestions) == 2:
                return suggestions
            candidate = end_candidate
        else:
            candidate += timedelta(minutes=step_minutes)
    return suggestions


async def create_calendar_event_checked(
    db: Session,
    *,
    idempotency_key: str,
    summary: str,
    start_at: datetime,
    end_at: datetime,
    attendees: list[str] | None = None,
    existing_events: list[tuple[datetime, datetime, str]] | None = None,
    triggered_by_untrusted_content: bool = False,
) -> dict[str, Any]:
    """Create a Google Calendar event through the single permission gateway.

    - Deduplicates via idempotency_key (stored Google event ID).
    - Checks for clashes and suggests 2 free slots if busy.
    - Requires owner approval if any guest is invited or triggered by untrusted content.
    - Logs and leaves Calendar unchanged while DRY_RUN_MODE is enabled.
    """
    existing_record = db.scalar(
        select(CalendarEventRecord).where(CalendarEventRecord.idempotency_key == idempotency_key)
    )
    if existing_record is not None:
        return {
            "status": "already_created",
            "google_event_id": existing_record.google_event_id,
            "summary": existing_record.summary,
        }

    guest_list = [a.strip() for a in (attendees or []) if a.strip()]
    has_guests = len(guest_list) > 0
    action_name = "calendar.event.invite" if has_guests else "calendar.event.create_personal"

    # Clash check before writing
    if existing_events:
        clashes = find_clashing_events(existing_events, start_at, end_at)
        if clashes:
            duration_min = max(15, int((_as_utc(end_at) - _as_utc(start_at)).total_seconds() // 60))
            free_slots = suggest_two_free_slots(
                existing_events,
                desired_start=start_at,
                duration_minutes=duration_min,
            )
            return {
                "status": "clash",
                "clashes": clashes,
                "suggested_slots": [
                    {"start": s.isoformat(), "end": e.isoformat()} for s, e in free_slots
                ],
            }

    payload = {
        "idempotency_key": idempotency_key,
        "summary": summary,
        "start_at": _as_utc(start_at).isoformat(),
        "end_at": _as_utc(end_at).isoformat(),
        "attendees": guest_list,
    }
    perm = evaluate_action(
        db,
        action=action_name,
        actor="assistant",
        source="secretary",
        payload=payload,
        triggered_by_untrusted_content=triggered_by_untrusted_content,
        has_external_recipients=has_guests,
    )

    if perm.decision == PermissionDecision.DRY_RUN:
        return {"status": "dry_run", "summary": summary, "log_id": perm.log_id}

    if perm.decision == PermissionDecision.REQUIRE_APPROVAL:
        approval = create_approval_request(
            db,
            action=action_name,
            summary=f"Create calendar event '{summary}' with guests {', '.join(guest_list) or 'none'}",
            exact_inputs=payload,
        )
        return {
            "status": "pending_approval",
            "approval_id": approval.id,
            "summary": summary,
        }

    if not perm.may_execute:
        return {"status": "blocked", "reason": perm.reason}

    cred = db.query(OAuthCredential).filter_by(provider="google").first()
    if cred is None:
        return {"status": "error", "reason": "Google Calendar is not connected."}

    refresh_token = decrypt_secret(cred.encrypted_refresh_token)
    access_token = await _refresh_access_token(refresh_token)

    event_body: dict[str, Any] = {
        "summary": summary,
        "start": {"dateTime": _as_utc(start_at).isoformat(), "timeZone": get_settings().timezone},
        "end": {"dateTime": _as_utc(end_at).isoformat(), "timeZone": get_settings().timezone},
    }
    if guest_list:
        event_body["attendees"] = [{"email": g} for g in guest_list]

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            GOOGLE_EVENTS_URL,
            headers={"Authorization": f"Bearer {access_token}"},
            json=event_body,
        )
        resp.raise_for_status()
        created = resp.json()

    google_event_id = str(created["id"])
    record = CalendarEventRecord(
        idempotency_key=idempotency_key,
        google_event_id=google_event_id,
        summary=summary,
        start_at=_as_utc(start_at),
        end_at=_as_utc(end_at),
        attendees_csv=",".join(guest_list),
        status="confirmed",
    )
    db.add(record)
    db.commit()
    return {"status": "created", "google_event_id": google_event_id, "summary": summary}
