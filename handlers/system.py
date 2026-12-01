# handlers/system.py
import sqlite3
from typing import Dict, Any
from datetime import datetime, timezone
from config import DB_PATH
from storage.database import get_connection


def handle_health_check(task) -> Dict[str, Any]:
    """Проверяет доступность БД и возвращает краткий отчет."""
    try:
        conn = get_connection(DB_PATH)

        # Используем правильную таблицу task_queue
        cursor = conn.execute("SELECT COUNT(*) FROM task_queue")
        total_tasks = cursor.fetchone()[0]

        # Проверка зависших задач (статус RUNNING)
        cursor = conn.execute("SELECT COUNT(*) FROM task_queue WHERE status = 'RUNNING'")
        running_tasks = cursor.fetchone()[0]

        # Проверка ожидающих задач
        cursor = conn.execute("SELECT COUNT(*) FROM task_queue WHERE status = 'PENDING'")
        pending_tasks = cursor.fetchone()[0]

        conn.close()

        return {
            "status": "OK",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "db_accessible": True,
            "total_tasks_in_history": total_tasks,
            "currently_running": running_tasks,
            "pending_tasks": pending_tasks,
            "message": "Система функционирует штатно."
        }
    except Exception as e:
        return {
            "status": "ERROR",
            "error": str(e),
            "message": "Не удалось подключиться к базе данных."
        }


def handle_queue_stats(task) -> Dict[str, Any]:
    """Возвращает распределение задач по статусам."""
    try:
        conn = get_connection(DB_PATH)
        # Группировка по таблице task_queue
        cursor = conn.execute("""
            SELECT status, COUNT(*) as count 
            FROM task_queue 
            GROUP BY status
        """)
        rows = cursor.fetchall()
        conn.close()

        stats = {row[0]: row[1] for row in rows}
        summary_lines = [f"{k}: {v}" for k, v in stats.items()]

        return {
            "distribution": stats,
            "summary": ", ".join(summary_lines) if summary_lines else "Нет задач в очереди"
        }
    except Exception as e:
        return {
            "error": str(e),
            "summary": f"Ошибка чтения статистики: {e}"
        }


def handle_storage_stats(task) -> Dict[str, Any]:
    """Статистика по рабочим пространствам и пользователям."""
    try:
        conn = get_connection(DB_PATH)

        cursor = conn.execute("SELECT COUNT(*) FROM users")
        users_count = cursor.fetchone()[0]

        cursor = conn.execute("SELECT COUNT(*) FROM workspaces")
        ws_count = cursor.fetchone()[0]

        conn.close()

        return {
            "users_total": users_count,
            "workspaces_total": ws_count,
            "message": "Хранилище данных доступно."
        }
    except Exception as e:
        return {"error": str(e)}