"""
API для журнала работы агента.
"""
import sqlite3
from fastapi import APIRouter

from config import DB_PATH

router = APIRouter()


@router.get("/audit")
async def get_audit(limit: int = 100):
    """Журнал событий."""
    if not DB_PATH.exists():
        return {"events": []}

    try:
        with sqlite3.connect(DB_PATH) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """SELECT id, event_type, operation_type, decision, 
                          task_id, details, created_at
                   FROM audit_log 
                   ORDER BY id DESC LIMIT ?""",
                (limit,),
            ).fetchall()
            return {"events": [dict(r) for r in rows]}
    except Exception as e:
        return {"events": [], "error": str(e)}
