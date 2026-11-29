from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import json
from pathlib import Path
from typing import Any

from storage.database import get_connection, write_audit_event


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


def _parse_int_id(raw: Any) -> int | None:
    if isinstance(raw, tuple):
        raw = raw[0] if raw else None
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    s = str(raw).strip()
    return int(s) if s.isdigit() else None


def evaluate_action(
    *,
    db_path: str | Path,
    workspace_id: Any,
    target_workspace_id: Any,
    operation_type: str,
    autonomy_mode: str | None = None,
    actor_id: Any = None,
    owner_id: Any = None,
    task_id: str | None = None,
    is_mutating: bool = True,
    is_paid: bool = False,
    details: dict[str, Any] | None = None,
    log_to_audit: bool = True,
) -> PolicyResult:
    ws_num = _parse_int_id(workspace_id)
    target_ws_num = _parse_int_id(target_workspace_id if target_workspace_id is not None else workspace_id)
    actor_num = _parse_int_id(actor_id)
    owner_num = _parse_int_id(owner_id)
    op = (operation_type or "unknown_operation").strip()

    ws_str = str(ws_num) if ws_num is not None else ""
    target_ws_str = str(target_ws_num) if target_ws_num is not None else ""

    ws_row: dict[str, Any] | None = None
    if ws_num is not None:
        try:
            with get_connection(db_path) as conn:
                row = conn.execute(
                    """
                    SELECT w.id, w.owner_id, w.autonomy_mode, w.paid_mode_enabled,
                           u.role AS owner_role, u.is_active AS owner_is_active
                    FROM workspaces w
                    JOIN users u ON u.id = w.owner_id
                    WHERE w.id = ?
                    """,
                    (ws_num,),
                ).fetchone()
                if row is not None:
                    ws_row = dict(row)
        except Exception as exc:
            result = PolicyResult(
                decision=AccessDecision.DENY,
                reason=f"Ошибка проверки БД при оценке политики: {exc}",
                workspace_id=ws_str,
                operation_type=op,
            )
            if log_to_audit:
                write_audit_event(
                    db_path,
                    event_type="policy_evaluation",
                    decision=result.decision.value,
                    details={"reason": result.reason, "error": str(exc)},
                    actor_id=actor_num,
                    owner_id=owner_num,
                    workspace_id=ws_num,
                    task_id=task_id,
                    operation_type=op,
                )
            return result

    effective_mode_raw = ws_row["autonomy_mode"] if ws_row is not None else autonomy_mode
    mode = normalize_mode(effective_mode_raw)

    if ws_num is None:
        result = PolicyResult(
            decision=AccessDecision.DENY,
            reason="Не указан корректный workspace_id",
            workspace_id="",
            operation_type=op,
        )
    elif target_ws_num is None or target_ws_num != ws_num:
        result = PolicyResult(
            decision=AccessDecision.DENY,
            reason=f"Нарушена изоляция пространства: запрос в '{target_ws_str}' из '{ws_str}'",
            workspace_id=ws_str,
            operation_type=op,
        )
    elif ws_row is None:
        result = PolicyResult(
            decision=AccessDecision.DENY,
            reason=f"Рабочее пространство #{ws_num} не найдено в базе данных",
            workspace_id=ws_str,
            operation_type=op,
        )
    elif not bool(ws_row["owner_is_active"]):
        result = PolicyResult(
            decision=AccessDecision.DENY,
            reason="Учётная запись владельца рабочего пространства заблокирована или неактивна",
            workspace_id=ws_str,
            operation_type=op,
        )
    elif owner_num is not None and owner_num != int(ws_row["owner_id"]):
        result = PolicyResult(
            decision=AccessDecision.DENY,
            reason="Несоответствие владельца рабочего пространства данным базы",
            workspace_id=ws_str,
            operation_type=op,
        )
    elif actor_num is not None and actor_num != int(ws_row["owner_id"]) and ws_row["owner_role"] != "creator":
        result = PolicyResult(
            decision=AccessDecision.DENY,
            reason="Инициатор не имеет прав в указанном рабочем пространстве",
            workspace_id=ws_str,
            operation_type=op,
        )
    elif is_paid and not bool(ws_row["paid_mode_enabled"]):
        result = PolicyResult(
            decision=AccessDecision.DENY,
            reason="Платные операции запрещены: платный режим не активирован",
            workspace_id=ws_str,
            operation_type=op,
        )
    elif mode == AutonomyMode.DISABLED:
        result = PolicyResult(
            decision=AccessDecision.DENY,
            reason="Автономность отключена (режим DISABLED)",
            workspace_id=ws_str,
            operation_type=op,
        )
    elif mode == AutonomyMode.MANUAL:
        result = PolicyResult(
            decision=AccessDecision.DENY,
            reason="Автоматическое выполнение запрещено (режим MANUAL)",
            workspace_id=ws_str,
            operation_type=op,
        )
    elif mode == AutonomyMode.APPROVAL:
        if not is_mutating and not is_paid:
            result = PolicyResult(
                decision=AccessDecision.ALLOW,
                reason="Безопасное чтение разрешено в режиме APPROVAL",
                workspace_id=ws_str,
                operation_type=op,
            )
        else:
            result = PolicyResult(
                decision=AccessDecision.REQUIRE_APPROVAL,
                reason="Требуется подтверждение пользователя (режим APPROVAL)",
                workspace_id=ws_str,
                operation_type=op,
            )
    else:
        result = PolicyResult(
            decision=AccessDecision.ALLOW,
            reason="Действие разрешено автоматически (режим AUTOMATIC)",
            workspace_id=ws_str,
            operation_type=op,
        )

    if log_to_audit:
        audit_payload: dict[str, Any] = {
            "mode": mode.value,
            "target_workspace_id": target_ws_str,
            "is_mutating": is_mutating,
            "is_paid": is_paid,
            "reason": result.reason,
        }
        if details:
            audit_payload["details"] = details

        write_audit_event(
            db_path,
            event_type="policy_evaluation",
            decision=result.decision.value,
            details=json.dumps(audit_payload, ensure_ascii=False),
            actor_id=actor_num,
            owner_id=owner_num if owner_num is not None else (int(ws_row["owner_id"]) if ws_row else None),
            workspace_id=ws_num,
            task_id=task_id,
            operation_type=op,
        )

    return result