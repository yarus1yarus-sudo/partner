from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from core.governance import (
    create_approval_request,
    init_governance_tables,
    sweep_expired_governance,
    verify_and_consume_approval,
)
from core.task_queue import (
    TaskRecord,
    TaskStatus,
    build_trusted_context,
    claim_next_task,
    complete_task,
    fail_task,
    init_task_queue,
    recover_interrupted_tasks,
)
from security.permissions import AccessDecision, AutonomyMode, evaluate_action, normalize_mode
from storage.database import init_db, write_audit_event

TaskHandler = Callable[[TaskRecord], dict[str, Any] | None]


def startup_recovery(db_path: str | Path, *, workspace_id: Any = None) -> int:
    init_db(db_path)
    init_task_queue(db_path)
    init_governance_tables(db_path)
    sweep_expired_governance(db_path)
    ws = None
    if workspace_id is not None:
        raw_ws = workspace_id[0] if isinstance(workspace_id, tuple) else workspace_id
        ws = str(raw_ws).strip() or None
    return recover_interrupted_tasks(db_path, workspace_id=ws, requeue=True)


def run_next_task(
    db_path: str | Path,
    *,
    workspace_id: Any,
    handlers: dict[str, TaskHandler],
    autonomy_mode: str | None = None,
    actor_id: Any = None,
    owner_id: Any = None,
) -> TaskRecord | None:
    raw_ws = workspace_id[0] if isinstance(workspace_id, tuple) else workspace_id
    try:
        ws = int(str(raw_ws).strip()) if raw_ws is not None and str(raw_ws).strip().isdigit() else None
    except Exception:
        ws = None

    if ws is None:
        return None

    sweep_expired_governance(db_path)
    task = claim_next_task(db_path, workspace_id=ws)
    if task is None:
        return None

    ctx, ctx_error = build_trusted_context(db_path, task)
    if ctx is None:
        reason = ctx_error or "Не удалось сформировать доверенный контекст задачи"
        write_audit_event(
            db_path,
            event_type="trusted_context",
            decision="DENY",
            details={"reason": reason, "task_id": task.task_id},
            actor_id=actor_id,
            owner_id=owner_id,
            workspace_id=ws,
            task_id=task.task_id,
            operation_type=task.operation_type,
        )
        return fail_task(
            db_path,
            task_id=task.task_id,
            error_message=reason,
            lease_token=task.lease_token,
            lease_version=task.lease_version,
        )

    effective_actor = actor_id if actor_id is not None else ctx.owner_id
    policy = evaluate_action(
        db_path=db_path,
        workspace_id=ctx.workspace_id,
        target_workspace_id=ctx.workspace_id,
        operation_type=ctx.operation_type,
        autonomy_mode=ctx.autonomy_mode,
        actor_id=effective_actor,
        owner_id=ctx.owner_id,
        task_id=ctx.task_id,
        is_mutating=ctx.is_mutating,
        is_paid=ctx.is_paid,
        details={
            "stage": "before_execute",
            "lease_version": ctx.lease_version,
            "trusted_mode": ctx.autonomy_mode,
        },
        log_to_audit=True,
    )

    if policy.decision == AccessDecision.REQUIRE_APPROVAL:
        create_approval_request(db_path, task=task)
        return fail_task(
            db_path,
            task_id=task.task_id,
            error_message=policy.reason,
            lease_token=task.lease_token,
            lease_version=task.lease_version,
            target_status=TaskStatus.WAITING_APPROVAL,
        )

    if policy.decision != AccessDecision.ALLOW:
        return fail_task(
            db_path,
            task_id=task.task_id,
            error_message=f"Остановлено политикой доступа: {policy.reason}",
            lease_token=task.lease_token,
            lease_version=task.lease_version,
        )

    trusted_task = TaskRecord(
        task_id=task.task_id,
        workspace_id=ctx.workspace_id,
        owner_id=ctx.owner_id,
        operation_type=ctx.operation_type,
        status=task.status,
        is_mutating=ctx.is_mutating,
        is_paid=ctx.is_paid,
        payload=ctx.payload,
        result=task.result,
        error_message=task.error_message,
        lease_token=task.lease_token,
        lease_version=ctx.lease_version,
        created_at=task.created_at,
        updated_at=task.updated_at,
    )

    if normalize_mode(ctx.autonomy_mode) == AutonomyMode.APPROVAL and (ctx.is_mutating or ctx.is_paid):
        ok_approval, approval_msg = verify_and_consume_approval(
            db_path,
            task=trusted_task,
            actor_id=effective_actor,
        )
        if not ok_approval:
            return fail_task(
                db_path,
                task_id=task.task_id,
                error_message=approval_msg,
                lease_token=task.lease_token,
                lease_version=task.lease_version,
                target_status=TaskStatus.WAITING_APPROVAL,
            )

    handler = handlers.get(ctx.operation_type)
    if handler is None:
        return fail_task(
            db_path,
            task_id=task.task_id,
            error_message=f"Нет обработчика для операции '{ctx.operation_type}'",
            lease_token=task.lease_token,
            lease_version=task.lease_version,
        )

    try:
        output = handler(trusted_task)
        completed = complete_task(
            db_path,
            task_id=task.task_id,
            result=output or {"status": "ok"},
            lease_token=task.lease_token,
            lease_version=task.lease_version,
        )
        if completed is None:
            write_audit_event(
                db_path,
                event_type="task_execution",
                decision="LEASE_CONFLICT",
                details={"reason": "Потеряна аренда задачи до фиксации результата"},
                actor_id=effective_actor,
                owner_id=ctx.owner_id,
                workspace_id=ctx.workspace_id,
                task_id=task.task_id,
                operation_type=ctx.operation_type,
            )
            return None

        write_audit_event(
            db_path,
            event_type="task_execution",
            decision="COMPLETED",
            details={"result": output or {"status": "ok"}},
            actor_id=effective_actor,
            owner_id=ctx.owner_id,
            workspace_id=ctx.workspace_id,
            task_id=task.task_id,
            operation_type=ctx.operation_type,
        )
        return completed
    except Exception as exc:
        failed = fail_task(
            db_path,
            task_id=task.task_id,
            error_message=str(exc),
            lease_token=task.lease_token,
            lease_version=task.lease_version,
        )
        write_audit_event(
            db_path,
            event_type="task_execution",
            decision="FAILED",
            details={"error": str(exc)},
            actor_id=effective_actor,
            owner_id=ctx.owner_id,
            workspace_id=ctx.workspace_id,
            task_id=task.task_id,
            operation_type=ctx.operation_type,
        )
        return failed