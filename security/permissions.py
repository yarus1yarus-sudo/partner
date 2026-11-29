from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import json
from typing import Any

from storage.database import write_audit_event


class AutonomyMode(str, Enum):
    AUTOMATIC = "AUTOMATIC"
    APPROVAL = "APPROVAL"
    MANUAL = "MANUAL"
    DISABLED = "DISABLED"


class AccessDecision(str, Enum):
    ALLOW = "ALLOW"
    REQUIRE_APPROVAL = "REQUIRE_APPROVAL"
    DENY = "DENY"


@dataclass(frozen=True)
class PolicyResult:
    decision: AccessDecision
    reason: str
    workspace_id: str
    operation_type: str


def normalize_mode(raw_mode: str | None) -> AutonomyMode:
    if not raw_mode:
        return AutonomyMode.APPROVAL
    cleaned = raw_mode.strip().upper()
    try:
        return AutonomyMode(cleaned)
    except ValueError:
        return AutonomyMode.DISABLED


def evaluate_action(
    *,
    db_path: str,
    workspace_id: Any,
    target_workspace_id: Any,
    operation_type: str,
    autonomy_mode: str | None,
    actor_id: Any = None,
    owner_id: Any = None,
    task_id: str | None = None,
    is_mutating: bool = True,
    details: dict[str, Any] | None = None,
    log_to_audit: bool = True,
) -> PolicyResult:
    if isinstance(workspace_id, tuple):
        workspace_id = workspace_id[0] if workspace_id else ""
    if isinstance(target_workspace_id, tuple):
        target_workspace_id = target_workspace_id[0] if target_workspace_id else ""

    ws = str(workspace_id if workspace_id is not None else "").strip()
    target_ws = (
        str(target_workspace_id).strip()
        if target_workspace_id is not None
        else ws
    )
    op = (operation_type or "unknown_operation").strip()
    mode = normalize_mode(autonomy_mode)

    if not ws:
        result = PolicyResult(
            decision=AccessDecision.DENY,
            reason="Не указан workspace_id",
            workspace_id="",
            operation_type=op,
        )
    elif target_ws != ws:
        result = PolicyResult(
            decision=AccessDecision.DENY,
            reason=f"Нарушена изоляция пространства: запрос в '{target_ws}' из '{ws}'",
            workspace_id=ws,
            operation_type=op,
        )
    elif mode == AutonomyMode.DISABLED:
        result = PolicyResult(
            decision=AccessDecision.DENY,
            reason="Автономность отключена (режим DISABLED)",
            workspace_id=ws,
            operation_type=op,
        )
    elif mode == AutonomyMode.MANUAL:
        result = PolicyResult(
            decision=AccessDecision.DENY,
            reason="Автоматическое выполнение запрещено (режим MANUAL)",
            workspace_id=ws,
            operation_type=op,
        )
    elif mode == AutonomyMode.APPROVAL:
        if not is_mutating:
            result = PolicyResult(
                decision=AccessDecision.ALLOW,
                reason="Безопасное чтение разрешено в режиме APPROVAL",
                workspace_id=ws,
                operation_type=op,
            )
        else:
            result = PolicyResult(
                decision=AccessDecision.REQUIRE_APPROVAL,
                reason="Требуется подтверждение пользователя (режим APPROVAL)",
                workspace_id=ws,
                operation_type=op,
            )
    else:
        result = PolicyResult(
            decision=AccessDecision.ALLOW,
            reason="Действие разрешено автоматически (режим AUTOMATIC)",
            workspace_id=ws,
            operation_type=op,
        )

    if log_to_audit:
        audit_payload = {
            "mode": mode.value,
            "target_workspace_id": target_ws,
            "is_mutating": is_mutating,
            "reason": result.reason,
        }
        if details:
            audit_payload["details"] = details

        write_audit_event(
            db_path,
            event_type="policy_evaluation",
            decision=result.decision.value,
            details=json.dumps(audit_payload, ensure_ascii=False),
            actor_id=str(actor_id) if actor_id is not None else None,
            owner_id=str(owner_id) if owner_id is not None else None,
            workspace_id=ws or None,
            task_id=task_id,
            operation_type=op,
        )

    return result