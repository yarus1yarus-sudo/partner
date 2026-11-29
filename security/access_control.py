from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
from pathlib import Path
import secrets
import sqlite3
from typing import Any

from storage.database import get_connection, init_db, utc_now, write_audit_event

REQUIRED_SECURITY_QUESTIONS = 5

PERMISSION_GROUPS: dict[str, list[str]] = {
    "users_and_admins": [
        "manage_users",
        "grant_admin_permissions",
        "revoke_admin_permissions",
    ],
    "workspaces_and_autonomy": [
        "create_workspace",
        "update_autonomy_mode",
        "manage_workspace_members",
    ],
    "tasks_and_approvals": [
        "enqueue_task",
        "approve_task",
        "reject_task",
        "resolve_manual_request",
        "recover_tasks",
    ],
    "finances_and_billing": [
        "view_finances",
        "toggle_paid_mode",
        "set_budget_limit",
        "reserve_funds",
    ],
    "modules_integrations_and_audit": [
        "manage_modules",
        "manage_integrations",
        "view_audit_log",
        "run_recovery",
    ],
}


def init_access_control_tables(db_path: str | Path) -> None:
    init_db(db_path)
    with get_connection(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS creator_profiles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL UNIQUE,
                commercial_workspace_id INTEGER NOT NULL,
                setup_completed INTEGER NOT NULL DEFAULT 0,
                pin_salt TEXT NOT NULL,
                pin_hash TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT
            );

            CREATE TABLE IF NOT EXISTS creator_secret_questions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                creator_id INTEGER NOT NULL,
                question_index INTEGER NOT NULL CHECK (question_index BETWEEN 1 AND 5),
                question_text TEXT NOT NULL,
                answer_salt TEXT NOT NULL,
                answer_hash TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(creator_id, question_index),
                FOREIGN KEY (creator_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS admin_permissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_user_id INTEGER NOT NULL,
                workspace_id INTEGER,
                group_name TEXT NOT NULL,
                permission_key TEXT NOT NULL,
                granted_by INTEGER NOT NULL,
                granted_at TEXT NOT NULL,
                UNIQUE(admin_user_id, workspace_id, permission_key),
                FOREIGN KEY (admin_user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS emergency_access_tokens (
                token_id TEXT PRIMARY KEY,
                creator_id INTEGER NOT NULL,
                platform_hint TEXT NOT NULL,
                code_hash TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                used_at TEXT,
                created_at TEXT NOT NULL
            );
            """
        )
        conn.commit()


def _normalize_answer(raw: str) -> str:
    return " ".join(str(raw or "").strip().lower().split())


def _hash_secret(secret_value: str, salt: str) -> str:
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        _normalize_answer(secret_value).encode("utf-8"),
        salt.encode("utf-8"),
        200_000,
    )
    return dk.hex()


def setup_creator_profile(
    db_path: str | Path,
    *,
    creator_id: int,
    commercial_workspace_id: int,
    recovery_pin: str,
    questions_and_answers: list[tuple[str, str]],
) -> dict[str, Any]:
    """
    Первоначальная настройка Создателя и коммерческого пространства.
    Требует ровно 5 секретных вопросов и непустых ответов.
    """
    init_access_control_tables(db_path)
    clean_pin = str(recovery_pin or "").strip()
    if len(clean_pin) < 4:
        raise ValueError("Код восстановления Создателя должен содержать не менее 4 символов")

    if not isinstance(questions_and_answers, list) or len(questions_and_answers) != REQUIRED_SECURITY_QUESTIONS:
        raise ValueError(
            f"Необходимо указать ровно {REQUIRED_SECURITY_QUESTIONS} секретных вопросов и ответов"
        )

    validated_qa: list[tuple[int, str, str, str]] = []
    for idx, item in enumerate(questions_and_answers, start=1):
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ValueError(f"Некорректный формат секретного вопроса #{idx}")
        q_text = str(item[0] or "").strip()
        ans_norm = _normalize_answer(str(item[1] or ""))
        if not q_text:
            raise ValueError(f"Текст секретного вопроса #{idx} не может быть пустым")
        if not ans_norm:
            raise ValueError(f"Ответ на секретный вопрос #{idx} не может быть пустым")
        salt = secrets.token_hex(16)
        ans_hash = _hash_secret(ans_norm, salt)
        validated_qa.append((idx, q_text, salt, ans_hash))

    now = utc_now()
    pin_salt = secrets.token_hex(16)
    pin_hash = _hash_secret(clean_pin, pin_salt)

    with get_connection(db_path) as conn:
        user_row = conn.execute(
            "SELECT id, role FROM users WHERE id = ?",
            (int(creator_id),),
        ).fetchone()
        if user_row is None or user_row["role"] != "creator":
            raise ValueError("Указанный пользователь не является Создателем")

        ws_row = conn.execute(
            "SELECT id FROM workspaces WHERE id = ?",
            (int(commercial_workspace_id),),
        ).fetchone()
        if ws_row is None:
            raise ValueError("Коммерческое рабочее пространство Создателя не найдено")

        conn.execute(
            """
            INSERT INTO creator_profiles (
                user_id, commercial_workspace_id, setup_completed,
                pin_salt, pin_hash, created_at, updated_at
            ) VALUES (?, ?, 1, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                commercial_workspace_id = excluded.commercial_workspace_id,
                setup_completed = 1,
                pin_salt = excluded.pin_salt,
                pin_hash = excluded.pin_hash,
                updated_at = excluded.updated_at
            """,
            (int(creator_id), int(commercial_workspace_id), pin_salt, pin_hash, now, now),
        )

        conn.execute("DELETE FROM creator_secret_questions WHERE creator_id = ?", (int(creator_id),))
        for q_idx, q_text, a_salt, a_hash in validated_qa:
            conn.execute(
                """
                INSERT INTO creator_secret_questions (
                    creator_id, question_index, question_text,
                    answer_salt, answer_hash, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (int(creator_id), q_idx, q_text, a_salt, a_hash, now),
            )
        conn.commit()

    write_audit_event(
        db_path,
        event_type="creator_setup",
        decision="COMPLETED",
        details={
            "commercial_workspace_id": int(commercial_workspace_id),
            "questions_configured": REQUIRED_SECURITY_QUESTIONS,
        },
        actor_id=creator_id,
        owner_id=creator_id,
        workspace_id=commercial_workspace_id,
        operation_type="setup_creator_profile",
    )
    return {
        "creator_id": int(creator_id),
        "commercial_workspace_id": int(commercial_workspace_id),
        "setup_completed": True,
        "questions_count": REQUIRED_SECURITY_QUESTIONS,
    }


def get_creator_questions(db_path: str | Path, *, creator_id: int) -> list[dict[str, Any]]:
    init_access_control_tables(db_path)
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT question_index, question_text
            FROM creator_secret_questions
            WHERE creator_id = ?
            ORDER BY question_index ASC
            """,
            (int(creator_id),),
        ).fetchall()
    return [
        {"question_index": int(r["question_index"]), "question_text": str(r["question_text"])}
        for r in rows
    ]


def recover_creator_access(
    db_path: str | Path,
    *,
    creator_id: int,
    recovery_pin: str,
    answers_by_index: dict[int, str],
) -> bool:
    """
    Восстановление доступа Создателя: требует верный код восстановления и верные ответы
    на все 5 обязательных секретных вопросов.
    """
    init_access_control_tables(db_path)
    with get_connection(db_path) as conn:
        prof = conn.execute(
            "SELECT * FROM creator_profiles WHERE user_id = ? AND setup_completed = 1",
            (int(creator_id),),
        ).fetchone()
        if prof is None:
            return False

        expected_pin_hash = _hash_secret(str(recovery_pin or ""), str(prof["pin_salt"]))
        if not hmac.compare_digest(expected_pin_hash, str(prof["pin_hash"])):
            write_audit_event(
                db_path,
                event_type="creator_recovery",
                decision="DENIED",
                details={"reason": "Неверный код восстановления"},
                actor_id=creator_id,
                owner_id=creator_id,
                workspace_id=prof["commercial_workspace_id"],
                operation_type="recover_creator_access",
            )
            return False

        q_rows = conn.execute(
            """
            SELECT question_index, answer_salt, answer_hash
            FROM creator_secret_questions
            WHERE creator_id = ?
            ORDER BY question_index ASC
            """,
            (int(creator_id),),
        ).fetchall()

        if len(q_rows) != REQUIRED_SECURITY_QUESTIONS:
            return False

        for row in q_rows:
            q_idx = int(row["question_index"])
            provided_ans = answers_by_index.get(q_idx)
            if provided_ans is None:
                write_audit_event(
                    db_path,
                    event_type="creator_recovery",
                    decision="DENIED",
                    details={"reason": f"Не дан ответ на вопрос #{q_idx}"},
                    actor_id=creator_id,
                    owner_id=creator_id,
                    workspace_id=prof["commercial_workspace_id"],
                    operation_type="recover_creator_access",
                )
                return False
            candidate_hash = _hash_secret(str(provided_ans), str(row["answer_salt"]))
            if not hmac.compare_digest(candidate_hash, str(row["answer_hash"])):
                write_audit_event(
                    db_path,
                    event_type="creator_recovery",
                    decision="DENIED",
                    details={"reason": f"Неверный ответ на вопрос #{q_idx}"},
                    actor_id=creator_id,
                    owner_id=creator_id,
                    workspace_id=prof["commercial_workspace_id"],
                    operation_type="recover_creator_access",
                )
                return False

        conn.execute(
            "UPDATE users SET is_active = 1 WHERE id = ?",
            (int(creator_id),),
        )
        conn.commit()

    write_audit_event(
        db_path,
        event_type="creator_recovery",
        decision="ALLOWED",
        details={"verified_questions": REQUIRED_SECURITY_QUESTIONS},
        actor_id=creator_id,
        owner_id=creator_id,
        workspace_id=prof["commercial_workspace_id"],
        operation_type="recover_creator_access",
    )
    return True


def grant_admin_permission(
    db_path: str | Path,
    *,
    granted_by: int,
    admin_user_id: int,
    group_name: str,
    permission_key: str,
    workspace_id: int | None = None,
) -> None:
    init_access_control_tables(db_path)
    allowed_keys = PERMISSION_GROUPS.get(group_name)
    if allowed_keys is None:
        raise ValueError(f"Неизвестная группа прав: '{group_name}'")
    if permission_key not in allowed_keys:
        raise ValueError(f"Право '{permission_key}' не входит в группу '{group_name}'")

    with get_connection(db_path) as conn:
        granter = conn.execute("SELECT role, is_active FROM users WHERE id = ?", (int(granted_by),)).fetchone()
        if granter is None or not bool(granter["is_active"]) or granter["role"] != "creator":
            raise PermissionError("Выдавать права администраторам может только активный Создатель")

        target = conn.execute("SELECT role, is_active FROM users WHERE id = ?", (int(admin_user_id),)).fetchone()
        if target is None or target["role"] not in ("admin", "creator"):
            raise ValueError("Целевой пользователь должен иметь роль 'admin' или 'creator'")

        conn.execute(
            """
            INSERT INTO admin_permissions (
                admin_user_id, workspace_id, group_name, permission_key, granted_by, granted_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(admin_user_id, workspace_id, permission_key) DO UPDATE SET
                group_name = excluded.group_name,
                granted_by = excluded.granted_by,
                granted_at = excluded.granted_at
            """,
            (
                int(admin_user_id),
                int(workspace_id) if workspace_id is not None else None,
                group_name,
                permission_key,
                int(granted_by),
                utc_now(),
            ),
        )
        conn.commit()

    write_audit_event(
        db_path,
        event_type="admin_permission",
        decision="GRANTED",
        details={
            "admin_user_id": int(admin_user_id),
            "workspace_id": workspace_id,
            "group_name": group_name,
            "permission_key": permission_key,
        },
        actor_id=granted_by,
        owner_id=granted_by,
        workspace_id=workspace_id,
        operation_type="grant_admin_permission",
    )


def revoke_admin_permission(
    db_path: str | Path,
    *,
    revoked_by: int,
    admin_user_id: int,
    permission_key: str,
    workspace_id: int | None = None,
) -> int:
    init_access_control_tables(db_path)
    with get_connection(db_path) as conn:
        revoker = conn.execute("SELECT role, is_active FROM users WHERE id = ?", (int(revoked_by),)).fetchone()
        if revoker is None or not bool(revoker["is_active"]) or revoker["role"] != "creator":
            raise PermissionError("Отзывать права администраторам может только активный Создатель")

        if workspace_id is not None:
            cur = conn.execute(
                """
                DELETE FROM admin_permissions
                WHERE admin_user_id = ? AND permission_key = ? AND workspace_id = ?
                """,
                (int(admin_user_id), permission_key, int(workspace_id)),
            )
        else:
            cur = conn.execute(
                """
                DELETE FROM admin_permissions
                WHERE admin_user_id = ? AND permission_key = ?
                """,
                (int(admin_user_id), permission_key),
            )
        conn.commit()
        removed = int(cur.rowcount or 0)

    write_audit_event(
        db_path,
        event_type="admin_permission",
        decision="REVOKED",
        details={
            "admin_user_id": int(admin_user_id),
            "workspace_id": workspace_id,
            "permission_key": permission_key,
            "removed": removed,
        },
        actor_id=revoked_by,
        owner_id=revoked_by,
        workspace_id=workspace_id,
        operation_type="revoke_admin_permission",
    )
    return removed


def has_permission(
    db_path: str | Path,
    *,
    user_id: int,
    permission_key: str,
    workspace_id: int | None = None,
) -> bool:
    init_access_control_tables(db_path)
    with get_connection(db_path) as conn:
        user = conn.execute(
            "SELECT role, is_active FROM users WHERE id = ?",
            (int(user_id),),
        ).fetchone()
        if user is None or not bool(user["is_active"]):
            return False
        if user["role"] == "creator":
            return True
        if user["role"] != "admin":
            return False

        if workspace_id is not None:
            row = conn.execute(
                """
                SELECT 1 FROM admin_permissions
                WHERE admin_user_id = ? AND permission_key = ?
                  AND (workspace_id = ? OR workspace_id IS NULL)
                LIMIT 1
                """,
                (int(user_id), permission_key, int(workspace_id)),
            ).fetchone()
        else:
            row = conn.execute(
                """
                SELECT 1 FROM admin_permissions
                WHERE admin_user_id = ? AND permission_key = ?
                LIMIT 1
                """,
                (int(user_id), permission_key),
            ).fetchone()
        return row is not None


def issue_emergency_access(
    db_path: str | Path,
    *,
    creator_id: int,
    platform_hint: str = "windows_linux_termux",
    ttl_minutes: int = 30,
) -> dict[str, Any]:
    """Создаёт временный аварийный код доступа для Windows/Linux и Termux на Android."""
    init_access_control_tables(db_path)
    now_dt = datetime.now(timezone.utc)
    expires_iso = (now_dt + timedelta(minutes=max(5, int(ttl_minutes)))).isoformat()
    token_id = str(secrets.token_hex(8))
    emergency_code = secrets.token_urlsafe(12)
    code_hash = hashlib.sha256(emergency_code.encode("utf-8")).hexdigest()

    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO emergency_access_tokens (
                token_id, creator_id, platform_hint, code_hash, expires_at, used_at, created_at
            ) VALUES (?, ?, ?, ?, ?, NULL, ?)
            """,
            (token_id, int(creator_id), str(platform_hint), code_hash, expires_iso, now_dt.isoformat()),
        )
        conn.commit()

    write_audit_event(
        db_path,
        event_type="emergency_access",
        decision="ISSUED",
        details={"token_id": token_id, "platform_hint": platform_hint, "expires_at": expires_iso},
        actor_id=creator_id,
        owner_id=creator_id,
        operation_type="issue_emergency_access",
    )
    return {
        "token_id": token_id,
        "emergency_code": emergency_code,
        "platform_hint": platform_hint,
        "expires_at": expires_iso,
    }


def redeem_emergency_access(
    db_path: str | Path,
    *,
    token_id: str,
    emergency_code: str,
) -> bool:
    init_access_control_tables(db_path)
    now_dt = datetime.now(timezone.utc)
    candidate_hash = hashlib.sha256(str(emergency_code or "").encode("utf-8")).hexdigest()

    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM emergency_access_tokens WHERE token_id = ?",
            (str(token_id),),
        ).fetchone()
        if row is None or row["used_at"] is not None:
            return False

        exp_dt = datetime.fromisoformat(str(row["expires_at"]))
        if exp_dt.tzinfo is None:
            exp_dt = exp_dt.replace(tzinfo=timezone.utc)
        if exp_dt <= now_dt:
            return False

        if not hmac.compare_digest(candidate_hash, str(row["code_hash"])):
            write_audit_event(
                db_path,
                event_type="emergency_access",
                decision="DENIED",
                details={"token_id": token_id, "reason": "Неверный аварийный код"},
                actor_id=row["creator_id"],
                owner_id=row["creator_id"],
                operation_type="redeem_emergency_access",
            )
            return False

        conn.execute(
            "UPDATE emergency_access_tokens SET used_at = ? WHERE token_id = ?",
            (now_dt.isoformat(), str(token_id)),
        )
        conn.execute(
            "UPDATE users SET is_active = 1 WHERE id = ?",
            (int(row["creator_id"]),),
        )
        conn.commit()

    write_audit_event(
        db_path,
        event_type="emergency_access",
        decision="REDEEMED",
        details={"token_id": token_id, "platform_hint": row["platform_hint"]},
        actor_id=row["creator_id"],
        owner_id=row["creator_id"],
        operation_type="redeem_emergency_access",
    )
    return True