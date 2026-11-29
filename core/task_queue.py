from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
import json
import sqlite3
from typing import Any
import uuid

from security.permissions import AccessDecision, evaluate_action
from storage.database import write_audit_event


class TaskStatus(str, Enum):
    PENDING = "PENDING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True)
class TaskRecord:
    task_id: str
    workspace_id: str
    operation_type: str
    status: TaskStatus
    is_mutating: bool
    payload: dict[str, Any]
    result: dict[str, Any] | None
    error_message: str | None
    created_at: str
    updated_at: str


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def init_task_queue(db_path: str) -> None:
    with _connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS task_queue (
                task_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                operation_type TEXT NOT NULL,
                status TEXT NOT NULL,
                is_mutating INTEGER NOT NULL DEFAULT 1,
                idempotency_key TEXT,
                payload_json TEXT NOT NULL,
                result_json TEXT,
                error_message TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(workspace_id, idempotency_key)
            )
            """
        )
        conn.commit()


def recover_interrupted_tasks(
    db_path: str,
    *,
    workspace_id: str | None = None,
    requeue: bool = True,
) -> int:
    now = _now_iso()
    target_status = TaskStatus.PENDING.value if requeue else TaskStatus.FAILED.value
    error_msg = (
        "Восстановлено после аварийного завершения процесса"
        if requeue
        else "Прервано при аварийном завершении процесса"
    )

    with _connect(db_path) as conn:
        if workspace_id:
            cur = conn.execute(
                """
                UPDATE task_queue
                SET status = ?, error_message = ?, updated_at = ?
                WHERE status = ? AND workspace_id = ?
                """,
                (target_status, error_msg, now, TaskStatus.RUNNING.value, str(workspace_id)),
            )
        else:
            cur = conn.execute(
                """
                UPDATE task_queue
                SET status = ?, error_message = ?, updated_at = ?
                WHERE status = ?
                """,
                (target_status, error_msg, now, TaskStatus.RUNNING.value),
            )
        conn.commit()
        count = cur.rowcount or 0

    if count > 0:
        write_audit_event(
            db_path,
            event_type="task_recovery",
            decision="RECOVERED",
            details=json.dumps(
                {
                    "recovered_count": count,
                    "new_status": target_status,
                    "requeue": requeue,
                },
                ensure_ascii=False,
            ),
            workspace_id=str(workspace_id) if workspace_id else None,
            operation_type="recover_interrupted_tasks",
        )

    return count


def enqueue_task(
    db_path: str,
    *,
    workspace_id: Any,
    operation_type: str,
    payload: dict[str, Any] | None = None,
    is_mutating: bool = True,
    idempotency_key: str | None = None,
    autonomy_mode: str = "APPROVAL",
    actor_id: Any = None,
    owner_id: Any = None,
) -> TaskRecord:
    if isinstance(workspace_id, tuple):
        workspace_id = workspace_id[0] if workspace_id else ""
    ws = str(workspace_id or "").strip()
    if not ws:
        raise ValueError("Не указан workspace_id для постановки задачи в очередь")

    task_id = str(uuid.uuid4())
    now = _now_iso()
    clean_payload = payload or {}

    policy = evaluate_action(
        db_path=db_path,
        workspace_id=ws,
        target_workspace_id=ws,
        operation_type=operation_type,
        autonomy_mode=autonomy_mode,
        actor_id=actor_id,
        owner_id=owner_id,
        task_id=task_id,
        is_mutating=is_mutating,
        details={"payload": clean_payload},
        log_to_audit=True,
    )

    if policy.decision == AccessDecision.DENY:
        initial_status = TaskStatus.CANCELLED
        error_msg: str | None = policy.reason
    elif policy.decision == AccessDecision.REQUIRE_APPROVAL:
        initial_status = TaskStatus.WAITING_APPROVAL
        error_msg = None
    else:
        initial_status = TaskStatus.PENDING
        error_msg = None

    with _connect(db_path) as conn:
        if idempotency_key:
            existing = conn.execute(
                """
                SELECT * FROM task_queue
                WHERE workspace_id = ? AND idempotency_key = ?
                """,
                (ws, idempotency_key),
            ).fetchone()
            if existing is not None:
                return _row_to_task(existing)

        conn.execute(
            """
            INSERT INTO task_queue (
                task_id, workspace_id, operation_type, status, is_mutating,
                idempotency_key, payload_json, result_json, error_message,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)
            """,
            (
                task_id,
                ws,
                operation_type,
                initial_status.value,
                1 if is_mutating else 0,
                idempotency_key,
                json.dumps(clean_payload, ensure_ascii=False),
                error_msg,
                now,
                now,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM task_queue WHERE task_id = ?",
            (task_id,),
        ).fetchone()

    return _row_to_task(row)


def claim_next_task(db_path: str, *, workspace_id: Any) -> TaskRecord | None:
    if isinstance(workspace_id, tuple):
        workspace_id = workspace_id[0] if workspace_id else ""
    ws = str(workspace_id or "").strip()
    if not ws:
        return None

    now = _now_iso()
    with _connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT * FROM task_queue
            WHERE workspace_id = ? AND status = ?
            ORDER BY created_at ASC
            LIMIT 1
            """,
            (ws, TaskStatus.PENDING.value),
        ).fetchone()
        if row is None:
            return None

        task_id = row["task_id"]
        conn.execute(
            """
            UPDATE task_queue
            SET status = ?, updated_at = ?
            WHERE task_id = ? AND status = ?
            """,
            (TaskStatus.RUNNING.value, now, task_id, TaskStatus.PENDING.value),
        )
        conn.commit()
        updated = conn.execute(
            "SELECT * FROM task_queue WHERE task_id = ?",
            (task_id,),
        ).fetchone()

    return _row_to_task(updated) if updated else None


def approve_task(db_path: str, *, task_id: str) -> TaskRecord | None:
    now = _now_iso()
    with _connect(db_path) as conn:
        cur = conn.execute(
            """
            UPDATE task_queue
            SET status = ?, updated_at = ?
            WHERE task_id = ? AND status = ?
            """,
            (TaskStatus.PENDING.value, now, task_id, TaskStatus.WAITING_APPROVAL.value),
        )
        conn.commit()
        if (cur.rowcount or 0) == 0:
            return None
        row = conn.execute("SELECT * FROM task_queue WHERE task_id = ?", (task_id,)).fetchone()
    return _row_to_task(row) if row else None


def complete_task(
    db_path: str,
    *,
    task_id: str,
    result: dict[str, Any] | None = None,
) -> TaskRecord | None:
    now = _now_iso()
    with _connect(db_path) as conn:
        cur = conn.execute(
            """
            UPDATE task_queue
            SET status = ?, result_json = ?, error_message = NULL, updated_at = ?
            WHERE task_id = ?
            """,
            (
                TaskStatus.COMPLETED.value,
                json.dumps(result or {}, ensure_ascii=False),
                now,
                task_id,
            ),
        )
        conn.commit()
        if (cur.rowcount or 0) == 0:
            return None
        row = conn.execute("SELECT * FROM task_queue WHERE task_id = ?", (task_id,)).fetchone()
    return _row_to_task(row) if row else None


def fail_task(db_path: str, *, task_id: str, error_message: str) -> TaskRecord | None:
    now = _now_iso()
    with _connect(db_path) as conn:
        cur = conn.execute(
            """
            UPDATE task_queue
            SET status = ?, error_message = ?, updated_at = ?
            WHERE task_id = ?
            """,
            (TaskStatus.FAILED.value, error_message, now, task_id),
        )
        conn.commit()
        if (cur.rowcount or 0) == 0:
            return None
        row = conn.execute("SELECT * FROM task_queue WHERE task_id = ?", (task_id,)).fetchone()
    return _row_to_task(row) if row else None


def _row_to_task(row: sqlite3.Row) -> TaskRecord:
    raw_result = row["result_json"]
    return TaskRecord(
        task_id=row["task_id"],
        workspace_id=row["workspace_id"],
        operation_type=row["operation_type"],
        status=TaskStatus(row["status"]),
        is_mutating=bool(row["is_mutating"]),
        payload=json.loads(row["payload_json"]) if row["payload_json"] else {},
        result=json.loads(raw_result) if raw_result else None,
        error_message=row["error_message"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )