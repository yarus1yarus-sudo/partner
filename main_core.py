# main_core.py
from pathlib import Path
import sys

# Импорт рабочих модулей
from core.task_queue import init_task_queue, recover_interrupted_tasks
from storage.database import ensure_initial_creator_workspace, get_workspace_context
from handlers import build_handlers
from planner import build_plan_from_goal
from runner_loop import run_loop_with_ctrl_c
from security.permissions import AutonomyMode, normalize_mode

DB_PATH = Path("data/partner.db")


def main_interactive_cli() -> None:
    print("[STARTUP] Инициализация базы данных...")

    # 1. Создаем создателя и его рабочее пространство (безопасно)
    creator_id, workspace_id = ensure_initial_creator_workspace(DB_PATH)
    print(f"[STARTUP] Создатель ID={creator_id}, Workspace ID={workspace_id}")

    # 2. Инициализируем очередь задач
    init_task_queue(DB_PATH)

    # 3. Восстанавливаем прерванные задачи (безопасный метод из task_queue)
    recovered_count = recover_interrupted_tasks(DB_PATH, workspace_id=workspace_id, requeue=True)
    print(f"[RECOVERY] Восстановлено {recovered_count} задач в статус PENDING.")

    # 4. Получаем контекст рабочего пространства
    ws_ctx = get_workspace_context(DB_PATH, workspace_id)
    if not ws_ctx:
        print("[ERROR] Не удалось получить контекст рабочего пространства.")
        return

    mode_str = ws_ctx.get("autonomy_mode", "APPROVAL")
    owner_id = ws_ctx["owner_id"]

    print(f"[CONFIG] Режим автономности: {mode_str}")
    print("=" * 40)
    print("   ПАРТНЁР v0.2 (Fixed CLI)")
    print("=" * 40)

    # 5. Загружаем обработчики
    handlers = build_handlers()
    print(f"[HANDLERS] Загружено обработчиков: {len(handlers)}")
    for h_name in handlers.keys():
        print(f"   - {h_name}")

    # 6. Цикл взаимодействия с пользователем
    while True:
        try:
            user_input = input("\n[ТЫ] > ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n[EXIT] Пользователь завершил работу.")
            break

        if not user_input:
            continue

        cmd_lower = user_input.lower()
        if cmd_lower in ("выход", "exit", "quit", "stop"):
            print("[EXIT] Остановка агента...")
            break

        # Парсим цель в план
        plan_desc, steps = build_plan_from_goal(user_input)
        print(f"\n[PLAN] {plan_desc}")
        print(f"[STEPS] Операции: {[s['op'] for s in steps]}")

        # Добавляем шаги в очередь
        from core.task_queue import enqueue_task
        task_ids = []
        for step in steps:
            rec = enqueue_task(
                db_path=DB_PATH,
                workspace_id=workspace_id,
                operation_type=step["op"],
                payload=step.get("payload") or {},
                is_mutating=bool(step.get("is_mutating", 1)),
                actor_id=creator_id,
                owner_id=owner_id,
            )
            task_ids.append(rec.task_id)

        print(f"[QUEUE] Добавлено задач: {len(task_ids)}")

        # Запускаем цикл исполнения этих задач
        run_loop_with_ctrl_c(
            db_path=DB_PATH,
            workspace_id=workspace_id,
            owner_id=owner_id,
            handlers=handlers,
            mode_str=mode_str,
            poll_interval=0.5,
            max_idle_steps=1,  # Останавливаемся сразу после очистки очереди
            snapshot_interval_sec=999.0,  # Отключаем автоснапшоты в интерактивном режиме
        )

        print("-" * 30)
        print("[RESULT] Выполнение цикла завершено.")


if __name__ == "__main__":
    main_interactive_cli()