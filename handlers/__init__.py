# handlers/__init__.py
from typing import Dict, Callable, Any
from handlers.scout_handlers import handle_run_scout_discovery, handle_list_discovered_networks

# Системные
from handlers.system import handle_health_check, handle_queue_stats, handle_storage_stats

# Маркетинговые
from handlers.marketing import (
    handle_register_network,
    handle_add_product,
    handle_publish_post,
    handle_get_catalog_report,
    handle_restore_offer  # <--- Не забудь добавить этот импорт!
)

# Разведка партнёрских сетей
from handlers.scout_handlers import handle_run_scout_discovery, handle_list_discovered_networks


def build_handlers() -> Dict[str, Callable[..., Any]]:
    """
    Собирает реестр всех доступных обработчиков задач.
    """
    registry = {
        # --- Системные ---
        "health_check": handle_health_check,
        "queue_stats": handle_queue_stats,
        "storage_stats": handle_storage_stats,

        # --- Партнерские сети ---
        "register_network": handle_register_network,

        # --- Товары ---
        "add_product": handle_add_product,  # Добавление/обновление товара
        "find_products": handle_get_catalog_report,  # Пример отчета по каталогу

        # --- Публикации ---
        "create_marketing_post": handle_publish_post,  # Теперь этот ключ работает правильно!
        "publish_post": handle_publish_post,  # Алиас для удобства

        # --- Восстановление ---
        "restore_offer": handle_restore_offer,

        # --- Разведка сетей ---
        "run_scout_discovery": handle_run_scout_discovery,
        "list_discovered_networks": handle_list_discovered_networks,
    }

    print(f"[HANDLERS] Загружено обработчиков: {len(registry)}")
    for name in sorted(registry.keys()):
        print(f"   - {name}")

    return registry