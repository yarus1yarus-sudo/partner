from pathlib import Path
import sqlite3
from typing import Any, Dict, List

from core.task_queue import enqueue_task, init_task_queue
from core.task_runner import init_db, startup_recovery
from handlers import build_handlers
from planner import build_plan_from_goal
from runner_loop import run_loop_with_ctrl_c
from security.permissions import AutonomyMode, normalize_mode
from storage.database import ensure_initial_creator_workspace, get_workspace_context
from core.partner_marketing import init_marketing_tables
from config import DEFAULT_AUTONOMY_MODE, IS_TEST_MODE


DB_PATH = Path("data/partner.db")


def enqueue_steps(
    db_path: Path,
    steps: List[Dict[str, Any]],
    workspace_id: int = 1,
    actor_id: int | None = None,
) -> List[str]:
    task_ids: List[str] = []
    for step in steps:
        rec = enqueue_task(
            db_path,
            workspace_id=workspace_id,
            operation_type=step["op"],
            payload=step.get("payload") or {},
            is_mutating=bool(step.get("is_mutating", 1)),
            actor_id=actor_id,
        )
        task_ids.append(rec.task_id)
    return task_ids


def fetch_execution_report(db_path: Path, task_ids: List[str]) -> List[Dict[str, Any]]:
    if not task_ids:
        return []
    placeholders = ",".join("?" for _ in task_ids)
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            f"""
            SELECT task_id, operation_type, status, result_json, error_message
            FROM task_queue
            WHERE task_id IN ({placeholders})
            """,
            task_ids,
        ).fetchall()

    by_id = {r["task_id"]: dict(r) for r in rows}
    ordered: List[Dict[str, Any]] = []
    for tid in task_ids:
        if tid in by_id:
            ordered.append(by_id[tid])
    return ordered


def main() -> None:
    init_db(DB_PATH)
    init_task_queue(DB_PATH)
    init_marketing_tables(DB_PATH)
    print("[STARTUP] Таблицы маркетинга инициализированы.")
    creator_id, workspace_id = ensure_initial_creator_workspace(DB_PATH)
    ws_ctx = get_workspace_context(DB_PATH, workspace_id) or {}
    db_mode = ws_ctx.get("autonomy_mode")
    final_mode = db_mode if db_mode else DEFAULT_AUTONOMY_MODE
    mode_str = normalize_mode(final_mode).value

    if IS_TEST_MODE:
        print("[STARTUP] ⚠️ ВКЛЮЧЕН ТЕСТОВЫЙ РЕЖИМ (из config.ini)")
    if mode_str == "DISABLED":
        mode_str = AutonomyMode.APPROVAL.value

    recovered = startup_recovery(DB_PATH)

    print("==========================================")
    print("   АГЕНТ «ПАРТНЁР» ГОТОВ К РАБОТЕ")
    print(f"   Восстановлено зависших задач: {recovered}")
    print("==========================================")
    print("Напиши задачу обычным языком (или 'выход' для завершения):")

    handlers = build_handlers()

    while True:
        try:
            goal = input("\n[ТЫ] > ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n[ПАРТНЁР] Завершаю работу.")
            break

        if not goal:
            continue
        if goal.lower() in ("выход", "exit", "quit", "q"):
            print("[ПАРТНЁР] Работа завершена.")
            break

        # --- НОВЫЕ КОМАНДЫ УПРАВЛЕНИЯ ОДОБРЕНИЕМ ---
        cmd_lower = goal.lower()

        if cmd_lower in ("ожидание", "pending", "одобрения"):
            from core.task_queue import get_pending_tasks
            pending = get_pending_tasks(DB_PATH, workspace_id)
            if not pending:
                print("[ПАРТНЁР] Нет задач, ожидающих одобрения.")
            else:
                print("\n[ПАРТНЁР | ОЖИДАЮТ ОДОБРЕНИЯ]:")
                for p in pending:
                    print(f"  - ID: {p['task_id']} | Операция: {p['operation_type']} | Данные: {p['payload']}")
            continue

        if cmd_lower.startswith("одобри ") or cmd_lower.startswith("approve "):
            from core.task_queue import approve_task
            parts = cmd_lower.split()
            if len(parts) >= 2:
                tid = parts[1]
                if approve_task(DB_PATH, tid, creator_id):
                    print(f"[ПАРТНЁР] Задача {tid} одобрена и поставлена в очередь на выполнение.")
                    # Опционально: можно сразу вызвать run_loop_with_ctrl_c для немедленного выполнения
                else:
                    print(f"[ПАРТНЁР] Задача {tid} не найдена или уже обработана.")
            continue

        if cmd_lower.startswith("отклони ") or cmd_lower.startswith("reject "):
            from core.task_queue import reject_task
            parts = goal.split(maxsplit=1)  # используем goal, чтобы сохранить регистр причины, если она есть
            cmd_parts = parts[0].lower().split()
            tid = cmd_parts[1] if len(cmd_parts) > 1 else ""
            reason = parts[1].strip() if len(parts) > 1 else "Отклонено пользователем"

            if tid and reject_task(DB_PATH, tid, creator_id, reason):
                print(f"[ПАРТНЁР] Задача {tid} отклонена. Причина: {reason}")
            else:
                print(f"[ПАРТНЁР] Задача {tid} не найдена или уже обработана.")
            continue
        # ---------------------------------------------Добавление товара


        plan_desc, steps = build_plan_from_goal(goal)
        print(f"\n[ПАРТНЁР | ПЛАН] {plan_desc}")
        print(f"[ПАРТНЁР | ШАГИ] Всего операций: {len(steps)} -> {[s['op'] for s in steps]}")

        task_ids = enqueue_steps(DB_PATH, steps, workspace_id=workspace_id, actor_id=creator_id)

        run_loop_with_ctrl_c(
            db_path=DB_PATH,
            workspace_id=workspace_id,
            owner_id=creator_id,
            handlers=handlers,
            mode_str=mode_str,
            poll_interval=0.5,
            max_idle_steps=1,
            snapshot_interval_sec=30.0,
        )

        report = fetch_execution_report(DB_PATH, task_ids)
        print("\n[ПАРТНЁР | ИТОГОВЫЙ ОТЧЁТ]")
        for idx, item in enumerate(report, start=1):
            status = item["status"]
            op = item["operation_type"]
            if status == "COMPLETED":
                print(f"  {idx}. {op}: ВЫПОЛНЕНО -> {item['result_json']}")
            elif status == "WAITING_APPROVAL":
                print(f"  {idx}. {op}: ОЖИДАЕТ ТВОЕГО ОДОБРЕНИЯ (task_id={item['task_id']})")
            else:
                print(f"  {idx}. {op}: {status} | ошибка={item['error_message']}")


if __name__ == "__main__":
    main()