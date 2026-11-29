import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import sys
import uuid


def enqueue_task(operation_type: str, payload: dict, workspace_id: int = 1, is_mutating: int = 1) -> str:
    db_path = Path("data/partner.db")
    if not db_path.exists():
        raise FileNotFoundError("База data/partner.db ещё не создана. Сначала запусти агента хотя бы один раз.")

    task_id = str(uuid.uuid4())
    now_iso = datetime.now(timezone.utc).isoformat()
    payload_json = json.dumps(payload, ensure_ascii=False)

    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO task_queue (
                task_id, workspace_id, operation_type, status, is_mutating,
                idempotency_key, payload_json, result_json, error_message,
                created_at, updated_at
            ) VALUES (?, ?, ?, 'PENDING', ?, NULL, ?, NULL, NULL, ?, ?)
            """,
            (task_id, workspace_id, operation_type, is_mutating, payload_json, now_iso, now_iso),
        )
        conn.commit()

    return task_id


def main() -> None:
    parser = argparse.ArgumentParser(description="Постановка задачи в очередь агента ПАРТНЁР")
    parser.add_argument("operation", help="Название операции (например: write_note, export_digest, health_check)")
    parser.add_argument(
        "--payload",
        default="{}",
        help='JSON с параметрами задачи, например: \'{"name":"test","content":"привет"}\'',
    )
    args = parser.parse_args()

    try:
        payload = json.loads(args.payload)
    except json.JSONDecodeError as exc:
        print(f"[ОШИБКА] Некорректный JSON в --payload: {exc}", file=sys.stderr)
        sys.exit(1)

    if not isinstance(payload, dict):
        print("[ОШИБКА] --payload должен быть JSON-объектом {...}", file=sys.stderr)
        sys.exit(1)

    task_id = enqueue_task(operation_type=args.operation, payload=payload)
    print(f"[OK] Задача добавлена в очередь: id={task_id} | op={args.operation} | payload={payload}")


if __name__ == "__main__":
    main()