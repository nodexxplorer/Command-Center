from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.approval_request import ApprovalRequest
from app.services.action_logger import log_action


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def create_approval_request(
    db: Session,
    *,
    action: str,
    summary: str,
    exact_inputs: dict[str, Any],
    actor: str = "assistant",
    source: str = "internal",
    expires_in_minutes: int | None = None,
) -> ApprovalRequest:
    ttl_minutes = (
        expires_in_minutes
        if expires_in_minutes is not None
        else get_settings().approval_expiry_minutes
    )
    req = ApprovalRequest(
        action=action,
        actor=actor,
        source=source,
        summary=summary,
        exact_inputs=exact_inputs,
        status="pending",
        expires_at=datetime.now(UTC) + timedelta(minutes=ttl_minutes),
    )
    db.add(req)
    db.commit()
    db.refresh(req)

    log_action(
        db,
        action=action,
        actor=actor,
        source=source,
        decision="require_approval",
        status="pending_approval",
        reason=f"Approval request #{req.id} created (expires in {ttl_minutes}m).",
        payload={"approval_id": req.id, "summary": summary},
    )
    return req


def build_approval_markup(approval_id: int) -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [
                {"text": "Approve", "callback_data": f"approve:{approval_id}"},
                {"text": "Reject", "callback_data": f"reject:{approval_id}"},
            ]
        ]
    }


def resolve_approval(
    db: Session,
    *,
    approval_id: int,
    decision: str,  # "approve" | "reject"
    resolved_by: str,
) -> tuple[str, ApprovalRequest | None]:
    """Resolve an approval request at most once, rejecting expired or already-handled requests.

    Returns (status_code, approval_request):
      - "not_found"
      - "expired"
      - "already_resolved"
      - "approved"
      - "rejected"
    """
    req = db.get(ApprovalRequest, approval_id)
    if req is None:
        return "not_found", None

    now = datetime.now(UTC)
    if req.status != "pending":
        return "already_resolved", req

    if _as_utc(req.expires_at) <= now:
        req.status = "expired"
        req.resolved_at = now
        req.resolved_by = resolved_by
        db.commit()
        db.refresh(req)
        log_action(
            db,
            action=req.action,
            actor=resolved_by,
            source="approval",
            decision="deny",
            status="dropped",
            reason=f"Approval #{req.id} expired before response; nothing executed.",
            payload={"approval_id": req.id},
        )
        return "expired", req

    new_status = "approved" if decision == "approve" else "rejected"
    req.status = new_status
    req.resolved_at = now
    req.resolved_by = resolved_by
    db.commit()
    db.refresh(req)

    log_action(
        db,
        action=req.action,
        actor=resolved_by,
        source="approval",
        decision="allow" if new_status == "approved" else "deny",
        status="executed" if new_status == "approved" else "dropped",
        reason=f"Owner {new_status} approval #{req.id}.",
        payload={"approval_id": req.id},
    )
    return new_status, req
