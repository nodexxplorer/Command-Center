from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sqlalchemy.orm import Session

from app.services.action_logger import log_action
from app.services.kill_switch import get_or_create_system_state


class PermissionDecision(StrEnum):
    ALLOW = "allow"
    DRY_RUN = "dry_run"
    REQUIRE_APPROVAL = "require_approval"
    DENY = "deny"


# Actions that are safe to run autonomously (unless dry-run applies to writes).
AUTONOMOUS_READ_ACTIONS: frozenset[str] = frozenset(
    {
        "system.status",
        "system.heartbeat",
        "telegram.reply",
        "briefing.read_sources",
        "briefing.send",
        "github.read",
        "calendar.read",
        "gmail.read",
        "memory.search",
        "task.list",
    }
)

AUTONOMOUS_WRITE_ACTIONS: frozenset[str] = frozenset(
    {
        "note.save",
        "task.create",
        "task.update",
        "task.complete",
        "reminder.create",
        "calendar.event.create_personal",
        "calendar.event.update_personal",
        "memory.save",
        "gmail.draft.create",
    }
)

# Actions that ALWAYS require explicit owner approval before execution.
APPROVAL_REQUIRED_ACTIONS: frozenset[str] = frozenset(
    {
        "gmail.send",
        "calendar.event.invite",
        "calendar.event.delete",
        "task.delete",
        "memory.delete",
        "memory.merge",
        "infra.change",
        "github.write",
    }
)

# Explicitly forbidden actions (e.g. email deletion is switched off in Phase 6).
BLOCKED_ACTIONS: frozenset[str] = frozenset(
    {
        "gmail.delete",
        "system.export_secrets",
    }
)

# Control actions allowed even while the kill switch is active.
CONTROL_ACTIONS: frozenset[str] = frozenset(
    {
        "system.status",
        "system.kill_switch",
        "telegram.reply",
    }
)


@dataclass(frozen=True)
class PermissionResult:
    decision: PermissionDecision
    reason: str
    log_id: int
    dry_run: bool = False

    @property
    def may_execute(self) -> bool:
        return self.decision == PermissionDecision.ALLOW


def evaluate_action(
    db: Session,
    *,
    action: str,
    actor: str = "assistant",
    source: str = "internal",
    payload: dict[str, Any] | None = None,
    triggered_by_untrusted_content: bool = False,
    has_external_recipients: bool = False,
) -> PermissionResult:
    """Single backend-enforced permission gateway for every assistant action.

    Rules (from Command Center blueprint):
    1. Explicitly blocked or unknown actions are denied and logged.
    2. When kill switch is enabled, only control actions may proceed.
    3. Any write/outbound action triggered by untrusted/external content
       (email, web page, PDF, GitHub issue/PR) requires explicit approval.
    4. Sending, deleting, inviting, or changing infrastructure requires approval.
    5. Safe write actions run in dry-run mode while dry_run_mode is enabled.
    """
    state = get_or_create_system_state(db)
    is_write_or_outbound = action not in AUTONOMOUS_READ_ACTIONS

    # 1. Explicit block list
    if action in BLOCKED_ACTIONS:
        entry = log_action(
            db,
            action=action,
            actor=actor,
            source=source,
            decision=PermissionDecision.DENY.value,
            status="blocked",
            reason="Action is explicitly blocked by backend policy.",
            triggered_by_untrusted_content=triggered_by_untrusted_content,
            payload=payload,
        )
        return PermissionResult(PermissionDecision.DENY, entry.reason, entry.id)

    # 2. Kill switch enforcement
    if state.kill_switch_enabled and action not in CONTROL_ACTIONS:
        entry = log_action(
            db,
            action=action,
            actor=actor,
            source=source,
            decision=PermissionDecision.DENY.value,
            status="blocked",
            reason="Kill switch is enabled; action paused.",
            triggered_by_untrusted_content=triggered_by_untrusted_content,
            payload=payload,
        )
        return PermissionResult(PermissionDecision.DENY, entry.reason, entry.id)

    # 3. Unknown action -> fail closed
    if (
        action not in AUTONOMOUS_READ_ACTIONS
        and action not in AUTONOMOUS_WRITE_ACTIONS
        and action not in APPROVAL_REQUIRED_ACTIONS
        and action not in CONTROL_ACTIONS
    ):
        entry = log_action(
            db,
            action=action,
            actor=actor,
            source=source,
            decision=PermissionDecision.DENY.value,
            status="blocked",
            reason="Unknown action; denied by default (fail-closed).",
            triggered_by_untrusted_content=triggered_by_untrusted_content,
            payload=payload,
        )
        return PermissionResult(PermissionDecision.DENY, entry.reason, entry.id)

    # 4. External/untrusted content guard
    if triggered_by_untrusted_content and is_write_or_outbound:
        entry = log_action(
            db,
            action=action,
            actor=actor,
            source=source,
            decision=PermissionDecision.REQUIRE_APPROVAL.value,
            status="pending_approval",
            reason="Action triggered after reading outside/untrusted content requires owner approval.",
            triggered_by_untrusted_content=True,
            payload=payload,
        )
        return PermissionResult(PermissionDecision.REQUIRE_APPROVAL, entry.reason, entry.id)

    # 5. Risky actions or external recipients always require owner approval
    if action in APPROVAL_REQUIRED_ACTIONS or has_external_recipients:
        reason = (
            "Action involves external recipients and requires owner approval."
            if has_external_recipients and action not in APPROVAL_REQUIRED_ACTIONS
            else "Send, delete, invite, or infrastructure change requires owner approval."
        )
        entry = log_action(
            db,
            action=action,
            actor=actor,
            source=source,
            decision=PermissionDecision.REQUIRE_APPROVAL.value,
            status="pending_approval",
            reason=reason,
            triggered_by_untrusted_content=triggered_by_untrusted_content,
            payload=payload,
        )
        return PermissionResult(PermissionDecision.REQUIRE_APPROVAL, entry.reason, entry.id)

    # 6. Dry-run mode for write actions during the first two weeks
    if state.dry_run_mode and action in AUTONOMOUS_WRITE_ACTIONS:
        entry = log_action(
            db,
            action=action,
            actor=actor,
            source=source,
            decision=PermissionDecision.DRY_RUN.value,
            status="proposed",
            reason="Dry-run mode is enabled; write action was proposed and logged only.",
            triggered_by_untrusted_content=triggered_by_untrusted_content,
            dry_run=True,
            payload=payload,
        )
        return PermissionResult(PermissionDecision.DRY_RUN, entry.reason, entry.id, dry_run=True)

    # 7. Allowed
    entry = log_action(
        db,
        action=action,
        actor=actor,
        source=source,
        decision=PermissionDecision.ALLOW.value,
        status="executed",
        reason="Action permitted by policy.",
        triggered_by_untrusted_content=triggered_by_untrusted_content,
        payload=payload,
    )
    return PermissionResult(PermissionDecision.ALLOW, entry.reason, entry.id)
