import hmac
from typing import Any

from fastapi import APIRouter, Cookie, Depends, Header, HTTPException, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.session import get_db
from app.models.action_log import ActionLog
from app.models.approval_request import ApprovalRequest
from app.models.auth_session import AuthSession
from app.models.calendar_event_record import CalendarEventRecord
from app.models.email_message import EmailDraft, EmailMessage
from app.models.integration import Integration
from app.models.milestone import Milestone
from app.models.model_usage import ModelUsage
from app.models.project import Project
from app.models.reminder import Reminder
from app.models.task import Task
from app.services.approval_service import resolve_approval
from app.services.dashboard_auth import (
    SESSION_COOKIE_NAME,
    clear_failed_logins,
    create_session,
    get_valid_session,
    is_rate_limited,
    record_failed_login,
    revoke_session,
    verify_password,
    verify_totp,
)
from app.services.kill_switch import get_or_create_system_state, set_kill_switch
from app.services.second_brain import delete_memory, list_memories
from app.services.task_service import list_due_and_overdue_tasks

router = APIRouter(prefix="/api/v1/dashboard", tags=["dashboard"])


def require_dashboard_session(
    db: Session = Depends(get_db),
    cc_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
) -> AuthSession:
    session = get_valid_session(db, cc_session)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )
    return session


def require_csrf(
    session: AuthSession = Depends(require_dashboard_session),
    x_csrf_token: str | None = Header(default=None),
) -> AuthSession:
    if not x_csrf_token or not hmac.compare_digest(x_csrf_token, session.csrf_token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or missing CSRF token.",
        )
    return session


class LoginPayload(BaseModel):
    password: str
    totp_code: str


class SettingsUpdatePayload(BaseModel):
    kill_switch_enabled: bool | None = None
    dry_run_mode: bool | None = None
    pause_reason: str = ""


@router.post("/login")
def dashboard_login(
    payload: LoginPayload,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    client_key = request.client.host if request.client else "unknown"
    if is_rate_limited(client_key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Try again in a few minutes.",
        )

    settings = get_settings()
    if not settings.dashboard_password_hash or not settings.dashboard_totp_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Dashboard login is not configured on the server.",
        )

    pw_ok = verify_password(payload.password, settings.dashboard_password_hash)
    totp_ok = verify_totp(payload.totp_code, settings.dashboard_totp_secret)
    if not (pw_ok and totp_ok):
        record_failed_login(client_key)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid password or one-time code.",
        )

    clear_failed_logins(client_key)
    raw_token, session = create_session(db)
    samesite_mode = "none" if settings.dashboard_cookie_secure else "lax"
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        secure=settings.dashboard_cookie_secure,
        samesite=samesite_mode,
        max_age=settings.dashboard_session_hours * 3600,
        path="/",
    )
    return {"status": "authenticated", "csrf_token": session.csrf_token}


@router.post("/logout")
def dashboard_logout(
    response: Response,
    db: Session = Depends(get_db),
    cc_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
) -> dict[str, str]:
    revoke_session(db, cc_session)
    settings = get_settings()
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        secure=settings.dashboard_cookie_secure,
        samesite="none" if settings.dashboard_cookie_secure else "lax",
    )
    return {"status": "logged_out"}


@router.get("/me")
def dashboard_me(session: AuthSession = Depends(require_dashboard_session)) -> dict[str, str]:
    return {"authenticated": "true", "csrf_token": session.csrf_token}


@router.get("/overview", dependencies=[Depends(require_dashboard_session)])
def dashboard_overview(db: Session = Depends(get_db)) -> dict[str, Any]:
    state = get_or_create_system_state(db)
    overdue, due_today = list_due_and_overdue_tasks(db)
    pending_approvals = list(
        db.scalars(
            select(ApprovalRequest)
            .where(ApprovalRequest.status == "pending")
            .order_by(ApprovalRequest.created_at.desc())
        ).all()
    )
    failures = list(
        db.scalars(
            select(Integration).where(Integration.last_error != "")
        ).all()
    )
    return {
        "system": {
            "kill_switch_enabled": state.kill_switch_enabled,
            "dry_run_mode": state.dry_run_mode,
            "pause_reason": state.pause_reason,
        },
        "overdue_count": len(overdue),
        "due_today_count": len(due_today),
        "due_today": [{"id": t.id, "title": t.title, "priority": t.priority} for t in due_today[:5]],
        "overdue": [{"id": t.id, "title": t.title, "priority": t.priority} for t in overdue[:5]],
        "pending_approvals_count": len(pending_approvals),
        "failures": [{"provider": f.provider, "error": f.last_error} for f in failures],
    }


@router.get("/projects", dependencies=[Depends(require_dashboard_session)])
def dashboard_projects(db: Session = Depends(get_db)) -> dict[str, Any]:
    projects = list(db.scalars(select(Project).order_by(Project.name.asc())).all())
    milestones = list(db.scalars(select(Milestone).order_by(Milestone.target_date.asc().nullslast())).all())
    tasks = list(db.scalars(select(Task).where(Task.status == "open").order_by(Task.id.desc()).limit(50)).all())
    return {
        "projects": [
            {
                "id": p.id,
                "name": p.name,
                "status": p.status,
                "priority": p.priority,
                "progress_pct": p.progress_pct,
            }
            for p in projects
        ],
        "milestones": [
            {
                "id": m.id,
                "project_id": m.project_id,
                "title": m.title,
                "status": m.status,
                "target_date": m.target_date.isoformat() if m.target_date else None,
            }
            for m in milestones
        ],
        "open_tasks": [
            {"id": t.id, "project_id": t.project_id, "title": t.title, "priority": t.priority}
            for t in tasks
        ],
    }


@router.get("/secretary", dependencies=[Depends(require_dashboard_session)])
def dashboard_secretary(db: Session = Depends(get_db)) -> dict[str, Any]:
    reminders = list(db.scalars(select(Reminder).order_by(Reminder.due_at.asc()).limit(50)).all())
    events = list(db.scalars(select(CalendarEventRecord).order_by(CalendarEventRecord.start_at.desc()).limit(30)).all())
    return {
        "reminders": [
            {
                "id": r.id,
                "title": r.title,
                "due_at": r.due_at.isoformat(),
                "recurrence": r.recurrence,
                "status": r.status,
            }
            for r in reminders
        ],
        "events": [
            {
                "id": e.id,
                "summary": e.summary,
                "start_at": e.start_at.isoformat(),
                "end_at": e.end_at.isoformat(),
                "status": e.status,
            }
            for e in events
        ],
    }


@router.get("/brain", dependencies=[Depends(require_dashboard_session)])
def dashboard_brain(db: Session = Depends(get_db)) -> dict[str, Any]:
    memories = list_memories(db, limit=50)
    return {
        "memories": [
            {
                "id": m.id,
                "title": m.title,
                "source": m.source,
                "source_type": m.source_type,
                "created_at": m.created_at.isoformat(),
            }
            for m in memories
        ]
    }


@router.delete("/brain/{memory_id}", dependencies=[Depends(require_csrf)])
def dashboard_delete_memory(memory_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    if not delete_memory(db, memory_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found.")
    return {"status": "deleted", "memory_id": memory_id}


@router.get("/email", dependencies=[Depends(require_dashboard_session)])
def dashboard_email(db: Session = Depends(get_db)) -> dict[str, Any]:
    messages = list(
        db.scalars(select(EmailMessage).order_by(EmailMessage.received_at.desc().nullslast()).limit(50)).all()
    )
    drafts = list(db.scalars(select(EmailDraft).order_by(EmailDraft.created_at.desc()).limit(30)).all())
    return {
        "messages": [
            {
                "id": m.id,
                "sender": m.sender,
                "subject": m.subject,
                "category": m.category,
                "summary": m.summary,
                "is_replied": m.is_replied,
                "received_at": m.received_at.isoformat() if m.received_at else None,
            }
            for m in messages
        ],
        "drafts": [
            {
                "id": d.id,
                "recipient": d.recipient,
                "subject": d.subject,
                "body": d.body,  # Returned strictly as plain text string; UI never renders as HTML.
                "status": d.status,
                "approval_request_id": d.approval_request_id,
            }
            for d in drafts
        ],
    }


@router.get("/activity", dependencies=[Depends(require_dashboard_session)])
def dashboard_activity(db: Session = Depends(get_db)) -> dict[str, Any]:
    approvals = list(
        db.scalars(select(ApprovalRequest).order_by(ApprovalRequest.created_at.desc()).limit(50)).all()
    )
    logs = list(
        db.scalars(select(ActionLog).order_by(ActionLog.created_at.desc()).limit(100)).all()
    )
    return {
        "approvals": [
            {
                "id": a.id,
                "action": a.action,
                "summary": a.summary,
                "exact_inputs": a.exact_inputs,
                "status": a.status,
                "expires_at": a.expires_at.isoformat(),
            }
            for a in approvals
        ],
        "logs": [
            {
                "id": log.id,
                "action": log.action,
                "actor": log.actor,
                "decision": log.decision,
                "status": log.status,
                "reason": log.reason,
                "dry_run": log.dry_run,
                "created_at": log.created_at.isoformat(),
            }
            for log in logs
        ],
    }


@router.post("/approvals/{approval_id}/{decision}", dependencies=[Depends(require_csrf)])
def dashboard_resolve_approval(
    approval_id: int,
    decision: str,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if decision not in ("approve", "reject"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Decision must be approve or reject.")
    # Shares the exact same single-use backend resolver as Telegram, so approving here disables Telegram's button.
    status_code, req = resolve_approval(
        db,
        approval_id=approval_id,
        decision=decision,
        resolved_by="dashboard:owner",
    )
    return {
        "result": status_code,
        "approval_id": approval_id,
        "status": req.status if req else "not_found",
    }


@router.get("/settings", dependencies=[Depends(require_dashboard_session)])
def dashboard_settings(db: Session = Depends(get_db)) -> dict[str, Any]:
    state = get_or_create_system_state(db)
    integrations = list(db.scalars(select(Integration).order_by(Integration.provider.asc())).all())
    usage_rows = db.execute(
        select(
            ModelUsage.module,
            func.sum(ModelUsage.input_tokens).label("input_tokens"),
            func.sum(ModelUsage.output_tokens).label("output_tokens"),
            func.sum(ModelUsage.estimated_cost_usd).label("estimated_cost_usd"),
        ).group_by(ModelUsage.module)
    ).all()
    return {
        "kill_switch_enabled": state.kill_switch_enabled,
        "dry_run_mode": state.dry_run_mode,
        "pause_reason": state.pause_reason,
        "integrations": [
            {"provider": i.provider, "status": i.status, "enabled": i.enabled, "last_error": i.last_error}
            for i in integrations
        ],
        "usage": [
            {
                "module": row.module,
                "input_tokens": int(row.input_tokens or 0),
                "output_tokens": int(row.output_tokens or 0),
                "estimated_cost_usd": round(float(row.estimated_cost_usd or 0.0), 6),
            }
            for row in usage_rows
        ],
    }


@router.patch("/settings", dependencies=[Depends(require_csrf)])
def dashboard_update_settings(
    payload: SettingsUpdatePayload,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if payload.kill_switch_enabled is not None:
        set_kill_switch(
            db,
            enabled=payload.kill_switch_enabled,
            actor="dashboard:owner",
            reason=payload.pause_reason or "Updated via dashboard",
        )
    state = get_or_create_system_state(db)
    if payload.dry_run_mode is not None:
        state.dry_run_mode = payload.dry_run_mode
        state.updated_by = "dashboard:owner"
        db.commit()
        db.refresh(state)
    return {
        "kill_switch_enabled": state.kill_switch_enabled,
        "dry_run_mode": state.dry_run_mode,
        "pause_reason": state.pause_reason,
    }
