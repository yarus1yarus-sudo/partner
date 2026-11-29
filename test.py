from config import DB_PATH
from core.task_queue import TaskRecord, enqueue_task
from core.task_runner import run_next_task, startup_recovery
from storage.database import ensure_initial_creator_workspace


def handle_ping(task: TaskRecord) -> dict:
    return {"pong": True, "payload": task.payload}


def handle_update_config(task: TaskRecord) -> dict:
    return {"updated": True, "payload": task.payload}


recovered = startup_recovery(DB_PATH)
print("Восстановлено при старте:", recovered)

ws_info = ensure_initial_creator_workspace(DB_PATH)
ws_id = ws_info[0] if isinstance(ws_info, tuple) else ws_info

task = enqueue_task(
    DB_PATH,
    workspace_id=ws_id,
    operation_type="ping",
    payload={"hello": "partner"},
    is_mutating=False,
    autonomy_mode="AUTOMATIC",
)
print("В очереди:", task.task_id, task.status)

while True:
    finished = run_next_task(
        DB_PATH,
        workspace_id=ws_id,
        handlers={
            "ping": handle_ping,
            "update_config": handle_update_config,
        },
        autonomy_mode="AUTOMATIC",
    )
    if finished is None:
        break
    print("Выполнена задача:", finished.task_id, finished.operation_type, finished.status, finished.result)