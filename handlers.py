from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import platform
import re
import shutil
import sqlite3
import sys
from types import SimpleNamespace
from typing import Any, Dict, List
import uuid


def handle_ping(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    return {"pong": True, "payload": payload}


def handle_update_config(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    return {"updated": True, "config": payload}


def handle_sys_info(task: Any) -> Dict[str, Any]:
    root = Path.cwd()
    entries = sorted(p.name for p in root.iterdir())
    return {
        "os": platform.system(),
        "os_release": platform.release(),
        "python_version": sys.version.split()[0],
        "cwd": str(root),
        "root_entries": entries,
    }


def _safe_file_in_dir(base_dir: Path, raw_name: Any, default_name: str, ext: str) -> Path:
    name_str = str(raw_name or default_name).strip()
    safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", name_str).strip("_") or default_name
    resolved_dir = base_dir.resolve()
    resolved_dir.mkdir(parents=True, exist_ok=True)
    target_file = (resolved_dir / f"{safe_name}{ext}").resolve()
    if resolved_dir not in target_file.parents:
        raise ValueError("Недопустимый путь к файлу")
    return target_file


def _notes_dir() -> Path:
    notes_dir = (Path.cwd() / "data" / "notes").resolve()
    notes_dir.mkdir(parents=True, exist_ok=True)
    return notes_dir


def _reports_dir() -> Path:
    reports_dir = (Path.cwd() / "data" / "reports").resolve()
    reports_dir.mkdir(parents=True, exist_ok=True)
    return reports_dir


def _backups_dir() -> Path:
    backups_dir = (Path.cwd() / "data" / "backups").resolve()
    backups_dir.mkdir(parents=True, exist_ok=True)
    return backups_dir


def _dir_stats(path: Path) -> Dict[str, int]:
    if not path.exists():
        return {"files": 0, "bytes": 0}
    files_count = 0
    total_bytes = 0
    for item in path.rglob("*"):
        if item.is_file():
            files_count += 1
            total_bytes += item.stat().st_size
    return {"files": files_count, "bytes": total_bytes}


def handle_write_note(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    content = str(payload.get("content", ""))
    target_file = _safe_file_in_dir(_notes_dir(), payload.get("name"), "note", ".txt")

    timestamp = datetime.now(timezone.utc).isoformat()
    target_file.write_text(f"[{timestamp}]\n{content}\n", encoding="utf-8")
    return {
        "saved": True,
        "path": str(target_file),
        "bytes": target_file.stat().st_size,
    }


def handle_read_note(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    target_file = _safe_file_in_dir(_notes_dir(), payload.get("name"), "note", ".txt")
    if not target_file.exists():
        raise FileNotFoundError(f"Заметка не найдена: {target_file.name}")
    return {
        "name": target_file.name,
        "content": target_file.read_text(encoding="utf-8"),
    }


def handle_delete_note(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    target_file = _safe_file_in_dir(_notes_dir(), payload.get("name"), "note", ".txt")
    if not target_file.exists():
        return {"deleted": False, "name": target_file.name, "reason": "not_found"}
    target_file.unlink()
    return {"deleted": True, "name": target_file.name}


def handle_list_notes(task: Any) -> Dict[str, Any]:
    notes_dir = _notes_dir()
    files = sorted(p.name for p in notes_dir.iterdir() if p.is_file())
    return {"notes": files}


def handle_search_notes(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    query = str(payload.get("query", "")).strip()
    if not query:
        return {"query": query, "matches": []}

    needle = query.lower()
    matches: List[Dict[str, Any]] = []
    notes_dir = _notes_dir()

    for file_path in sorted(notes_dir.iterdir()):
        if not file_path.is_file():
            continue
        lines = file_path.read_text(encoding="utf-8").splitlines()
        hit_lines = [
            {"line": idx, "text": line}
            for idx, line in enumerate(lines, start=1)
            if needle in line.lower()
        ]
        if hit_lines:
            matches.append({"file": file_path.name, "hits": hit_lines})

    return {"query": query, "matches": matches}


def handle_save_report(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    title = str(payload.get("title", "report")).strip() or "report"
    data = payload.get("data", {})
    target_file = _safe_file_in_dir(_reports_dir(), title, "report", ".json")

    report_doc = {
        "title": title,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "data": data,
    }
    target_file.write_text(
        json.dumps(report_doc, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {
        "saved": True,
        "path": str(target_file),
        "bytes": target_file.stat().st_size,
    }


def handle_list_reports(task: Any) -> Dict[str, Any]:
    reports_dir = _reports_dir()
    files = sorted(p.name for p in reports_dir.iterdir() if p.is_file())
    return {"reports": files}


def handle_read_report(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    target_file = _safe_file_in_dir(_reports_dir(), payload.get("title"), "report", ".json")
    if not target_file.exists():
        raise FileNotFoundError(f"Отчёт не найден: {target_file.name}")
    content = json.loads(target_file.read_text(encoding="utf-8"))
    return {
        "name": target_file.name,
        "report": content,
    }


def handle_delete_report(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    ext = ".txt" if str(payload.get("format", "json")).lower() == "txt" else ".json"
    target_file = _safe_file_in_dir(_reports_dir(), payload.get("title"), "report", ext)
    if not target_file.exists():
        return {"deleted": False, "name": target_file.name, "reason": "not_found"}
    target_file.unlink()
    return {"deleted": True, "name": target_file.name}


def handle_read_digest(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    target_file = _safe_file_in_dir(_reports_dir(), payload.get("name"), "agent_digest", ".txt")
    if not target_file.exists():
        raise FileNotFoundError(f"Дайджест не найден: {target_file.name}")
    return {
        "name": target_file.name,
        "content": target_file.read_text(encoding="utf-8"),
    }


def handle_snapshot_report(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    title = str(payload.get("title", "agent_snapshot")).strip() or "agent_snapshot"

    stats = handle_queue_stats(task)
    notes = sorted(p.name for p in _notes_dir().iterdir() if p.is_file())
    reports = sorted(p.name for p in _reports_dir().iterdir() if p.is_file())

    snapshot_data = {
        "queue_stats": stats,
        "notes": notes,
        "reports": reports,
    }
    target_file = _safe_file_in_dir(_reports_dir(), title, "agent_snapshot", ".json")
    report_doc = {
        "title": title,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "data": snapshot_data,
    }
    target_file.write_text(
        json.dumps(report_doc, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {
        "saved": True,
        "path": str(target_file),
        "summary": snapshot_data,
    }


def handle_export_digest(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    name = str(payload.get("name", "agent_digest")).strip() or "agent_digest"
    target_file = _safe_file_in_dir(_reports_dir(), name, "agent_digest", ".txt")

    stats = handle_queue_stats(task)
    audit = handle_audit_summary(task)
    notes = sorted(p.name for p in _notes_dir().iterdir() if p.is_file())
    reports = sorted(p.name for p in _reports_dir().iterdir() if p.is_file())

    lines = [
        "=== ДАЙДЖЕСТ АГЕНТА ПАРТНЁР ===",
        f"Время UTC: {datetime.now(timezone.utc).isoformat()}",
        f"Всего задач: {stats['total_tasks']} | По статусам: {stats['tasks_by_status']}",
        f"Событий аудита: {stats['audit_events']} | По решениям: {audit['by_decision']}",
        f"Заметок ({len(notes)}): {', '.join(notes) if notes else 'нет'}",
        f"Отчётов ({len(reports)}): {', '.join(reports) if reports else 'нет'}",
    ]
    target_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "saved": True,
        "path": str(target_file),
        "bytes": target_file.stat().st_size,
    }


def handle_export_metrics(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    title = str(payload.get("title", "agent_metrics")).strip() or "agent_metrics"

    metrics_data = {
        "queue_stats": handle_queue_stats(task),
        "storage_stats": handle_storage_stats(task),
        "audit_summary": handle_audit_summary(task),
    }
    target_file = _safe_file_in_dir(_reports_dir(), title, "agent_metrics", ".json")
    report_doc = {
        "title": title,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "data": metrics_data,
    }
    target_file.write_text(
        json.dumps(report_doc, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {
        "saved": True,
        "path": str(target_file),
        "bytes": target_file.stat().st_size,
    }


def handle_reset_stuck_tasks(task: Any) -> Dict[str, Any]:
    db_path = Path.cwd() / "data" / "partner.db"
    now_iso = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(db_path) as conn:
        cur = conn.execute(
            """
            UPDATE task_queue
            SET status = 'PENDING', updated_at = ?
            WHERE status = 'RUNNING'
            """,
            (now_iso,),
        )
        conn.commit()
        reset_count = cur.rowcount

    return {
        "reset_to_pending": reset_count,
        "updated_at": now_iso,
    }


def handle_get_task_status(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    target_id = str(payload.get("task_id", "")).strip()
    if not target_id:
        raise ValueError("Не указан 'task_id'")

    db_path = Path.cwd() / "data" / "partner.db"
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            """
            SELECT task_id, workspace_id, operation_type, status,
                   result_json, error_message, created_at, updated_at
            FROM task_queue
            WHERE task_id = ?
            """,
            (target_id,),
        ).fetchone()

    if row is None:
        return {"found": False, "task_id": target_id}

    return {
        "found": True,
        "task_id": row["task_id"],
        "workspace_id": row["workspace_id"],
        "operation_type": row["operation_type"],
        "status": row["status"],
        "result_json": row["result_json"],
        "error_message": row["error_message"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def handle_cancel_task(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    target_id = str(payload.get("task_id", "")).strip()
    if not target_id:
        raise ValueError("Не указан 'task_id' для отмены")

    db_path = Path.cwd() / "data" / "partner.db"
    now_iso = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(db_path) as conn:
        cur = conn.execute(
            """
            UPDATE task_queue
            SET status = 'CANCELLED', updated_at = ?
            WHERE task_id = ?
              AND status IN ('PENDING', 'WAITING_APPROVAL')
            """,
            (now_iso, target_id),
        )
        conn.commit()
        cancelled_count = cur.rowcount

    return {
        "cancelled": cancelled_count > 0,
        "task_id": target_id,
        "updated_at": now_iso,
    }


def handle_purge_cancelled_tasks(task: Any) -> Dict[str, Any]:
    db_path = Path.cwd() / "data" / "partner.db"
    with sqlite3.connect(db_path) as conn:
        cur = conn.execute("DELETE FROM task_queue WHERE status = 'CANCELLED'")
        conn.commit()
        deleted_count = cur.rowcount

    return {"purged_cancelled": deleted_count}


def handle_list_pending_approvals(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    limit = max(1, min(100, int(payload.get("limit", 20))))
    db_path = Path.cwd() / "data" / "partner.db"

    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT task_id, workspace_id, operation_type, is_mutating, payload_json, created_at
            FROM task_queue
            WHERE status = 'WAITING_APPROVAL'
            ORDER BY created_at ASC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    items = [
        {
            "task_id": r["task_id"],
            "workspace_id": r["workspace_id"],
            "operation_type": r["operation_type"],
            "is_mutating": bool(r["is_mutating"]),
            "payload_json": r["payload_json"],
            "created_at": r["created_at"],
        }
        for r in rows
    ]
    return {"waiting_approvals": items, "count": len(items)}


def handle_fail_history(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    limit = max(1, min(50, int(payload.get("limit", 10))))
    db_path = Path.cwd() / "data" / "partner.db"

    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT task_id, operation_type, status, error_message, updated_at
            FROM task_queue
            WHERE status IN ('FAILED', 'CANCELLED')
            ORDER BY updated_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    items = [
        {
            "task_id": r["task_id"],
            "operation_type": r["operation_type"],
            "status": r["status"],
            "error_message": r["error_message"],
            "updated_at": r["updated_at"],
        }
        for r in rows
    ]
    return {"failed_items": items, "count": len(items)}


def handle_retry_failed_task(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    target_id = str(payload.get("task_id", "")).strip()
    db_path = Path.cwd() / "data" / "partner.db"

    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        if target_id:
            src_row = conn.execute(
                """
                SELECT workspace_id, operation_type, is_mutating, payload_json
                FROM task_queue
                WHERE task_id = ?
                """,
                (target_id,),
            ).fetchone()
        else:
            src_row = conn.execute(
                """
                SELECT workspace_id, operation_type, is_mutating, payload_json
                FROM task_queue
                WHERE status IN ('FAILED', 'CANCELLED')
                ORDER BY updated_at DESC
                LIMIT 1
                """,
            ).fetchone()

        if src_row is None:
            return {"retried": False, "reason": "no_failed_task_found"}

        new_task_id = str(uuid.uuid4())
        now_iso = datetime.now(timezone.utc).isoformat()
        conn.execute(
            """
            INSERT INTO task_queue (
                task_id, workspace_id, operation_type, status, is_mutating,
                idempotency_key, payload_json, result_json, error_message,
                created_at, updated_at
            ) VALUES (?, ?, ?, 'PENDING', ?, NULL, ?, NULL, NULL, ?, ?)
            """,
            (
                new_task_id,
                src_row["workspace_id"],
                src_row["operation_type"],
                src_row["is_mutating"],
                src_row["payload_json"],
                now_iso,
                now_iso,
            ),
        )
        conn.commit()

    return {
        "retried": True,
        "new_task_id": new_task_id,
        "operation_type": src_row["operation_type"],
    }


def handle_cleanup_old_tasks(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    days = int(payload.get("days", 7))
    if days < 0:
        raise ValueError("Параметр 'days' не может быть отрицательным")

    db_path = Path.cwd() / "data" / "partner.db"
    cutoff_iso = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    terminal_statuses = ("COMPLETED", "FAILED", "CANCELLED")

    with sqlite3.connect(db_path) as conn:
        cur = conn.execute(
            """
            DELETE FROM task_queue
            WHERE status IN (?, ?, ?)
              AND updated_at < ?
            """,
            (*terminal_statuses, cutoff_iso),
        )
        conn.commit()
        deleted_count = cur.rowcount

    return {
        "deleted": deleted_count,
        "days": days,
        "cutoff_iso": cutoff_iso,
    }


def handle_trim_audit_log(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    keep_last = int(payload.get("keep_last", 500))
    if keep_last < 1:
        raise ValueError("Параметр 'keep_last' должен быть не меньше 1")

    db_path = Path.cwd() / "data" / "partner.db"
    with sqlite3.connect(db_path) as conn:
        cur = conn.execute(
            """
            DELETE FROM audit_log
            WHERE id NOT IN (
                SELECT id FROM audit_log
                ORDER BY id DESC
                LIMIT ?
            )
            """,
            (keep_last,),
        )
        conn.commit()
        deleted_count = cur.rowcount

    return {
        "deleted": deleted_count,
        "keep_last": keep_last,
    }


def handle_recent_audit(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    limit = max(1, min(100, int(payload.get("limit", 10))))
    op_filter = str(payload.get("operation_type", "")).strip()
    db_path = Path.cwd() / "data" / "partner.db"

    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        if op_filter:
            rows = conn.execute(
                """
                SELECT id, event_type, operation_type, decision, task_id, created_at
                FROM audit_log
                WHERE operation_type = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (op_filter, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, event_type, operation_type, decision, task_id, created_at
                FROM audit_log
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

    entries = [
        {
            "id": r["id"],
            "event_type": r["event_type"],
            "operation_type": r["operation_type"],
            "decision": r["decision"],
            "task_id": r["task_id"],
            "created_at": r["created_at"],
        }
        for r in reversed(rows)
    ]
    return {"entries": entries, "count": len(entries)}


def handle_search_audit(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    query = str(payload.get("query", "")).strip()
    limit = max(1, min(100, int(payload.get("limit", 20))))
    if not query:
        return {"query": query, "matches": [], "count": 0}

    pattern = f"%{query}%"
    db_path = Path.cwd() / "data" / "partner.db"
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT id, event_type, operation_type, decision, task_id, created_at
            FROM audit_log
            WHERE event_type LIKE ? COLLATE NOCASE
               OR COALESCE(operation_type, '') LIKE ? COLLATE NOCASE
               OR COALESCE(decision, '') LIKE ? COLLATE NOCASE
               OR COALESCE(task_id, '') LIKE ? COLLATE NOCASE
            ORDER BY id DESC
            LIMIT ?
            """,
            (pattern, pattern, pattern, pattern, limit),
        ).fetchall()

    matches = [
        {
            "id": r["id"],
            "event_type": r["event_type"],
            "operation_type": r["operation_type"],
            "decision": r["decision"],
            "task_id": r["task_id"],
            "created_at": r["created_at"],
        }
        for r in reversed(rows)
    ]
    return {"query": query, "matches": matches, "count": len(matches)}


def handle_audit_summary(task: Any) -> Dict[str, Any]:
    db_path = Path.cwd() / "data" / "partner.db"
    with sqlite3.connect(db_path) as conn:
        by_decision_rows = conn.execute(
            """
            SELECT COALESCE(decision, 'UNKNOWN') AS d, COUNT(*) AS cnt
            FROM audit_log
            GROUP BY d
            ORDER BY cnt DESC
            """
        ).fetchall()
        by_op_rows = conn.execute(
            """
            SELECT COALESCE(operation_type, 'none') AS op, COUNT(*) AS cnt
            FROM audit_log
            GROUP BY op
            ORDER BY cnt DESC
            LIMIT 10
            """
        ).fetchall()

    return {
        "by_decision": {r[0]: r[1] for r in by_decision_rows},
        "top_operations": {r[0]: r[1] for r in by_op_rows},
    }


def handle_queue_stats(task: Any) -> Dict[str, Any]:
    db_path = Path.cwd() / "data" / "partner.db"
    with sqlite3.connect(db_path) as conn:
        status_rows = conn.execute(
            """
            SELECT status, COUNT(*) AS cnt
            FROM task_queue
            GROUP BY status
            ORDER BY status
            """
        ).fetchall()
        audit_total = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]

    by_status = {row[0]: row[1] for row in status_rows}
    return {
        "tasks_by_status": by_status,
        "total_tasks": sum(by_status.values()),
        "audit_events": audit_total,
    }


def handle_operations_stats(task: Any) -> Dict[str, Any]:
    db_path = Path.cwd() / "data" / "partner.db"
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT operation_type, status, COUNT(*) AS cnt
            FROM task_queue
            GROUP BY operation_type, status
            ORDER BY operation_type, status
            """
        ).fetchall()

    grouped: Dict[str, Dict[str, int]] = {}
    for op_type, status, cnt in rows:
        grouped.setdefault(op_type, {})[status] = cnt

    return {
        "by_operation": grouped,
        "distinct_operations": len(grouped),
    }


def handle_storage_stats(task: Any) -> Dict[str, Any]:
    db_file = Path.cwd() / "data" / "partner.db"
    sections = {
        "notes": _dir_stats(_notes_dir()),
        "reports": _dir_stats(_reports_dir()),
        "backups": _dir_stats(_backups_dir()),
        "db_file": {"files": 1 if db_file.is_file() else 0, "bytes": db_file.stat().st_size if db_file.is_file() else 0},
    }
    total_bytes = sum(s["bytes"] for s in sections.values())
    total_files = sum(s["files"] for s in sections.values())
    return {
        "sections": sections,
        "total_files": total_files,
        "total_bytes": total_bytes,
    }


def handle_health_check(task: Any) -> Dict[str, Any]:
    root = Path.cwd()
    db_path = root / "data" / "partner.db"
    required_dirs = ["core", "security", "storage", "data"]
    missing_dirs = [d for d in required_dirs if not (root / d).is_dir()]

    tables: List[str] = []
    db_ok = db_path.is_file()
    if db_ok:
        with sqlite3.connect(db_path) as conn:
            tables = sorted(
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            )

    required_tables = {"users", "workspaces", "task_queue", "audit_log"}
    missing_tables = sorted(required_tables - set(tables))

    return {
        "healthy": db_ok and not missing_dirs and not missing_tables,
        "db_exists": db_ok,
        "missing_dirs": missing_dirs,
        "missing_tables": missing_tables,
        "tables": tables,
    }


def handle_backup_data(task: Any) -> Dict[str, Any]:
    root = Path.cwd()
    data_dir = root / "data"
    backups_root = _backups_dir()

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    dest_dir = (backups_root / f"backup_{stamp}").resolve()
    if backups_root not in dest_dir.parents:
        raise ValueError("Недопустимый путь резервной копии")
    dest_dir.mkdir(parents=True, exist_ok=True)

    copied: List[str] = []
    db_file = data_dir / "partner.db"
    if db_file.is_file():
        shutil.copy2(db_file, dest_dir / "partner.db")
        copied.append("partner.db")

    for sub in ("notes", "reports"):
        src_sub = data_dir / sub
        if src_sub.is_dir():
            shutil.copytree(src_sub, dest_dir / sub, dirs_exist_ok=True)
            copied.append(sub)

    return {
        "backed_up": True,
        "backup_dir": str(dest_dir),
        "items": copied,
    }


def handle_list_backups(task: Any) -> Dict[str, Any]:
    backups_root = _backups_dir()
    items: List[Dict[str, Any]] = []
    for entry in sorted(backups_root.iterdir()):
        if entry.is_dir() and entry.name.startswith("backup_"):
            items.append(
                {
                    "name": entry.name,
                    "bytes": _dir_size_bytes(entry),
                }
            )
    return {"backups": items, "count": len(items)}


def _dir_size_bytes(path: Path) -> int:
    return _dir_stats(path)["bytes"]


def handle_cleanup_backups(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    keep_last = int(payload.get("keep_last", 3))
    if keep_last < 0:
        raise ValueError("Параметр 'keep_last' не может быть отрицательным")

    backups_root = _backups_dir()
    dirs = sorted(
        [p for p in backups_root.iterdir() if p.is_dir() and p.name.startswith("backup_")],
        key=lambda p: p.name,
    )
    to_delete = dirs[:-keep_last] if keep_last > 0 else dirs
    removed: List[str] = []

    for target in to_delete:
        if backups_root not in target.resolve().parents:
            continue
        shutil.rmtree(target)
        removed.append(target.name)

    return {
        "deleted_count": len(removed),
        "removed": removed,
        "keep_last": keep_last,
    }


def handle_list_operations(task: Any) -> Dict[str, Any]:
    ops = sorted(build_handlers().keys())
    return {"operations": ops, "count": len(ops)}


def handle_run_pipeline(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    steps = payload.get("steps") or []
    if not isinstance(steps, list):
        raise ValueError("Параметр 'steps' должен быть списком")

    registry = build_handlers()
    results: List[Dict[str, Any]] = []

    for idx, step in enumerate(steps, start=1):
        if not isinstance(step, dict) or not step.get("op"):
            raise ValueError(f"Некорректный шаг конвейера #{idx}")
        op_name = str(step["op"])
        if op_name == "run_pipeline":
            raise ValueError("Вложенный run_pipeline запрещён")
        handler = registry.get(op_name)
        if handler is None:
            raise ValueError(f"Неизвестная операция в конвейере: '{op_name}'")

        sub_task = SimpleNamespace(operation_type=op_name, payload=step.get("payload") or {})
        step_out = handler(sub_task)
        results.append({"step": idx, "op": op_name, "result": step_out})

    return {"executed_steps": len(results), "results": results}


def handle_maintenance_cycle(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    keep_audit = int(payload.get("keep_audit", 500))
    snapshot_title = str(payload.get("snapshot_title", "maintenance_snapshot")).strip() or "maintenance_snapshot"

    reset_res = handle_reset_stuck_tasks(task)
    trim_res = handle_trim_audit_log(
        SimpleNamespace(operation_type="trim_audit_log", payload={"keep_last": keep_audit})
    )
    snap_res = handle_snapshot_report(
        SimpleNamespace(operation_type="snapshot_report", payload={"title": snapshot_title})
    )

    return {
        "reset_stuck": reset_res,
        "trim_audit": trim_res,
        "snapshot": snap_res,
    }

def handle_approve_task(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    target_id = str(payload.get("task_id", "")).strip()
    if not target_id:
        raise ValueError("Не указан 'task_id' для одобрения")

    db_path = Path.cwd() / "data" / "partner.db"
    now_iso = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(db_path) as conn:
        cur = conn.execute(
            """
            UPDATE task_queue
            SET status = 'PENDING', updated_at = ?
            WHERE task_id = ?
              AND status = 'WAITING_APPROVAL'
            """,
            (now_iso, target_id),
        )
        conn.commit()
        approved_count = cur.rowcount

    return {
        "approved": approved_count > 0,
        "task_id": target_id,
        "new_status": "PENDING" if approved_count > 0 else None,
        "updated_at": now_iso,
    }


def handle_reject_task(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    target_id = str(payload.get("task_id", "")).strip()
    if not target_id:
        raise ValueError("Не указан 'task_id' для отклонения")

    db_path = Path.cwd() / "data" / "partner.db"
    now_iso = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(db_path) as conn:
        cur = conn.execute(
            """
            UPDATE task_queue
            SET status = 'CANCELLED', updated_at = ?
            WHERE task_id = ?
              AND status = 'WAITING_APPROVAL'
            """,
            (now_iso, target_id),
        )
        conn.commit()
        rejected_count = cur.rowcount

    return {
        "rejected": rejected_count > 0,
        "task_id": target_id,
        "new_status": "CANCELLED" if rejected_count > 0 else None,
        "updated_at": now_iso,
    }

def handle_reject_all_approvals(task: Any) -> Dict[str, Any]:
    db_path = Path.cwd() / "data" / "partner.db"
    now_iso = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(db_path) as conn:
        cur = conn.execute(
            """
            UPDATE task_queue
            SET status = 'CANCELLED', updated_at = ?
            WHERE status = 'WAITING_APPROVAL'
            """,
            (now_iso,),
        )
        conn.commit()
        rejected_count = cur.rowcount

    return {
        "rejected_count": rejected_count,
        "new_status": "CANCELLED",
        "updated_at": now_iso,
    }

def handle_status_digest(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    name = str(payload.get("name", "status_digest")).strip() or "status_digest"
    target_file = _safe_file_in_dir(_reports_dir(), name, "status_digest", ".txt")

    q_stats = handle_queue_stats(task)
    s_stats = handle_storage_stats(task)
    a_summary = handle_audit_summary(task)
    op_stats = handle_operations_stats(task)
    f_hist = handle_fail_history(
        SimpleNamespace(operation_type="fail_history", payload={"limit": 3})
    )

    lines = [
        "=== КРАТКАЯ СВОДКА СОСТОЯНИЯ ПАРТНЁРА ===",
        f"Время UTC: {datetime.now(timezone.utc).isoformat()}",
        f"Задач всего: {q_stats['total_tasks']} | По статусам: {q_stats['tasks_by_status']}",
        f"Уникальных операций: {op_stats['distinct_operations']}",
        f"Файлов в хранилище: {s_stats['total_files']} | Объём (байт): {s_stats['total_bytes']}",
        f"Событий аудита: {q_stats['audit_events']} | По решениям: {a_summary['by_decision']}",
        f"Последние сбои/отмены ({f_hist['count']}): {f_hist['failed_items']}",
    ]
    target_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "saved": True,
        "path": str(target_file),
        "bytes": target_file.stat().st_size,
    }

def handle_read_status_digest(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    target_file = _safe_file_in_dir(_reports_dir(), payload.get("name"), "status_digest", ".txt")
    if not target_file.exists():
        raise FileNotFoundError(f"Сводка не найдена: {target_file.name}")
    return {
        "name": target_file.name,
        "content": target_file.read_text(encoding="utf-8"),
    }

def handle_cleanup_reports(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    keep_last = int(payload.get("keep_last", 5))
    if keep_last < 0:
        raise ValueError("Параметр 'keep_last' не может быть отрицательным")

    reports_dir = _reports_dir()
    files = sorted(
        [p for p in reports_dir.iterdir() if p.is_file()],
        key=lambda p: p.stat().st_mtime,
    )
    to_delete = files[:-keep_last] if keep_last > 0 else files
    removed: List[str] = []

    for target in to_delete:
        if reports_dir not in target.resolve().parents:
            continue
        target.unlink()
        removed.append(target.name)

    return {
        "deleted_count": len(removed),
        "removed": removed,
        "keep_last": keep_last,
    }

def handle_cleanup_notes(task: Any) -> Dict[str, Any]:
    payload = getattr(task, "payload", None) or {}
    keep_last = int(payload.get("keep_last", 5))
    if keep_last < 0:
        raise ValueError("Параметр 'keep_last' не может быть отрицательным")

    notes_dir = _notes_dir()
    files = sorted(
        [p for p in notes_dir.iterdir() if p.is_file()],
        key=lambda p: p.stat().st_mtime,
    )
    to_delete = files[:-keep_last] if keep_last > 0 else files
    removed: List[str] = []

    for target in to_delete:
        if notes_dir not in target.resolve().parents:
            continue
        target.unlink()
        removed.append(target.name)

    return {
        "deleted_count": len(removed),
        "removed": removed,
        "keep_last": keep_last,
    }

def handle_clear_failed_tasks(task: Any) -> Dict[str, Any]:
    db_path = Path.cwd() / "data" / "partner.db"
    with sqlite3.connect(db_path) as conn:
        cur = conn.execute("DELETE FROM task_queue WHERE status = 'FAILED'")
        conn.commit()
        deleted_count = cur.rowcount

    return {"cleared_failed": deleted_count}


def build_handlers() -> Dict[str, Any]:
    return {
        "ping": handle_ping,
        "update_config": handle_update_config,
        "sys_info": handle_sys_info,
        "write_note": handle_write_note,
        "read_note": handle_read_note,
        "delete_note": handle_delete_note,
        "list_notes": handle_list_notes,
        "search_notes": handle_search_notes,
        "save_report": handle_save_report,
        "list_reports": handle_list_reports,
        "read_report": handle_read_report,
        "delete_report": handle_delete_report,
        "read_digest": handle_read_digest,
        "snapshot_report": handle_snapshot_report,
        "export_digest": handle_export_digest,
        "export_metrics": handle_export_metrics,
        "reset_stuck_tasks": handle_reset_stuck_tasks,
        "get_task_status": handle_get_task_status,
        "cancel_task": handle_cancel_task,
        "purge_cancelled_tasks": handle_purge_cancelled_tasks,
        "list_pending_approvals": handle_list_pending_approvals,
        "fail_history": handle_fail_history,
        "retry_failed_task": handle_retry_failed_task,
        "cleanup_old_tasks": handle_cleanup_old_tasks,
        "trim_audit_log": handle_trim_audit_log,
        "recent_audit": handle_recent_audit,
        "search_audit": handle_search_audit,
        "audit_summary": handle_audit_summary,
        "queue_stats": handle_queue_stats,
        "operations_stats": handle_operations_stats,
        "storage_stats": handle_storage_stats,
        "health_check": handle_health_check,
        "backup_data": handle_backup_data,
        "list_backups": handle_list_backups,
        "cleanup_backups": handle_cleanup_backups,
        "list_operations": handle_list_operations,
        "run_pipeline": handle_run_pipeline,
        "maintenance_cycle": handle_maintenance_cycle,
        "approve_task": handle_approve_task,
        "reject_task": handle_reject_task,
        "reject_all_approvals": handle_reject_all_approvals,
        "status_digest": handle_status_digest,
        "read_status_digest": handle_read_status_digest,
        "cleanup_reports": handle_cleanup_reports,
        "cleanup_notes": handle_cleanup_notes,
        "clear_failed_tasks": handle_clear_failed_tasks,
        "process_inbox": handle_process_inbox,
    }

def handle_reject_all_approvals(task: Any) -> Dict[str, Any]:
    db_path = Path.cwd() / "data" / "partner.db"
    now_iso = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(db_path) as conn:
        cur = conn.execute(
            """
            UPDATE task_queue
            SET status = 'CANCELLED', updated_at = ?
            WHERE status = 'WAITING_APPROVAL'
            """,
            (now_iso,),
        )
        conn.commit()
        rejected_count = cur.rowcount

    return {"rejected_all": rejected_count, "updated_at": now_iso}


def _inbox_dir() -> Path:
    inbox = (Path.cwd() / "data" / "inbox").resolve()
    inbox.mkdir(parents=True, exist_ok=True)
    return inbox


def _processed_dir() -> Path:
    processed = (Path.cwd() / "data" / "inbox" / "processed").resolve()
    processed.mkdir(parents=True, exist_ok=True)
    return processed


def handle_process_inbox(task: Any) -> Dict[str, Any]:
    """
    Находит новые .txt и .md файлы в data/inbox, формирует структурированную выжимку
    в data/reports и переносит исходный файл в data/inbox/processed.
    """
    inbox = _inbox_dir()
    processed = _processed_dir()
    reports_dir = _reports_dir()

    candidates = [
        p for p in sorted(inbox.iterdir())
        if p.is_file() and p.suffix.lower() in (".txt", ".md")
    ]

    if not candidates:
        return {"processed_count": 0, "files": [], "message": "Новых файлов в data/inbox нет"}

    handled: List[Dict[str, Any]] = []
    for src in candidates:
        raw_text = src.read_text(encoding="utf-8", errors="replace").strip()
        lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
        words = raw_text.split()

        # Берём первые содержательные строки как ключевые тезисы
        key_points = lines[:5]
        summary_doc = {
            "source_file": src.name,
            "processed_at": datetime.now(timezone.utc).isoformat(),
            "stats": {
                "lines": len(lines),
                "words": len(words),
                "chars": len(raw_text),
            },
            "key_points": key_points,
            "preview": raw_text[:500],
        }

        report_file = _safe_file_in_dir(
            reports_dir, f"inbox_{src.stem}", f"inbox_{src.stem}", ".json"
        )
        report_file.write_text(
            json.dumps(summary_doc, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        dest_file = processed / src.name
        if dest_file.exists():
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            dest_file = processed / f"{src.stem}_{stamp}{src.suffix}"
        shutil.move(str(src), str(dest_file))

        handled.append(
            {
                "source": src.name,
                "report": str(report_file),
                "moved_to": str(dest_file),
                "words": len(words),
            }
        )

    return {
        "processed_count": len(handled),
        "files": handled,
    }