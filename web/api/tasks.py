"""
API для работы с задачами агента.
"""
import sqlite3
from pathlib import Path
from fastapi import APIRouter

from config import DB_PATH

router = APIRouter()


@router.get("/tasks")
async def get_tasks(status: str = None, limit: int = 50):
    """
    Список задач.
    status: PENDING, RUNNING, COMPLETED, FAILED (или None — все)
    """
    if not DB_PATH.exists():
        return {"tasks": []}

    try:
        with sqlite3.connect(DB_PATH) as conn:
            conn.row_factory = sqlite3.Row

            if status:
                rows = conn.execute(
                    """SELECT id, operation_type, status, result, error_message, 
                              created_at, updated_at, workspace_id
                       FROM tasks 
                       WHERE status = ? 
                       ORDER BY updated_at DESC LIMIT ?""",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """SELECT id, operation_type, status, result, error_message, 
                              created_at, updated_at, workspace_id
                       FROM tasks 
                       ORDER BY updated_at DESC LIMIT ?""",
                    (limit,),
                ).fetchall()

            return {"tasks": [dict(r) for r in rows]}
    except Exception as e:
        return {"tasks": [], "error": str(e)}
