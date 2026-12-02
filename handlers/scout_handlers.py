# handlers/scout_handlers.py
from core.scout import PartnershipScout
from core.task_queue import TaskRecord
from typing import Dict, Any


def handle_run_scout_discovery(task: TaskRecord) -> Dict[str, Any]:
    ws_id = _get_workspace_id(task)  # Используем ту же утилиту
    scout = PartnershipScout(ws_id)

    # Запускаем поиск
    results = scout.discover_new_networks(keywords=["tech", "fashion"])

    return {
        "status": "SUCCESS",
        "message": f"Разведка завершена. Найдено {len(results)} новых потенциальных партнёров.",
        "count": len(results)
    }


def handle_list_discovered_networks(task: TaskRecord) -> Dict[str, Any]:
    ws_id = _get_workspace_id(task)
    scout = PartnershipScout(ws_id)

    networks = scout.list_discovered_networks()

    formatted_list = "\n".join([
        f"[{n['id']}] {n['network_title']} ({n['source_name']})\n"
        f"   URL: {n['official_url']}\n"
        f"   Выплаты: {n['commission_model']} | РФ: {n['rf_support_status']} | API: {'Да' if n['api_available'] else 'Нет'}"
        for n in networks
    ]) or "Список пуст. Запустите разведку командой 'найди партнёрок'."

    return {
        "status": "INFO",
        "summary": formatted_list,
        "data": networks
    }