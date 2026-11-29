import argparse
import json
from pathlib import Path
import sys

from core.task_queue import enqueue_task as queue_enqueue_task
from storage.database import ensure_initial_creator_workspace


def enqueue_task(
    operation_type: str,
    payload: dict,
    workspace_id: int = 1,
    is_mutating: int = 1,
    actor_id: int | None = None,
) -> str:
    db_path = Path("data/partner.db")
    if not db_path.exists():
        raise FileNotFoundError(
            "База data/partner.db ещё не создана. Сначала запусти агента хотя бы один раз."
        )

    ensure_initial_creator_workspace(db_path)
    rec = queue_enqueue_task(
        db_path,
        workspace_id=workspace_id,
        operation_type=operation_type,
        payload=payload,
        is_mutating=bool(is_mutating),
        actor_id=actor_id,
    )
    return rec.task_id


def main() -> None:
    parser = argparse.ArgumentParser(description="Постановка задачи в очередь агента ПАРТНЁР")
    parser.add_argument("operation", help="Название операции (например: write_note, export_digest, health_check)")
    parser.add_argument(
        "--payload",
        default="{}",
        help='JSON с параметрами задачи, например: \'{"name":"test","content":"привет"}\'',
    )
    parser.add_argument(
        "--workspace-id",
        type=int,
        default=1,
        help="ID рабочего пространства (по умолчанию 1)",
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

    task_id = enqueue_task(
        operation_type=args.operation,
        payload=payload,
        workspace_id=args.workspace_id,
    )
    print(f"[OK] Задача добавлена в очередь: id={task_id} | op={args.operation} | payload={payload}")


if __name__ == "__main__":
    main()