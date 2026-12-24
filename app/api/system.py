import hmac

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.session import get_db
from app.services.kill_switch import get_or_create_system_state, set_kill_switch

router = APIRouter(prefix="/api/v1/system", tags=["system"])


def require_internal_token(authorization: str | None = Header(default=None)) -> None:
    settings = get_settings()
    if not settings.internal_api_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="INTERNAL_API_TOKEN is not configured.",
        )
    expected = f"Bearer {settings.internal_api_token}"
    if not authorization or not hmac.compare_digest(authorization, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized.",
        )


class KillSwitchPayload(BaseModel):
    enabled: bool
    reason: str = ""


@router.get("/status", dependencies=[Depends(require_internal_token)])
def system_status(db: Session = Depends(get_db)) -> dict:
    state = get_or_create_system_state(db)
    return {
        "kill_switch_enabled": state.kill_switch_enabled,
        "dry_run_mode": state.dry_run_mode,
        "pause_reason": state.pause_reason,
        "updated_by": state.updated_by,
        "last_worker_heartbeat_at": (
            state.last_worker_heartbeat_at.isoformat() if state.last_worker_heartbeat_at else None
        ),
    }


@router.post("/kill-switch", dependencies=[Depends(require_internal_token)])
def update_kill_switch(
    payload: KillSwitchPayload,
    db: Session = Depends(get_db),
) -> dict:
    state = set_kill_switch(
        db,
        enabled=payload.enabled,
        actor="internal_api",
        reason=payload.reason,
    )
    return {
        "kill_switch_enabled": state.kill_switch_enabled,
        "pause_reason": state.pause_reason,
        "updated_by": state.updated_by,
    }
