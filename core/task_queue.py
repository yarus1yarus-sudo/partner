from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from security.permissions import AccessDecision, evaluate_action
from storage.database import get_connection, write_audit_event


class TaskStatus(str, Enum):
    PENDING = "PENDING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    WAITING_MANUAL = "WAITING_MANUAL"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True)
class TrustedExecutionContext:
    task_id: str
    workspace_id: int
    owner_id: int
    owner_role: str
    owner_is_active: bool
    operation_type: str
    autonomy_mode: str
    paid_mode_enabled: bool
    is_mutating: bool
    is_paid: bool
    lease_token: str | None
    lease_version: int
    payload: dict[str, Any]


@dataclass(frozen=True)
class TaskRecord:
    task_id: str
    workspace_id: int
    owner_id: int
    operation_type: str
    status: TaskStatus
    is_mutating: bool
    is_paid: bool
    payload: dict[str, Any]
    result: dict[str, Any] | None
    error_message: str | None
    lease_token: str | None
    lease_version: int
    created_at: str
    updated_at: str


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def compute_payload_checksum(operation_type: str, payload: dict[str, Any]) -> str:
    canonical = json.dumps(
        {"operation_type": operation_type, "payload": payload or {}},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _parse_ws_id(workspace_id: Any) -> int | None:
    if isinstance(workspace_id, tuple):
        workspace_id = workspace_id[0] if workspace_id else None
    if workspace_id is None or isinstance(workspace_id, bool):
        return None
    if isinstance(workspace_id, int):
        return workspace_id
    s = str(workspace_id).strip()
    return int(s) if s.isdigit() else None


def _ensure_queue_columns(conn: sqlite3.Connection) -> None:
    cols = {
        r["name"]
        for r in conn.execute("PRAGMA table_info(task_queue)").fetchall()
    }
    additions = [
        ("owner_id", "INTEGER NOT NULL DEFAULT 1"),
        ("is_paid", "INTEGER NOT NULL DEFAULT 0"),
        ("lease_token", "TEXT"),
        ("lease_version", "INTEGER NOT NULL DEFAULT 0"),
        ("payload_checksum", "TEXT"),
    ]
    for col_name, col_def in additions:
        if col_name not in cols:
            conn.execute(f"ALTER TABLE task_queue ADD COLUMN {col_name} {col_def}")


def init_task_queue(db_path: str | Path) -> None:
    with get_connection(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS task_queue (
                task_id TEXT PRIMARY KEY,
                workspace_id INTEGER NOT NULL,
                owner_id INTEGER NOT NULL DEFAULT 1,
                operation_type TEXT NOT NULL,
                status TEXT NOT NULL,
                is_mutating INTEGER NOT NULL DEFAULT 1,
                is_paid INTEGER NOT NULL DEFAULT 0,
                idempotency_key TEXT,
                payload_json TEXT NOT NULL,
                payload_checksum TEXT,
                result_json TEXT,
                error_message TEXT,
                lease_token TEXT,
                lease_version INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(workspace_id, idempotency_key)
            )
            """
        )
        _ensure_queue_columns(conn)
        conn.commit()


def recover_interrupted_tasks(
    db_path: str | Path,
    *,
    workspace_id: Any = None,
    requeue: bool = True,
) -> int:
    init_task_queue(db_path)
    ws_num = _parse_ws_id(workspace_id)
    now = _now_iso()
    target_status = TaskStatus.PENDING.value if requeue else TaskStatus.FAILED.value
    error_msg = (
        "Восстановлено после аварийного завершения процесса"
        if requeue
        else "Прервано при аварийном завершении процесса"
    )

    with get_connection(db_path) as conn:
        if ws_num is not None:
            cur = conn.execute(
                """
                UPDATE task_queue
                SET status = ?, error_message = ?, lease_token = NULL, updated_at = ?
                WHERE status = ? AND workspace_id = ?
                """,
                (target_status, error_msg, now, TaskStatus.RUNNING.value, ws_num),
            )
        else:
            cur = conn.execute(
                """
                UPDATE task_queue
                SET status = ?, error_message = ?, lease_token = NULL, updated_at = ?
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
            details={
                "recovered_count": count,
                "new_status": target_status,
                "requeue": requeue,
            },
            workspace_id=ws_num,
            operation_type="recover_interrupted_tasks",
        )

    return count


def build_trusted_context(
    db_path: str | Path,
    task: TaskRecord,
) -> tuple[TrustedExecutionContext | None, str | None]:
    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT
                w.id AS workspace_id,
                w.owner_id AS owner_id,
                w.autonomy_mode AS autonomy_mode,
                w.paid_mode_enabled AS paid_mode_enabled,
                u.role AS owner_role,
                u.is_active AS owner_is_active
            FROM workspaces w
            JOIN users u ON u.id = w.owner_id
            WHERE w.id = ?
            """,
            (int(task.workspace_id),),
        ).fetchone()

    if row is None:
        return None, f"Рабочее пространство #{task.workspace_id} не найдено в базе данных"

    db_owner_id = int(row["owner_id"])
    owner_active = bool(row["owner_is_active"])
    if not owner_active:
        return None, "Учётная запись владельца рабочего пространства неактивна"

    # Запрещаем полагаться на данные владельца внутри payload: используем только доверенную БД
    ctx = TrustedExecutionContext(
        task_id=task.task_id,
        workspace_id=int(row["workspace_id"]),
        owner_id=db_owner_id,
        owner_role=str(row["owner_role"]),
        owner_is_active=owner_active,
        operation_type=task.operation_type,
        autonomy_mode=str(row["autonomy_mode"]),
        paid_mode_enabled=bool(row["paid_mode_enabled"]),
        is_mutating=bool(task.is_mutating),
        is_paid=bool(task.is_paid),
        lease_token=task.lease_token,
        lease_version=int(task.lease_version),
        payload=dict(task.payload or {}),
    )
    return ctx, None


def enqueue_task(
    db_path: str | Path,
    *,
    workspace_id: Any,
    operation_type: str,
    payload: dict[str, Any] | None = None,
    is_mutating: bool = True,
    is_paid: bool = False,
    idempotency_key: str | None = None,
    autonomy_mode: str | None = None,
    actor_id: Any = None,
    owner_id: Any = None,
) -> TaskRecord:
    init_task_queue(db_path)
    ws_num = _parse_ws_id(workspace_id)
    if ws_num is None:
        raise ValueError("Не указан корректный workspace_id для постановки задачи в очередь")

    op = str(operation_type or "").strip()
    if not op:
        raise ValueError("Не указан operation_type для задачи")

    task_id = str(uuid.uuid4())
    now = _now_iso()
    clean_payload = dict(payload or {})
    checksum = compute_payload_checksum(op, clean_payload)

    with get_connection(db_path) as conn:
        ws_row = conn.execute(
            """
            SELECT w.id, w.owner_id, w.autonomy_mode, w.paid_mode_enabled, u.is_active
            FROM workspaces w
            JOIN users u ON u.id = w.owner_id
            WHERE w.id = ?
            """,
            (ws_num,),
        ).fetchone()
        if ws_row is None:
            raise ValueError(f"Рабочее пространство #{ws_num} не найдено")
        trusted_owner_id = int(ws_row["owner_id"])
        effective_mode = str(ws_row["autonomy_mode"])

    policy = evaluate_action(
        db_path=db_path,
        workspace_id=ws_num,
        target_workspace_id=ws_num,
        operation_type=op,
        autonomy_mode=effective_mode,
        actor_id=actor_id if actor_id is not None else trusted_owner_id,
        owner_id=trusted_owner_id,
        task_id=task_id,
        is_mutating=bool(is_mutating),
        is_paid=bool(is_paid),
        details={"stage": "enqueue", "payload_checksum": checksum},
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

    with get_connection(db_path) as conn:
        if idempotency_key:
            existing = conn.execute(
                """
                SELECT * FROM task_queue
                WHERE workspace_id = ? AND idempotency_key = ?
                """,
                (ws_num, idempotency_key),
            ).fetchone()
            if existing is not None:
                return _row_to_task(existing)

        conn.execute(
            """
            INSERT INTO task_queue (
                task_id, workspace_id, owner_id, operation_type, status,
                is_mutating, is_paid, idempotency_key, payload_json,
                payload_checksum, result_json, error_message,
                lease_token, lease_version, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, NULL, 0, ?, ?)
            """,
            (
                task_id,
                ws_num,
                trusted_owner_id,
                op,
                initial_status.value,
                1 if is_mutating else 0,
                1 if is_paid else 0,
                idempotency_key,
                json.dumps(clean_payload, ensure_ascii=False),
                checksum,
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


def claim_next_task(
    db_path: str | Path,
    *,
    workspace_id: Any,
    lease_token: str | None = None,
) -> TaskRecord | None:
    init_task_queue(db_path)
    ws_num = _parse_ws_id(workspace_id)
    if ws_num is None:
        return None

    token = lease_token or str(uuid.uuid4())
    now = _now_iso()
    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT * FROM task_queue
            WHERE workspace_id = ? AND status = ?
            ORDER BY created_at ASC
            LIMIT 1
            """,
            (ws_num, TaskStatus.PENDING.value),
        ).fetchone()
        if row is None:
            return None

        task_id = row["task_id"]
        next_version = int(row["lease_version"] or 0) + 1
        cur = conn.execute(
            """
            UPDATE task_queue
            SET status = ?, lease_token = ?, lease_version = ?, updated_at = ?
            WHERE task_id = ? AND status = ?
            """,
            (TaskStatus.RUNNING.value, token, next_version, now, task_id, TaskStatus.PENDING.value),
        )
        conn.commit()
        if (cur.rowcount or 0) == 0:
            return None

        updated = conn.execute(
            "SELECT * FROM task_queue WHERE task_id = ?",
            (task_id,),
        ).fetchone()

    return _row_to_task(updated) if updated else None


def approve_task(db_path: str | Path, *, task_id: str, actor_id: Any = None) -> TaskRecord | None:
    now = _now_iso()
    with get_connection(db_path) as conn:
        row_before = conn.execute("SELECT * FROM task_queue WHERE task_id = ?", (task_id,)).fetchone()
        if row_before is None:
            return None
        cur = conn.execute(
            """
            UPDATE task_queue
            SET status = ?, error_message = NULL, updated_at = ?
            WHERE task_id = ? AND status = ?
            """,
            (TaskStatus.PENDING.value, now, task_id, TaskStatus.WAITING_APPROVAL.value),
        )
        conn.commit()
        if (cur.rowcount or 0) == 0:
            return None
        row = conn.execute("SELECT * FROM task_queue WHERE task_id = ?", (task_id,)).fetchone()

    if row is not None:
        write_audit_event(
            db_path,
            event_type="task_approval",
            decision="APPROVED",
            details={"task_id": task_id, "new_status": TaskStatus.PENDING.value},
            actor_id=actor_id,
            owner_id=row["owner_id"],
            workspace_id=row["workspace_id"],
            task_id=task_id,
            operation_type=row["operation_type"],
        )
    return _row_to_task(row) if row else None


def complete_task(
    db_path: str | Path,
    *,
    task_id: str,
    result: dict[str, Any] | None = None,
    lease_token: str | None = None,
    lease_version: int | None = None,
) -> TaskRecord | None:
    now = _now_iso()
    with get_connection(db_path) as conn:
        current = conn.execute("SELECT * FROM task_queue WHERE task_id = ?", (task_id,)).fetchone()
        if current is None:
            return None
        if lease_token is not None and current["lease_token"] != lease_token:
            return None
        if lease_version is not None and int(current["lease_version"] or 0) != int(lease_version):
            return None

        cur = conn.execute(
            """
            UPDATE task_queue
            SET status = ?, result_json = ?, error_message = NULL, lease_token = NULL, updated_at = ?
            WHERE task_id = ? AND status = ?
            """,
            (
                TaskStatus.COMPLETED.value,
                json.dumps(result or {}, ensure_ascii=False),
                now,
                task_id,
                TaskStatus.RUNNING.value,
            ),
        )
        conn.commit()
        if (cur.rowcount or 0) == 0:
            return None
        row = conn.execute("SELECT * FROM task_queue WHERE task_id = ?", (task_id,)).fetchone()
    return _row_to_task(row) if row else None


def fail_task(
    db_path: str | Path,
    *,
    task_id: str,
    error_message: str,
    lease_token: str | None = None,
    lease_version: int | None = None,
    target_status: TaskStatus = TaskStatus.FAILED,
) -> TaskRecord | None:
    now = _now_iso()
    with get_connection(db_path) as conn:
        current = conn.execute("SELECT * FROM task_queue WHERE task_id = ?", (task_id,)).fetchone()
        if current is None:
            return None
        if lease_token is not None and current["lease_token"] != lease_token:
            return None
        if lease_version is not None and int(current["lease_version"] or 0) != int(lease_version):
            return None

        clear_lease = None if target_status == TaskStatus.RUNNING else None
        cur = conn.execute(
            """
            UPDATE task_queue
            SET status = ?, error_message = ?, lease_token = ?, updated_at = ?
            WHERE task_id = ?
            """,
            (target_status.value, error_message, clear_lease, now, task_id),
        )
        conn.commit()
        if (cur.rowcount or 0) == 0:
            return None
        row = conn.execute("SELECT * FROM task_queue WHERE task_id = ?", (task_id,)).fetchone()
    return _row_to_task(row) if row else None


def _row_to_task(row: sqlite3.Row) -> TaskRecord:
    raw_result = row["result_json"]
    cols = set(row.keys())
    return TaskRecord(
        task_id=str(row["task_id"]),
        workspace_id=int(row["workspace_id"]),
        owner_id=int(row["owner_id"]) if "owner_id" in cols and row["owner_id"] is not None else 0,
        operation_type=str(row["operation_type"]),
        status=TaskStatus(row["status"]),
        is_mutating=bool(row["is_mutating"]),
        is_paid=bool(row["is_paid"]) if "is_paid" in cols else False,
        payload=json.loads(row["payload_json"]) if row["payload_json"] else {},
        result=json.loads(raw_result) if raw_result else None,
        error_message=row["error_message"],
        lease_token=row["lease_token"] if "lease_token" in cols else None,
        lease_version=int(row["lease_version"]) if "lease_version" in cols and row["lease_version"] is not None else 0,
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )

def get_pending_tasks(db_path: Path, workspace_id: int, limit: int = 10) -> list[dict]:
    """Возвращает список задач, ожидающих одобрения."""
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT task_id, operation_type, payload, created_at FROM task_queue "
            "WHERE workspace_id = ? AND status = 'WAITING_APPROVAL' "
            "ORDER BY created_at ASC LIMIT ?",
            (workspace_id, limit)
        ).fetchall()
        return [dict(r) for r in rows]

def approve_task(db_path: Path, task_id: str, actor_id: int | None = None) -> bool:
    """Меняет статус задачи с WAITING_APPROVAL на PENDING для выполнения."""
    with sqlite3.connect(db_path) as conn:
        cursor = conn.execute(
            "UPDATE task_queue SET status = 'PENDING', approved_by = ?, approved_at = CURRENT_TIMESTAMP "
            "WHERE task_id = ? AND status = 'WAITING_APPROVAL'",
            (actor_id, task_id)
        )
        return cursor.rowcount > 0

def reject_task(db_path: Path, task_id: str, actor_id: int | None = None, reason: str = "Отклонено пользователем") -> bool:
    """Меняет статус задачи на REJECTED и сохраняет причину."""
    with sqlite3.connect(db_path) as conn:
        cursor = conn.execute(
            "UPDATE task_queue SET status = 'REJECTED', error_message = ?, approved_by = ?, approved_at = CURRENT_TIMESTAMP "
            "WHERE task_id = ? AND status = 'WAITING_APPROVAL'",
            (reason, actor_id, task_id)
        )
        return cursor.rowcount > 0