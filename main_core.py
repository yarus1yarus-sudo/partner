from config import DB_PATH, HEARTBEAT_INTERVAL_SEC
from storage.database import (
    ensure_initial_creator_workspace,
    init_db,
    write_audit_event,
)
from core.agent_loop import run_agent_loop


def main() -> None:
    init_db(DB_PATH)
    creator_id, workspace_id = ensure_initial_creator_workspace(DB_PATH)
    write_audit_event(
        DB_PATH,
        event_type="agent_start",
        decision="ALLOWED",
        details="Запущено вычислительное ядро ПАРТНЁРА (Шаг 1).",
        actor_id=creator_id,
        owner_id=creator_id,
        workspace_id=workspace_id,
        operation_type="start_core",
    )
    print("Запуск ядра «ПАРТНЁР»... Для остановки нажми Ctrl+F2 или Stop в PyCharm.")
    try:
        run_agent_loop(
            db_path=DB_PATH,
            workspace_id=workspace_id,
            owner_id=creator_id,
            interval_sec=HEARTBEAT_INTERVAL_SEC,
        )
    except KeyboardInterrupt:
        write_audit_event(
            DB_PATH,
            event_type="agent_stop",
            decision="ALLOWED",
            details="Ядро ПАРТНЁРА остановлено пользователем.",
            actor_id=creator_id,
            owner_id=creator_id,
            workspace_id=workspace_id,
            operation_type="stop_core",
        )
        print("\nЯдро остановлено.")


if __name__ == "__main__":
    main()