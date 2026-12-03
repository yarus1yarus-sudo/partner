from core.scout.finder import run_scout_discovery, get_networks_for_suggestion
from core.task_queue import TaskRecord
from typing import Dict, Any
from config import DB_PATH


def _get_workspace_id(task: TaskRecord) -> int:
    wid = task.workspace_id
    if isinstance(wid, tuple):
        return int(wid[0])
    return int(wid)


def handle_run_scout_discovery(task: TaskRecord) -> Dict[str, Any]:
    ws_id = _get_workspace_id(task)
    result = run_scout_discovery(DB_PATH, ws_id, actor_id=task.owner_id)
    return result


def handle_list_discovered_networks(task: TaskRecord) -> Dict[str, Any]:
    ws_id = _get_workspace_id(task)
    networks = get_networks_for_suggestion(DB_PATH, ws_id)

    if not networks:
        return {"status": "INFO",
                "message": "Нет новых сетей для подключения. Все известные сети либо подключены, либо отклонены."}

    formatted_list = "\n".join([
        f"[{n['id']}] {n['network_title']} ({n['official_domain']})\n"
        f"   Статус: {n['connection_status']} | Достоверность: {n['confidence_level']}\n"
        f"   Описание: {n.get('description', 'Нет')}"
        for n in networks
    ])

    return {"status": "INFO", "summary": formatted_list, "data": networks}