from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any, Dict, List
import uuid

from core.task_queue import init_task_queue
from core.task_runner import init_db, startup_recovery
from handlers import build_handlers
from planner import build_plan_from_goal
from runner_loop import run_loop_with_ctrl_c
from security.permissions import AutonomyMode, normalize_mode


DB_PATH = Path("data/partner.db")


def enqueue_steps(db_path: Path, steps: List[Dict[str, Any]], workspace_id: int = 1) -> List[str]:
    task_ids: List[str] = []
    with sqlite3.connect(db_path) as conn:
        for step in steps:
            task_id = str(uuid.uuid4())
            now_iso = datetime.now(timezone.utc).isoformat()
            payload_json = json.dumps(step.get("payload") or {}, ensure_ascii=False)
            conn.execute(
                """
                INSERT INTO task_queue (
                    task_id, workspace_id, operation_type, status, is_mutating,
                    idempotency_key, payload_json, result_json, error_message,
                    created_at, updated_at
                ) VALUES (?, ?, ?, 'PENDING', ?, NULL, ?, NULL, NULL, ?, ?)
                """,
                (
                    task_id,
                    workspace_id,
                    step["op"],
                    int(step.get("is_mutating", 1)),
                    payload_json,
                    now_iso,
                    now_iso,
                ),
            )
            task_ids.append(task_id)
        conn.commit()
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
    workspace_id = 1
    owner_id = 1
    mode = normalize_mode("AUTOMATIC") if callable(normalize_mode) else AutonomyMode.AUTOMATIC
    mode_str = mode.value if hasattr(mode, "value") else str(mode)

    init_db(DB_PATH)
    init_task_queue(DB_PATH)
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

        plan_desc, steps = build_plan_from_goal(goal)
        print(f"\n[ПАРТНЁР | ПЛАН] {plan_desc}")
        print(f"[ПАРТНЁР | ШАГИ] Всего операций: {len(steps)} -> {[s['op'] for s in steps]}")

        task_ids = enqueue_steps(DB_PATH, steps, workspace_id=workspace_id)

        run_loop_with_ctrl_c(
            db_path=DB_PATH,
            workspace_id=workspace_id,
            owner_id=owner_id,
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