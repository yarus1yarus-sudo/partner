from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
import json
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from core.task_queue import (
    TaskRecord,
    TaskStatus,
    compute_payload_checksum,
    init_task_queue,
)
from storage.database import get_connection, utc_now, write_audit_event


class ApprovalStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    CONSUMED = "CONSUMED"


class ManualRequestStatus(str, Enum):
    OPEN = "OPEN"
    RESOLVED = "RESOLVED"
    CANCELLED = "CANCELLED"
    TIMED_OUT = "TIMED_OUT"


@dataclass(frozen=True)
class ApprovalRequestRecord:
    approval_id: str
    task_id: str
    workspace_id: int
    owner_id: int
    operation_type: str
    payload_checksum: str
    status: ApprovalStatus
    summary: str
    expires_at: str
    decided_by: int | None
    decided_at: str | None
    created_at: str


@dataclass(frozen=True)
class ManualRequestRecord:
    request_id: str
    task_id: str
    workspace_id: int
    owner_id: int
    operation_type: str
    instruction: str
    required_fields: list[str]
    status: ManualRequestStatus
    provided_data: dict[str, Any] | None
    expires_at: str
    resolved_by: int | None
    resolved_at: str | None
    created_at: str


def init_governance_tables(db_path: str | Path) -> None:
    init_task_queue(db_path)
    with get_connection(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS approval_requests (
                approval_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                workspace_id INTEGER NOT NULL,
                owner_id INTEGER NOT NULL,
                operation_type TEXT NOT NULL,
                payload_checksum TEXT NOT NULL,
                status TEXT NOT NULL,
                summary TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                decided_by INTEGER,
                decided_at TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS manual_requests (
                request_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                workspace_id INTEGER NOT NULL,
                owner_id INTEGER NOT NULL,
                operation_type TEXT NOT NULL,
                instruction TEXT NOT NULL,
                required_fields_json TEXT NOT NULL,
                status TEXT NOT NULL,
                provided_data_json TEXT,
                expires_at TEXT NOT NULL,
                resolved_by INTEGER,
                resolved_at TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS external_action_ledger (
                action_key TEXT PRIMARY KEY,
                workspace_id INTEGER NOT NULL,
                task_id TEXT,
                operation_type TEXT NOT NULL,
                status TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                external_ref TEXT,
                result_json TEXT,
                last_error TEXT,
                updated_at TEXT NOT NULL
            );
            """
        )
        conn.commit()


def _parse_iso(raw: str) -> datetime:
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def create_approval_request(
    db_path: str | Path,
    *,
    task: TaskRecord,
    summary: str | None = None,
    ttl_seconds: int = 3600,
) -> ApprovalRequestRecord:
    init_governance_tables(db_path)
    ttl = max(10, int(ttl_seconds))
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    expires_iso = (now_dt + timedelta(seconds=ttl)).isoformat()
    checksum = compute_payload_checksum(task.operation_type, task.payload)
    desc = (summary or "").strip() or (
        f"Подтверждение операции '{task.operation_type}' в пространстве #{task.workspace_id}"
    )

    with get_connection(db_path) as conn:
        existing = conn.execute(
            """
            SELECT * FROM approval_requests
            WHERE task_id = ? AND status IN ('PENDING', 'APPROVED')
            ORDER BY created_at DESC LIMIT 1
            """,
            (task.task_id,),
        ).fetchone()
        if existing is not None:
            return _row_to_approval(existing)

        approval_id = str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO approval_requests (
                approval_id, task_id, workspace_id, owner_id, operation_type,
                payload_checksum, status, summary, expires_at,
                decided_by, decided_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?)
            """,
            (
                approval_id,
                task.task_id,
                int(task.workspace_id),
                int(task.owner_id),
                task.operation_type,
                checksum,
                ApprovalStatus.PENDING.value,
                desc,
                expires_iso,
                now_iso,
            ),
        )
        conn.execute(
            """
            UPDATE task_queue
            SET status = ?, updated_at = ?
            WHERE task_id = ? AND status NOT IN ('COMPLETED', 'CANCELLED')
            """,
            (TaskStatus.WAITING_APPROVAL.value, now_iso, task.task_id),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM approval_requests WHERE approval_id = ?",
            (approval_id,),
        ).fetchone()

    write_audit_event(
        db_path,
        event_type="approval_request",
        decision="CREATED",
        details={"approval_id": approval_id, "checksum": checksum, "expires_at": expires_iso},
        actor_id=task.owner_id,
        owner_id=task.owner_id,
        workspace_id=task.workspace_id,
        task_id=task.task_id,
        operation_type=task.operation_type,
    )
    return _row_to_approval(row)


def decide_approval_request(
    db_path: str | Path,
    *,
    approval_id: str,
    approve: bool,
    actor_id: int,
) -> ApprovalRequestRecord:
    init_governance_tables(db_path)
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()

    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM approval_requests WHERE approval_id = ?",
            (approval_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Запрос подтверждения '{approval_id}' не найден")

        current_status = ApprovalStatus(row["status"])
        if current_status != ApprovalStatus.PENDING:
            return _row_to_approval(row)

        if _parse_iso(row["expires_at"]) <= now_dt:
            conn.execute(
                """
                UPDATE approval_requests
                SET status = ?, decided_by = ?, decided_at = ?
                WHERE approval_id = ?
                """,
                (ApprovalStatus.EXPIRED.value, int(actor_id), now_iso, approval_id),
            )
            conn.execute(
                """
                UPDATE task_queue
                SET status = ?, error_message = ?, updated_at = ?
                WHERE task_id = ? AND status = ?
                """,
                (
                    TaskStatus.CANCELLED.value,
                    "Срок действия запроса подтверждения истёк",
                    now_iso,
                    row["task_id"],
                    TaskStatus.WAITING_APPROVAL.value,
                ),
            )
            conn.commit()
            updated = conn.execute(
                "SELECT * FROM approval_requests WHERE approval_id = ?",
                (approval_id,),
            ).fetchone()
            return _row_to_approval(updated)

        next_status = ApprovalStatus.APPROVED if approve else ApprovalStatus.REJECTED
        conn.execute(
            """
            UPDATE approval_requests
            SET status = ?, decided_by = ?, decided_at = ?
            WHERE approval_id = ? AND status = ?
            """,
            (next_status.value, int(actor_id), now_iso, approval_id, ApprovalStatus.PENDING.value),
        )
        if approve:
            conn.execute(
                """
                UPDATE task_queue
                SET status = ?, error_message = NULL, updated_at = ?
                WHERE task_id = ? AND status = ?
                """,
                (
                    TaskStatus.PENDING.value,
                    now_iso,
                    row["task_id"],
                    TaskStatus.WAITING_APPROVAL.value,
                ),
            )
        else:
            conn.execute(
                """
                UPDATE task_queue
                SET status = ?, error_message = ?, updated_at = ?
                WHERE task_id = ? AND status = ?
                """,
                (
                    TaskStatus.CANCELLED.value,
                    "Операция отклонена пользователем",
                    now_iso,
                    row["task_id"],
                    TaskStatus.WAITING_APPROVAL.value,
                ),
            )
        conn.commit()
        updated = conn.execute(
            "SELECT * FROM approval_requests WHERE approval_id = ?",
            (approval_id,),
        ).fetchone()

    write_audit_event(
        db_path,
        event_type="approval_decision",
        decision=next_status.value,
        details={"approval_id": approval_id, "task_id": row["task_id"]},
        actor_id=actor_id,
        owner_id=row["owner_id"],
        workspace_id=row["workspace_id"],
        task_id=row["task_id"],
        operation_type=row["operation_type"],
    )
    return _row_to_approval(updated)


def verify_and_consume_approval(
    db_path: str | Path,
    *,
    task: TaskRecord,
    actor_id: int | None = None,
) -> tuple[bool, str]:
    init_governance_tables(db_path)
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    current_checksum = compute_payload_checksum(task.operation_type, task.payload)

    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT * FROM approval_requests
            WHERE task_id = ?
            ORDER BY created_at DESC LIMIT 1
            """,
            (task.task_id,),
        ).fetchone()
        if row is None:
            return False, "Отсутствует запись подтверждения для операции в режиме APPROVAL"

        status = ApprovalStatus(row["status"])
        if status == ApprovalStatus.CONSUMED:
            return False, "Подтверждение уже использовано"
        if status == ApprovalStatus.REJECTED:
            return False, "Запрос подтверждения был отклонён"
        if status == ApprovalStatus.CANCELLED if False else status == ApprovalStatus.EXPIRED:
            return False, "Срок действия подтверждения истёк"
        if _parse_iso(row["expires_at"]) <= now_dt:
            conn.execute(
                "UPDATE approval_requests SET status = ?, decided_at = ? WHERE approval_id = ?",
                (ApprovalStatus.EXPIRED.value, now_iso, row["approval_id"]),
            )
            conn.commit()
            return False, "Срок действия подтверждения истёк"
        if status != ApprovalStatus.APPROVED:
            return False, f"Операция не одобрена (текущий статус: {status.value})"

        if str(row["payload_checksum"]) != current_checksum:
            conn.execute(
                "UPDATE approval_requests SET status = ?, decided_at = ? WHERE approval_id = ?",
                (ApprovalStatus.REJECTED.value, now_iso, row["approval_id"]),
            )
            conn.commit()
            write_audit_event(
                db_path,
                event_type="approval_integrity",
                decision="TAMPER_BLOCKED",
                details={
                    "approval_id": row["approval_id"],
                    "expected_checksum": row["payload_checksum"],
                    "actual_checksum": current_checksum,
                },
                actor_id=actor_id,
                owner_id=row["owner_id"],
                workspace_id=row["workspace_id"],
                task_id=task.task_id,
                operation_type=task.operation_type,
            )
            return False, "Параметры операции изменились после подтверждения: требуется новое подтверждение"

        conn.execute(
            """
            UPDATE approval_requests
            SET status = ?, decided_at = ?
            WHERE approval_id = ? AND status = ?
            """,
            (ApprovalStatus.CONSUMED.value, now_iso, row["approval_id"], ApprovalStatus.APPROVED.value),
        )
        conn.commit()

    return True, "Подтверждение проверено и закреплено"


def create_manual_request(
    db_path: str | Path,
    *,
    task: TaskRecord,
    instruction: str,
    required_fields: list[str] | None = None,
    ttl_seconds: int = 86400,
) -> ManualRequestRecord:
    init_governance_tables(db_path)
    clean_instr = str(instruction or "").strip()
    if not clean_instr:
        raise ValueError("Не указана инструкция для ручного сопровождения")

    ttl = max(30, int(ttl_seconds))
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    expires_iso = (now_dt + timedelta(seconds=ttl)).isoformat()
    fields = [str(f).strip() for f in (required_fields or []) if str(f).strip()]
    request_id = str(uuid.uuid4())

    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO manual_requests (
                request_id, task_id, workspace_id, owner_id, operation_type,
                instruction, required_fields_json, status, provided_data_json,
                expires_at, resolved_by, resolved_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, NULL, NULL, ?)
            """,
            (
                request_id,
                task.task_id,
                int(task.workspace_id),
                int(task.owner_id),
                task.operation_type,
                clean_instr,
                json.dumps(fields, ensure_ascii=False),
                ManualRequestStatus.OPEN.value,
                expires_iso,
                now_iso,
            ),
        )
        conn.execute(
            """
            UPDATE task_queue
            SET status = ?, updated_at = ?
            WHERE task_id = ? AND status NOT IN ('COMPLETED', 'CANCELLED')
            """,
            (TaskStatus.WAITING_MANUAL.value, now_iso, task.task_id),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM manual_requests WHERE request_id = ?",
            (request_id,),
        ).fetchone()

    write_audit_event(
        db_path,
        event_type="manual_request",
        decision="OPENED",
        details={"request_id": request_id, "required_fields": fields, "expires_at": expires_iso},
        actor_id=task.owner_id,
        owner_id=task.owner_id,
        workspace_id=task.workspace_id,
        task_id=task.task_id,
        operation_type=task.operation_type,
    )
    return _row_to_manual(row)


def submit_manual_response(
    db_path: str | Path,
    *,
    request_id: str,
    provided_data: dict[str, Any],
    actor_id: int,
    requeue_task: bool = True,
) -> ManualRequestRecord:
    init_governance_tables(db_path)
    if not isinstance(provided_data, dict):
        raise ValueError("Переданные данные должны быть словарём")

    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()

    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM manual_requests WHERE request_id = ?",
            (request_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Запрос ручного сопровождения '{request_id}' не найден")

        status = ManualRequestStatus(row["status"])
        if status != ManualRequestStatus.OPEN:
            return _row_to_manual(row)

        if _parse_iso(row["expires_at"]) <= now_dt:
            conn.execute(
                """
                UPDATE manual_requests
                SET status = ?, resolved_by = ?, resolved_at = ?
                WHERE request_id = ?
                """,
                (ManualRequestStatus.TIMED_OUT.value, int(actor_id), now_iso, request_id),
            )
            conn.execute(
                """
                UPDATE task_queue
                SET status = ?, error_message = ?, updated_at = ?
                WHERE task_id = ? AND status = ?
                """,
                (
                    TaskStatus.FAILED.value,
                    "Превышен срок ожидания ручного сопровождения",
                    now_iso,
                    row["task_id"],
                    TaskStatus.WAITING_MANUAL.value,
                ),
            )
            conn.commit()
            updated = conn.execute(
                "SELECT * FROM manual_requests WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            return _row_to_manual(updated)

        required_fields = json.loads(row["required_fields_json"]) if row["required_fields_json"] else []
        missing = [
            f for f in required_fields
            if f not in provided_data or provided_data[f] is None or str(provided_data[f]).strip() == ""
        ]
        if missing:
            raise ValueError(f"Не заполнены обязательные поля: {', '.join(missing)}")

        task_row = conn.execute(
            "SELECT payload_json FROM task_queue WHERE task_id = ?",
            (row["task_id"],),
        ).fetchone()
        base_payload = json.loads(task_row["payload_json"]) if (task_row and task_row["payload_json"]) else {}
        base_payload["manual_response"] = provided_data
        new_checksum = compute_payload_checksum(row["operation_type"], base_payload)

        conn.execute(
            """
            UPDATE manual_requests
            SET status = ?, provided_data_json = ?, resolved_by = ?, resolved_at = ?
            WHERE request_id = ?
            """,
            (
                ManualRequestStatus.RESOLVED.value,
                json.dumps(provided_data, ensure_ascii=False),
                int(actor_id),
                now_iso,
                request_id,
            ),
        )
        if requeue_task:
            conn.execute(
                """
                UPDATE task_queue
                SET status = ?, payload_json = ?, payload_checksum = ?, error_message = NULL, updated_at = ?
                WHERE task_id = ?
                """,
                (
                    TaskStatus.PENDING.value,
                    json.dumps(base_payload, ensure_ascii=False),
                    new_checksum,
                    now_iso,
                    row["task_id"],
                ),
            )
        conn.commit()
        updated = conn.execute(
            "SELECT * FROM manual_requests WHERE request_id = ?",
            (request_id,),
        ).fetchone()

    write_audit_event(
        db_path,
        event_type="manual_request",
        decision="RESOLVED",
        details={"request_id": request_id, "requeued": requeue_task},
        actor_id=actor_id,
        owner_id=row["owner_id"],
        workspace_id=row["workspace_id"],
        task_id=row["task_id"],
        operation_type=row["operation_type"],
    )
    return _row_to_manual(updated)


def sweep_expired_governance(db_path: str | Path) -> dict[str, int]:
    """Защита от бесконечного зависания: переводит просроченные запросы в терминальный статус."""
    init_governance_tables(db_path)
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    expired_approvals = 0
    timed_out_manuals = 0

    with get_connection(db_path) as conn:
        pending_apps = conn.execute(
            "SELECT approval_id, task_id, expires_at FROM approval_requests WHERE status = 'PENDING'"
        ).fetchall()
        for r in pending_apps:
            if _parse_iso(r["expires_at"]) <= now_dt:
                conn.execute(
                    "UPDATE approval_requests SET status = 'EXPIRED', decided_at = ? WHERE approval_id = ?",
                    (now_iso, r["approval_id"]),
                )
                conn.execute(
                    """
                    UPDATE task_queue
                    SET status = 'CANCELLED', error_message = 'Срок подтверждения истёк', updated_at = ?
                    WHERE task_id = ? AND status = 'WAITING_APPROVAL'
                    """,
                    (now_iso, r["task_id"]),
                )
                expired_approvals += 1

        open_mans = conn.execute(
            "SELECT request_id, task_id, expires_at FROM manual_requests WHERE status = 'OPEN'"
        ).fetchall()
        for r in open_mans:
            if _parse_iso(r["expires_at"]) <= now_dt:
                conn.execute(
                    "UPDATE manual_requests SET status = 'TIMED_OUT', resolved_at = ? WHERE request_id = ?",
                    (now_iso, r["request_id"]),
                )
                conn.execute(
                    """
                    UPDATE task_queue
                    SET status = 'FAILED', error_message = 'Время ожидания ручного действия истекло', updated_at = ?
                    WHERE task_id = ? AND status = 'WAITING_MANUAL'
                    """,
                    (now_iso, r["task_id"]),
                )
                timed_out_manuals += 1

        conn.commit()

    return {
        "expired_approvals": expired_approvals,
        "timed_out_manuals": timed_out_manuals,
    }


def guard_external_action(
    db_path: str | Path,
    *,
    action_key: str,
    workspace_id: int,
    operation_type: str,
    task_id: str | None = None,
    reconcile_fn: Any = None,
) -> tuple[bool, dict[str, Any] | None]:
    """
    Защита от повторных внешних действий со сверкой неопределённого результата:
    - если действие уже завершено — возвращает (False, сохранённый_результат), повтор не выполняется;
    - если действие было в неопределённом состоянии — сначала вызывает reconcile_fn (если задан),
      чтобы сверить фактический результат вовне до принятия решения о повторе.
    """
    init_governance_tables(db_path)
    clean_key = str(action_key or "").strip()
    if not clean_key:
        raise ValueError("Не указан action_key для защиты внешнего действия")

    now_iso = utc_now()
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM external_action_ledger WHERE action_key = ?",
            (clean_key,),
        ).fetchone()

        if row is not None and row["status"] == "COMPLETED":
            saved_res = json.loads(row["result_json"]) if row["result_json"] else {}
            return False, saved_res

        if row is not None and row["status"] == "UNCERTAIN" and callable(reconcile_fn):
            reconciled = reconcile_fn(dict(row))
            if isinstance(reconciled, dict) and reconciled.get("confirmed") is True:
                res_payload = reconciled.get("result") or {"reconciled": True}
                conn.execute(
                    """
                    UPDATE external_action_ledger
                    SET status = 'COMPLETED', result_json = ?, last_error = NULL, updated_at = ?
                    WHERE action_key = ?
                    """,
                    (json.dumps(res_payload, ensure_ascii=False), now_iso, clean_key),
                )
                conn.commit()
                return False, res_payload

        if row is None:
            conn.execute(
                """
                INSERT INTO external_action_ledger (
                    action_key, workspace_id, task_id, operation_type,
                    status, attempts, external_ref, result_json, last_error, updated_at
                ) VALUES (?, ?, ?, ?, 'IN_FLIGHT', 1, NULL, NULL, NULL, ?)
                """,
                (clean_key, int(workspace_id), task_id, operation_type, now_iso),
            )
        else:
            conn.execute(
                """
                UPDATE external_action_ledger
                SET status = 'IN_FLIGHT', attempts = attempts + 1, updated_at = ?
                WHERE action_key = ?
                """,
                (now_iso, clean_key),
            )
        conn.commit()

    return True, None


def finalize_external_action(
    db_path: str | Path,
    *,
    action_key: str,
    status: str,
    result: dict[str, Any] | None = None,
    external_ref: str | None = None,
    error_message: str | None = None,
) -> None:
    init_governance_tables(db_path)
    clean_status = str(status).strip().upper()
    if clean_status not in ("COMPLETED", "UNCERTAIN", "FAILED"):
        raise ValueError(f"Недопустимый статус внешнего действия: {status}")

    now_iso = utc_now()
    with get_connection(db_path) as conn:
        conn.execute(
            """
            UPDATE external_action_ledger
            SET status = ?,
                external_ref = COALESCE(?, external_ref),
                result_json = ?,
                last_error = ?,
                updated_at = ?
            WHERE action_key = ?
            """,
            (
                clean_status,
                external_ref,
                json.dumps(result, ensure_ascii=False) if result is not None else None,
                error_message,
                now_iso,
                str(action_key),
            ),
        )
        conn.commit()


def _row_to_approval(row: sqlite3.Row) -> ApprovalRequestRecord:
    return ApprovalRequestRecord(
        approval_id=str(row["approval_id"]),
        task_id=str(row["task_id"]),
        workspace_id=int(row["workspace_id"]),
        owner_id=int(row["owner_id"]),
        operation_type=str(row["operation_type"]),
        payload_checksum=str(row["payload_checksum"]),
        status=ApprovalStatus(row["status"]),
        summary=str(row["summary"]),
        expires_at=str(row["expires_at"]),
        decided_by=int(row["decided_by"]) if row["decided_by"] is not None else None,
        decided_at=str(row["decided_at"]) if row["decided_at"] is not None else None,
        created_at=str(row["created_at"]),
    )


def _row_to_manual(row: sqlite3.Row) -> ManualRequestRecord:
    return ManualRequestRecord(
        request_id=str(row["request_id"]),
        task_id=str(row["task_id"]),
        workspace_id=int(row["workspace_id"]),
        owner_id=int(row["owner_id"]),
        operation_type=str(row["operation_type"]),
        instruction=str(row["instruction"]),
        required_fields=json.loads(row["required_fields_json"]) if row["required_fields_json"] else [],
        status=ManualRequestStatus(row["status"]),
        provided_data=json.loads(row["provided_data_json"]) if row["provided_data_json"] else None,
        expires_at=str(row["expires_at"]),
        resolved_by=int(row["resolved_by"]) if row["resolved_by"] is not None else None,
        resolved_at=str(row["resolved_at"]) if row["resolved_at"] is not None else None,
        created_at=str(row["created_at"]),
    )