# handlers/marketing.py
import json
from typing import Dict, Any
from pathlib import Path

from config import DB_PATH
from core.task_queue import TaskRecord
from core import partner_marketing as pm


def _get_workspace_id(task: TaskRecord) -> int:
    """Безопасное получение ID рабочего пространства из задачи."""
    wid = task.workspace_id
    if isinstance(wid, tuple):
        return int(wid[0])
    return int(wid)


def handle_register_network(task: TaskRecord) -> Dict[str, Any]:
    """
    Регистрирует новую партнерскую сеть.
    Payload: {"name": "...", "official_url": "..."}
    """
    payload = task.payload or {}
    ws_id = _get_workspace_id(task)

    name = payload.get("name")
    url = payload.get("official_url")

    if not name or not url:
        raise ValueError("Для регистрации сети нужны 'name' и 'official_url'")

    result = pm.register_partner_network(
        db_path=DB_PATH,
        workspace_id=ws_id,
        name=name,
        official_url=url,
        actor_id=task.owner_id
    )
    return {
        "status": "SUCCESS",
        "network_id": result["network_id"],
        "message": f"Сеть '{name}' успешно зарегистрирована."
    }


def handle_add_product(task: TaskRecord) -> Dict[str, Any]:
    """
    Добавляет или обновляет товар в каталоге.
    Использует логику upsert_partner_offer (с проверкой доставки >14дн и скачка цены >15%).

    Payload должен содержать:
    - network_id (или title+url для поиска/создания)
    - title
    - price_rub
    - delivery_days_rf
    - official_url
    """
    payload = task.payload or {}
    ws_id = _get_workspace_id(task)

    # Если network_id не передан, попробуем найти по названию сети в payload
    # Но лучше требовать network_id. Для MVP сделаем так: если есть network_name, регистрируем как новую сеть?
    # Нет, давайте требовать network_id или искать последнюю сеть пользователя.

    network_id = payload.get("network_id")
    if not network_id:
        # Временный костыль: берем первую сеть пользователя, если их несколько - ошибка
        from storage.database import get_connection
        conn = get_connection(DB_PATH)
        try:
            row = conn.execute("SELECT network_id FROM partner_networks WHERE workspace_id=? LIMIT 1",
                               (ws_id,)).fetchone()
            if row:
                network_id = row["network_id"]
            else:
                raise ValueError("Нет зарегистрированных сетей. Сначала выполните register_network.")
        finally:
            conn.close()

    required_fields = ["title", "price_rub", "delivery_days_rf", "official_url"]
    missing = [f for f in required_fields if f not in payload]
    if missing:
        raise ValueError(f"Отсутствуют поля в payload: {missing}")

    result = pm.upsert_partner_offer(
        db_path=DB_PATH,
        workspace_id=ws_id,
        network_id=network_id,
        title=payload["title"],
        official_url=payload["official_url"],
        price_rub=payload["price_rub"],
        delivery_days_rf=int(payload["delivery_days_rf"]),
        promo_text=payload.get("promo_text"),
        discount_text=payload.get("discount_text"),
        stock_status=payload.get("stock_status"),
        delivery_info=payload.get("delivery_info"),
        actor_id=task.owner_id
    )

    msg = f"Товар '{result['title']}' сохранен."
    if result.get("extended_delivery_rf"):
        msg += " ⚠️ Внимание: доставка более 14 дней (помечено)."
    if result.get("price_increase_over_15pct"):
        msg += " 🛑 Продвижение остановлено: рост цены > 15%."

    return {
        "status": "SUCCESS",
        "offer_id": result["offer_id"],
        "details": result,
        "message": msg
    }


def handle_publish_post(task: TaskRecord) -> Dict[str, Any]:
    """
    Публикует рекламный пост по товару.
    Автоматически связывает с предыдущими постами этого товара.

    Payload:
    - offer_id (ID товара из partner_offers)
    - channel (название площадки, например "telegram")
    - external_url (ссылка на созданный пост на площадке)
    - note_text (дополнительный комментарий)
    """
    payload = task.payload or {}
    ws_id = _get_workspace_id(task)

    offer_id = payload.get("offer_id")
    channel = payload.get("channel", "unknown_channel")
    external_url = payload.get("external_url")
    note_text = payload.get("note_text", "")

    if not offer_id:
        raise ValueError("Не указан offer_id для публикации")
    if not external_url:
        raise ValueError("Не указан external_url (ссылка на пост)")

    result = pm.publish_partner_offer(
        db_path=DB_PATH,
        workspace_id=ws_id,
        offer_id=offer_id,
        channel=channel,
        external_url=external_url,
        previous_publication_id=payload.get("previous_publication_id"),  # Можно передать вручную, иначе авто-подбор
        diff_summary=payload.get("diff_summary"),  # Можно передать готовый текст изменений
        note_text=note_text,
        actor_id=task.owner_id
    )

    return {
        "status": "SUCCESS",
        "publication_id": result["publication_id"],
        "post_text_preview": result["post_text"][:100] + "...",
        "linked_to_prev": bool(result["previous_publication_id"]),
        "message": f"Пост опубликован. ID: {result['publication_id']}"
    }


def handle_get_catalog_report(task: TaskRecord) -> Dict[str, Any]:
    """
    Возвращает сводку по каталогу товаров пользователя.
    """
    ws_id = _get_workspace_id(task)
    report = pm.generate_marketing_report(db_path=DB_PATH, workspace_id=ws_id)

    lines = [
        f"📊 Отчет по рабочему пространству #{ws_id}",
        f"Сети: {report['networks_count']}",
        f"Товары всего: {report['offers_count']}",
        f"Приоритетные (<5 дн): {report['priority_offers_count']}",
        f"Долгая доставка (>14 дн): {report['extended_delivery_offers_count']}",
        f"Опубликовано постов: {report['publications_count']}",
        f"Общая сумма каталога: {report['catalog_total_rub']} RUB"
    ]

    return {
        "status": "INFO",
        "summary": "\n".join(lines),
        "data": report
    }