from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.system_state import SystemState
from app.services.action_logger import log_action


def get_or_create_system_state(db: Session) -> SystemState:
    state = db.get(SystemState, 1)
    if state is None:
        settings = get_settings()
        state = SystemState(
            id=1,
            kill_switch_enabled=settings.kill_switch_default,
            dry_run_mode=settings.dry_run_mode,
            pause_reason="",
            updated_by="system",
        )
        db.add(state)
        db.commit()
        db.refresh(state)
    return state


def is_kill_switch_enabled(db: Session) -> bool:
    return get_or_create_system_state(db).kill_switch_enabled


def is_dry_run_mode(db: Session) -> bool:
    return get_or_create_system_state(db).dry_run_mode


def set_kill_switch(
    db: Session,
    *,
    enabled: bool,
    actor: str = "owner",
    reason: str = "",
) -> SystemState:
    state = get_or_create_system_state(db)
    state.kill_switch_enabled = enabled
    state.pause_reason = reason if enabled else ""
    state.updated_by = actor
    state.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(state)

    log_action(
        db,
        action="system.kill_switch",
        actor=actor,
        source="control",
        decision="allow",
        status="executed",
        reason=f"kill_switch set to {enabled}" + (f": {reason}" if reason else ""),
        payload={"enabled": enabled, "reason": reason},
    )
    return state


def record_worker_heartbeat(db: Session) -> SystemState:
    state = get_or_create_system_state(db)
    state.last_worker_heartbeat_at = datetime.now(UTC)
    db.commit()
    db.refresh(state)
    return state
