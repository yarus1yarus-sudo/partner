import sqlite3
from pathlib import Path
from datetime import datetime, timezone


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_connection(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: Path) -> None:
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
                task_id INTEGER,
                operation_type TEXT,
                decision TEXT NOT NULL,
                details TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )


def ensure_initial_creator_workspace(db_path: Path) -> tuple[int, int]:
    """Создаёт базовую учётную запись создателя и его отдельное рабочее пространство при первом запуске."""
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

        return creator_id, workspace_id


def write_audit_event(
    db_path: Path,
    *,
    event_type: str,
    decision: str,
    details: str,
    actor_id: int | None = None,
    owner_id: int | None = None,
    workspace_id: int | None = None,
    task_id: int | None = None,
    operation_type: str | None = None,
) -> None:
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO audit_log (
                event_type, actor_id, owner_id, workspace_id, task_id,
                operation_type, decision, details, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_type,
                actor_id,
                owner_id,
                workspace_id,
                task_id,
                operation_type,
                decision,
                details,
                utc_now(),
            ),
        )