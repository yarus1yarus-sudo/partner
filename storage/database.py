from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _resolve_db_path(db_path: str | Path) -> Path:
    path = db_path if isinstance(db_path, Path) else Path(str(db_path))
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def get_connection(db_path: str | Path) -> sqlite3.Connection:
    resolved = _resolve_db_path(db_path)
    conn = sqlite3.connect(str(resolved))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: str | Path) -> None:
    with get_connection(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                role TEXT NOT NULL CHECK (role IN ('creator', 'admin', 'user')),
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS workspaces (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                autonomy_mode TEXT NOT NULL DEFAULT 'APPROVAL'
                    CHECK (autonomy_mode IN ('AUTOMATIC', 'APPROVAL', 'MANUAL', 'DISABLED')),
                paid_mode_enabled INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE RESTRICT
            );

            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER NOT NULL,
                owner_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                operation_type TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'running', 'waiting_approval', 'waiting_manual', 'completed', 'failed', 'blocked')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (workspace_id) REFERENCES workspaces(id) ON DELETE RESTRICT,
                FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE RESTRICT
            );

            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                actor_id INTEGER,
                owner_id INTEGER,
                workspace_id INTEGER,
                task_id TEXT,
                operation_type TEXT,
                decision TEXT NOT NULL,
                details TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        conn.commit()


def create_user(
    db_path: str | Path,
    *,
    username: str,
    role: str = "user",
    is_active: bool = True,
) -> int:
    clean_username = str(username or "").strip()
    if not clean_username:
        raise ValueError("Имя пользователя не может быть пустым")
    if role not in ("creator", "admin", "user"):
        raise ValueError(f"Недопустимая роль пользователя: {role}")

    now = utc_now()
    with get_connection(db_path) as conn:
        if role == "creator":
            existing_creator = conn.execute(
                "SELECT id FROM users WHERE role = 'creator' ORDER BY id ASC LIMIT 1"
            ).fetchone()
            if existing_creator is not None:
                return int(existing_creator["id"])

        cur = conn.execute(
            """
            INSERT INTO users (username, role, is_active, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (clean_username, role, 1 if is_active else 0, now),
        )
        conn.commit()
        return int(cur.lastrowid)


def create_workspace(
    db_path: str | Path,
    *,
    owner_id: int,
    title: str,
    autonomy_mode: str = "APPROVAL",
    paid_mode_enabled: bool = False,
) -> int:
    clean_title = str(title or "").strip()
    if not clean_title:
        raise ValueError("Название рабочего пространства не может быть пустым")

    mode = str(autonomy_mode or "APPROVAL").strip().upper()
    if mode not in ("AUTOMATIC", "APPROVAL", "MANUAL", "DISABLED"):
        raise ValueError(f"Недопустимый режим автономности: {autonomy_mode}")

    now = utc_now()
    with get_connection(db_path) as conn:
        owner = conn.execute(
            "SELECT id, is_active FROM users WHERE id = ?",
            (int(owner_id),),
        ).fetchone()
        if owner is None:
            raise ValueError(f"Владелец с id={owner_id} не существует")

        cur = conn.execute(
            """
            INSERT INTO workspaces (owner_id, title, autonomy_mode, paid_mode_enabled, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (int(owner_id), clean_title, mode, 1 if paid_mode_enabled else 0, now),
        )
        conn.commit()
        return int(cur.lastrowid)


def get_workspace_context(db_path: str | Path, workspace_id: int) -> dict[str, Any] | None:
    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT
                w.id AS workspace_id,
                w.owner_id AS owner_id,
                w.title AS workspace_title,
                w.autonomy_mode AS autonomy_mode,
                w.paid_mode_enabled AS paid_mode_enabled,
                u.username AS owner_username,
                u.role AS owner_role,
                u.is_active AS owner_is_active
            FROM workspaces w
            JOIN users u ON u.id = w.owner_id
            WHERE w.id = ?
            """,
            (int(workspace_id),),
        ).fetchone()
        if row is None:
            return None
        return {
            "workspace_id": int(row["workspace_id"]),
            "owner_id": int(row["owner_id"]),
            "workspace_title": row["workspace_title"],
            "autonomy_mode": row["autonomy_mode"],
            "paid_mode_enabled": bool(row["paid_mode_enabled"]),
            "owner_username": row["owner_username"],
            "owner_role": row["owner_role"],
            "owner_is_active": bool(row["owner_is_active"]),
        }


def ensure_initial_creator_workspace(db_path: str | Path) -> tuple[int, int]:
    """Создаёт базовую учётную запись создателя и его отдельное рабочее пространство при первом запуске."""
    init_db(db_path)
    now = utc_now()
    with get_connection(db_path) as conn:
        user = conn.execute(
            "SELECT id FROM users WHERE role = 'creator' ORDER BY id ASC LIMIT 1"
        ).fetchone()

        if user is None:
            cur = conn.execute(
                "INSERT INTO users (username, role, is_active, created_at) VALUES (?, 'creator', 1, ?)",
                ("creator", now),
            )
            creator_id = int(cur.lastrowid)
        else:
            creator_id = int(user["id"])

        ws = conn.execute(
            "SELECT id FROM workspaces WHERE owner_id = ? ORDER BY id ASC LIMIT 1",
            (creator_id,),
        ).fetchone()

        if ws is None:
            cur_ws = conn.execute(
                """
                INSERT INTO workspaces (owner_id, title, autonomy_mode, paid_mode_enabled, created_at)
                VALUES (?, ?, 'APPROVAL', 0, ?)
                """,
                (creator_id, "Рабочее пространство Создателя", now),
            )
            workspace_id = int(cur_ws.lastrowid)
        else:
            workspace_id = int(ws["id"])

        conn.commit()
        return creator_id, workspace_id


def _to_int_or_none(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    s = str(val).strip()
    if s.isdigit():
        return int(s)
    return None


def write_audit_event(
    db_path: str | Path,
    *,
    event_type: str,
    decision: str,
    details: str | dict[str, Any],
    actor_id: Any = None,
    owner_id: Any = None,
    workspace_id: Any = None,
    task_id: str | int | None = None,
    operation_type: str | None = None,
) -> None:
    details_str = (
        json.dumps(details, ensure_ascii=False)
        if isinstance(details, dict)
        else str(details)
    )
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO audit_log (
                event_type, actor_id, owner_id, workspace_id, task_id,
                operation_type, decision, details, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(event_type),
                _to_int_or_none(actor_id),
                _to_int_or_none(owner_id),
                _to_int_or_none(workspace_id),
                str(task_id) if task_id is not None else None,
                str(operation_type) if operation_type is not None else None,
                str(decision),
                details_str,
                utc_now(),
            ),
        )
        conn.commit()