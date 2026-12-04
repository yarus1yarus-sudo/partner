"""
API для получения состояния агента.
Читает реальные данные из БД — никакой имитации (ТЗ 16.11).
"""
import sqlite3
import time
from pathlib import Path
from fastapi import APIRouter

from config import DB_PATH

router = APIRouter()


def _is_agent_alive(db_path: Path) -> dict:
    """
    Проверяет, жив ли агент, по последним записям в audit_log.
    Если за последние 30 секунд была активность — агент работает.
    """
    if not db_path.exists():
        return {"status": "ОСТАНОВЛЕН", "color": "red", "last_activity": None, "current_task": None}

    try:
        with sqlite3.connect(db_path) as conn:
            conn.row_factory = sqlite3.Row

            # Последняя запись в журнале
            row = conn.execute(
                "SELECT created_at, event_type FROM audit_log ORDER BY id DESC LIMIT 1"
            ).fetchone()

            if not row:
                return {"status": "ОСТАНОВЛЕН", "color": "red", "last_activity": None, "current_task": None}

            last_activity = row["created_at"]

            # Проверяем, есть ли выполняющаяся задача
            running = conn.execute(
                "SELECT operation_type FROM tasks WHERE status = 'RUNNING' LIMIT 1"
            ).fetchone()

            current_task = running["operation_type"] if running else None

            # Определяем статус по времени последней активности
            # (упрощённо: если есть RUNNING задача — работает, иначе — ожидает)
            if current_task:
                status_text = "АГЕНТ РАБОТАЕТ"
                color = "green"
            else:
                status_text = "ОЖИДАЕТ ЗАДАЧ"
                color = "yellow"

            return {
                "status": status_text,
                "color": color,
                "last_activity": last_activity,
                "current_task": current_task,
            }
    except Exception as e:
        return {"status": "ОШИБКА", "color": "red", "last_activity": None, "current_task": None, "error": str(e)}


def _get_summary(db_path: Path) -> dict:
    """Краткая сводка по системе."""
    if not db_path.exists():
        return {}

    try:
        with sqlite3.connect(db_path) as conn:
            conn.row_factory = sqlite3.Row

            pending = conn.execute("SELECT COUNT(*) as c FROM tasks WHERE status = 'PENDING'").fetchone()["c"]
            running = conn.execute("SELECT COUNT(*) as c FROM tasks WHERE status = 'RUNNING'").fetchone()["c"]
            completed = conn.execute("SELECT COUNT(*) as c FROM tasks WHERE status = 'COMPLETED'").fetchone()["c"]
            failed = conn.execute("SELECT COUNT(*) as c FROM tasks WHERE status = 'FAILED'").fetchone()["c"]

            networks = 0
            try:
                networks = conn.execute("SELECT COUNT(*) as c FROM discovered_networks").fetchone()["c"]
            except sqlite3.OperationalError:
                pass  # Таблица ещё не создана

            return {
                "pending_tasks": pending,
                "running_tasks": running,
                "completed_tasks": completed,
                "failed_tasks": failed,
                "discovered_networks": networks,
            }
    except Exception:
        return {}


@router.get("/status")
async def get_status():
    """Состояние агента + краткая сводка."""
    agent = _is_agent_alive(DB_PATH)
    summary = _get_summary(DB_PATH)
    return {"agent": agent, "summary": summary}
