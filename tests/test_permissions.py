from sqlalchemy.orm import Session

from app.models.action_log import ActionLog
from app.services.kill_switch import get_or_create_system_state, set_kill_switch
from app.services.permissions import PermissionDecision, evaluate_action


def test_read_action_allowed(db_session: Session) -> None:
    result = evaluate_action(db_session, action="github.read", actor="assistant")
    assert result.decision == PermissionDecision.ALLOW
    assert result.may_execute is True


def test_autonomous_write_runs_dry_run_by_default(db_session: Session) -> None:
    result = evaluate_action(db_session, action="task.create", actor="assistant")
    assert result.decision == PermissionDecision.DRY_RUN
    assert result.dry_run is True
    assert result.may_execute is False


def test_autonomous_write_allowed_when_dry_run_off(db_session: Session) -> None:
    state = get_or_create_system_state(db_session)
    state.dry_run_mode = False
    db_session.commit()

    result = evaluate_action(db_session, action="task.create", actor="assistant")
    assert result.decision == PermissionDecision.ALLOW
    assert result.may_execute is True


def test_risky_action_requires_approval(db_session: Session) -> None:
    for action in ("gmail.send", "calendar.event.invite", "task.delete", "infra.change"):
        result = evaluate_action(db_session, action=action, actor="assistant")
        assert result.decision == PermissionDecision.REQUIRE_APPROVAL


def test_blocked_and_unknown_actions_denied(db_session: Session) -> None:
    blocked = evaluate_action(db_session, action="gmail.delete")
    assert blocked.decision == PermissionDecision.DENY

    unknown = evaluate_action(db_session, action="mystery.action")
    assert unknown.decision == PermissionDecision.DENY


def test_untrusted_content_forces_approval_for_writes(db_session: Session) -> None:
    state = get_or_create_system_state(db_session)
    state.dry_run_mode = False
    db_session.commit()

    result = evaluate_action(
        db_session,
        action="calendar.event.create_personal",
        triggered_by_untrusted_content=True,
    )
    assert result.decision == PermissionDecision.REQUIRE_APPROVAL


def test_kill_switch_blocks_non_control_actions(db_session: Session) -> None:
    set_kill_switch(db_session, enabled=True, actor="owner", reason="maintenance")
    result = evaluate_action(db_session, action="github.read")
    assert result.decision == PermissionDecision.DENY

    control = evaluate_action(db_session, action="system.status")
    assert control.decision == PermissionDecision.ALLOW


def test_action_logger_redacts_secrets_and_email_body(db_session: Session) -> None:
    result = evaluate_action(
        db_session,
        action="gmail.send",
        payload={"to": "bob@example.com", "api_key": "secret-123", "email_body": "private text"},
    )
    entry = db_session.get(ActionLog, result.log_id)
    assert entry is not None
    assert entry.payload_summary["api_key"] == "[REDACTED]"
    assert entry.payload_summary["email_body"] == "[REDACTED]"
    assert entry.payload_summary["to"] == "bob@example.com"
