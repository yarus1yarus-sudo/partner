from pathlib import Path
import sqlite3
import time
from typing import Any, Dict, List

import core.agent_loop as al_mod
from core.task_queue import enqueue_task
from core.task_runner import run_next_task


def print_recent_audit(db_path: Path, limit: int = 5) -> None:
    print(f"\n[AUDIT] Последние {limit} записей журнала:")
    try:
        with sqlite3.connect(db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows: List[sqlite3.Row] = conn.execute(
                """
                SELECT id, event_type, operation_type, decision, task_id, details, created_at
                FROM audit_log
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        for r in reversed(rows):
            print(
                f"  #{r['id']} | {r['event_type']} | op={r['operation_type']} | "
                f"decision={r['decision']} | task={r['task_id']}"
            )
    except Exception as exc:
        print(f"  Не удалось прочитать audit_log: {exc!r}")


def enqueue_periodic_snapshot(
    db_path: Path,
    workspace_id: int,
    owner_id: int,
    mode_str: str,
) -> None:
    created = enqueue_task(
        db_path=db_path,
        workspace_id=workspace_id,
        operation_type="snapshot_report",
        payload={"title": "periodic_snapshot"},
        is_mutating=True,
        autonomy_mode=mode_str,
        actor_id=owner_id,
        owner_id=owner_id,
    )
    c_id = getattr(created, "task_id", getattr(created, "id", created))
    print(f"[SCHED] По расписанию поставлен snapshot_report: {c_id}")


def run_loop_with_ctrl_c(
    db_path: Path,
    workspace_id: int,
    owner_id: int,
    handlers: Dict[str, Any],
    mode_str: str,
    poll_interval: float = 1.0,
    max_idle_steps: int = 2,
    snapshot_interval_sec: float = 15.0,
) -> None:
    print("[LOOP] Цикл агента запущен. Для остановки нажми Ctrl + C.")
    step = 0
    idle_steps = 0
    last_snapshot_at = time.monotonic()
    try:
        while True:
            step += 1
            now = time.monotonic()
            if now - last_snapshot_at >= snapshot_interval_sec:
                last_snapshot_at = now
                idle_steps = 0
                enqueue_periodic_snapshot(
                    db_path=db_path,
                    workspace_id=workspace_id,
                    owner_id=owner_id,
                    mode_str=mode_str,
                )

            hb = al_mod.run_single_heartbeat(
                db_path=db_path,
                workspace_id=workspace_id,
                owner_id=owner_id,
            )
            finished = run_next_task(
                db_path=db_path,
                workspace_id=workspace_id,
                handlers=handlers,
                autonomy_mode=mode_str,
                actor_id=owner_id,
                owner_id=owner_id,
            )
            if finished is not None:
                idle_steps = 0
                f_id = getattr(finished, "task_id", getattr(finished, "id", finished))
                f_type = getattr(finished, "operation_type", "unknown")
                f_status = getattr(finished, "status", "unknown")
                f_result = getattr(finished, "result", None)
                f_error = getattr(finished, "error_message", None)
                print(
                    f"[LOOP] Шаг {step} (hb={hb}): задача {f_id} "
                    f"({f_type}) -> {f_status} | result={f_result} | error={f_error}"
                )
            else:
                idle_steps += 1
                print(
                    f"[LOOP] Шаг {step} (hb={hb}): очередь пуста "
                    f"({idle_steps}/{max_idle_steps}), жду {poll_interval}с..."
                )
                if idle_steps >= max_idle_steps:
                    print("[LOOP] Очередь пуста нужное число шагов, завершаем цикл.")
                    break
                time.sleep(poll_interval)
    except KeyboardInterrupt:
        print("\n[LOOP] Получен Ctrl + C. Цикл агента аккуратно остановлен.")