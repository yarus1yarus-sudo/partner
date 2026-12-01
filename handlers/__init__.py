# handlers/__init__.py
from typing import Callable, Dict, Any

# Системные
from handlers.system import handle_health_check, handle_queue_stats, handle_storage_stats

# Маркетинговые (используют core.partner_marketing)
from handlers.marketing import (
    handle_register_network,
    handle_add_product,
    handle_publish_post,
    handle_get_catalog_report
)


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
    }

    print(f"[HANDLERS] Загружено обработчиков: {len(registry)}")
    for name in sorted(registry.keys()):
        print(f"   - {name}")

    return registry