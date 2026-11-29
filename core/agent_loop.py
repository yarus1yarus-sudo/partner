import time
from pathlib import Path
from storage.database import get_connection, write_audit_event


def check_workspace_access(db_path: Path, workspace_id: int, owner_id: int) -> dict | None:
    """Проверяет существование рабочего пространства и его принадлежность владельцу из доверенной БД."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT w.id, w.owner_id, w.title, w.autonomy_mode, w.paid_mode_enabled, u.is_active
            FROM workspaces w
            JOIN users u ON u.id = w.owner_id
            WHERE w.id = ? AND w.owner_id = ?
            """,
            (workspace_id, owner_id),
        ).fetchone()
        return dict(row) if row else None


def run_single_heartbeat(db_path: Path, workspace_id: int, owner_id: int) -> str:
    ws = check_workspace_access(db_path, workspace_id, owner_id)
    if ws is None:
        write_audit_event(
            db_path,
            event_type="heartbeat_check",
            decision="DENIED",
            details="Рабочее пространство не найдено или не принадлежит владельцу.",
            actor_id=owner_id,
            owner_id=owner_id,
            workspace_id=workspace_id,
            operation_type="heartbeat",
        )
        return "ОШИБКА: доступ к рабочему пространству запрещён."

    if not ws["is_active"]:
        write_audit_event(
            db_path,
            event_type="heartbeat_check",
            decision="DENIED",
            details="Учётная запись владельца неактивна.",
            actor_id=owner_id,
            owner_id=owner_id,
            workspace_id=workspace_id,
            operation_type="heartbeat",
        )
        return "ОШИБКА: учётная запись владельца заблокирована/неактивна."

    mode = ws["autonomy_mode"]
    if mode == "DISABLED":
        write_audit_event(
            db_path,
            event_type="heartbeat_check",
            decision="DENIED",
            details="Режим автономности DISABLED.",
            actor_id=owner_id,
            owner_id=owner_id,
            workspace_id=workspace_id,
            operation_type="heartbeat",
        )
        return "ОСТАНОВЛЕНО: для рабочего пространства выбран режим DISABLED."

    write_audit_event(
        db_path,
        event_type="heartbeat_check",
        decision="ALLOWED",
        details=f"Агент на связи. Режим: {mode}. Платный режим: {'ВКЛ' if ws['paid_mode_enabled'] else 'ВЫКЛ'}.",
        actor_id=owner_id,
        owner_id=owner_id,
        workspace_id=workspace_id,
        operation_type="heartbeat",
    )
    return f"АГЕНТ ОЖИДАЕТ ЗАДАЧ | Пространство #{ws['id']} ({ws['title']}) | Режим: {mode}"


def run_agent_loop(
    db_path: Path,
    workspace_id: int,
    owner_id: int,
    interval_sec: int = 5,
    max_cycles: int | None = None,
) -> None:
    cycles = 0
    while True:
        status_text = run_single_heartbeat(db_path, workspace_id, owner_id)
        print(status_text, flush=True)
        cycles += 1
        if max_cycles is not None and cycles >= max_cycles:
            break
        time.sleep(interval_sec)