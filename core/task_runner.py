from __future__ import annotations

from collections.abc import Callable
import json
from typing import Any

from core.task_queue import (
    TaskRecord,
    claim_next_task,
    complete_task,
    fail_task,
    init_task_queue,
    recover_interrupted_tasks,
)
from security.permissions import AccessDecision, evaluate_action
from storage.database import init_db, write_audit_event

TaskHandler = Callable[[TaskRecord], dict[str, Any] | None]


def startup_recovery(db_path: str, *, workspace_id: Any = None) -> int:
    init_db(db_path)
    init_task_queue(db_path)
    ws = None
    if workspace_id is not None:
        raw_ws = workspace_id[0] if isinstance(workspace_id, tuple) else workspace_id
        ws = str(raw_ws).strip() or None
    return recover_interrupted_tasks(db_path, workspace_id=ws, requeue=True)


def run_next_task(
    db_path: str,
    *,
    workspace_id: Any,
    handlers: dict[str, TaskHandler],
    autonomy_mode: str = "AUTOMATIC",
    actor_id: Any = None,
    owner_id: Any = None,
) -> TaskRecord | None:
    raw_ws = workspace_id[0] if isinstance(workspace_id, tuple) else workspace_id
    ws = str(raw_ws or "").strip()
    if not ws:
        return None

    task = claim_next_task(db_path, workspace_id=ws)
    if task is None:
        return None

    policy = evaluate_action(
        db_path=db_path,
        workspace_id=ws,
        target_workspace_id=ws,
        operation_type=task.operation_type,
        autonomy_mode=autonomy_mode,
        actor_id=actor_id,
        owner_id=owner_id,
        task_id=task.task_id,
        is_mutating=task.is_mutating,
        details={"stage": "before_execute", "payload": task.payload},
        log_to_audit=True,
    )

    if policy.decision != AccessDecision.ALLOW:
        return fail_task(
            db_path,
            task_id=task.task_id,
            error_message=f"Остановлено политикой доступа: {policy.reason}",
        )

    handler = handlers.get(task.operation_type)
    if handler is None:
        return fail_task(
            db_path,
            task_id=task.task_id,
            error_message=f"Нет обработчика для операции '{task.operation_type}'",
        )

    try:
        output = handler(task)
        completed = complete_task(db_path, task_id=task.task_id, result=output or {"status": "ok"})
        write_audit_event(
            db_path,
            event_type="task_execution",
            decision="COMPLETED",
            details=json.dumps({"result": output or {"status": "ok"}}, ensure_ascii=False),
            actor_id=str(actor_id) if actor_id is not None else None,
            owner_id=str(owner_id) if owner_id is not None else None,
            workspace_id=ws,
            task_id=task.task_id,
            operation_type=task.operation_type,
        )
        return completed
    except Exception as exc:
        failed = fail_task(db_path, task_id=task.task_id, error_message=str(exc))
        write_audit_event(
            db_path,
            event_type="task_execution",
            decision="FAILED",
            details=json.dumps({"error": str(exc)}, ensure_ascii=False),
            actor_id=str(actor_id) if actor_id is not None else None,
            owner_id=str(owner_id) if owner_id is not None else None,
            workspace_id=ws,
            task_id=task.task_id,
            operation_type=task.operation_type,
        )
        return failed