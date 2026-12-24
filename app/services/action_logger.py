from typing import Any

from sqlalchemy.orm import Session

from app.models.action_log import ActionLog

# Keys that must never be stored verbatim in action_logs.payload_summary
_REDACTED_KEYS = frozenset(
    {
        "password",
        "api_key",
        "token",
        "secret",
        "refresh_token",
        "access_token",
        "authorization",
        "email_body",
        "body_html",
    }
)


def sanitize_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    """Strip sensitive keys and email bodies before persisting to action_logs."""
    if not payload:
        return {}
    clean: dict[str, Any] = {}
    for key, value in payload.items():
        if key.lower() in _REDACTED_KEYS:
            clean[key] = "[REDACTED]"
        elif isinstance(value, dict):
            clean[key] = sanitize_payload(value)
        elif isinstance(value, str) and len(value) > 500:
            clean[key] = value[:500] + "...[truncated]"
        else:
            clean[key] = value
    return clean


def log_action(
    db: Session,
    *,
    action: str,
    decision: str,
    status: str,
    actor: str = "system",
    source: str = "internal",
    reason: str = "",
    triggered_by_untrusted_content: bool = False,
    dry_run: bool = False,
    payload: dict[str, Any] | None = None,
) -> ActionLog:
    entry = ActionLog(
        action=action,
        actor=actor,
        source=source,
        decision=decision,
        status=status,
        reason=reason,
        triggered_by_untrusted_content=triggered_by_untrusted_content,
        dry_run=dry_run,
        payload_summary=sanitize_payload(payload),
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry
