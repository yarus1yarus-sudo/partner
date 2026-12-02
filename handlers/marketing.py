import json
from typing import Dict, Any
from pathlib import Path

from storage.database import get_connection, write_audit_event, utc_now

from config import DB_PATH
from core.task_queue import TaskRecord
from core import partner_marketing as pm


def _get_workspace_id(task: TaskRecord) -> int:
    wid = task.workspace_id
    if isinstance(wid, tuple):
        return int(wid[0])
    return int(wid)


def handle_register_network(task: TaskRecord) -> Dict[str, Any]:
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
    Добавляет или ОБНОВЛЯЕТ товар в каталоге.
    Ищет существующий товар по official_url внутри workspace.
    """
    payload = task.payload or {}
    ws_id = _get_workspace_id(task)

    network_id = payload.get("network_id")
    if not network_id:
        from storage.database import get_connection
        conn = get_connection(DB_PATH)
        try:
            row = conn.execute("SELECT network_id FROM partner_networks WHERE workspace_id=? LIMIT 1",
                               (ws_id,)).fetchone()
            if row:
                network_id = row["network_id"]
            else:
                raise ValueError("Нет зарегистрированных сетей.")
        finally:
            conn.close()

    required_fields = ["title", "price_rub", "delivery_days_rf", "official_url"]
    missing = [f for f in required_fields if f not in payload]
    if missing:
        raise ValueError(f"Отсутствуют поля в payload: {missing}")

    # --- ПОИСК СУЩЕСТВУЮЩЕГО ТОВАРА ПО URL ---
    existing_offer_id = None
    from storage.database import get_connection
    conn = get_connection(DB_PATH)
    try:
        target_url = str(payload["official_url"]).strip()
        # Ищем точное совпадение URL в текущем рабочем пространстве
        row = conn.execute(
            "SELECT offer_id FROM partner_offers WHERE workspace_id = ? AND official_url = ?",
            (ws_id, target_url)
        ).fetchone()
        if row:
            existing_offer_id = row["offer_id"]
    except Exception as e:
        print(f"[ERROR] Ошибка поиска товара: {e}")
    finally:
        conn.close()

    # Вызываем upsert с передачей existing_offer_id (может быть None)
    result = pm.upsert_partner_offer(
        db_path=DB_PATH,
        workspace_id=ws_id,
        network_id=network_id,
        title=payload["title"],
        official_url=target_url,
        price_rub=payload["price_rub"],
        delivery_days_rf=int(payload["delivery_days_rf"]),
        promo_text=payload.get("promo_text"),
        discount_text=payload.get("discount_text"),
        stock_status=payload.get("stock_status"),
        delivery_info=payload.get("delivery_info"),
        actor_id=task.owner_id,
        offer_id=existing_offer_id
    )

    msg = f"Товар '{result['title']}' сохранен."
    if existing_offer_id:
        msg += " (Обновление)"
    else:
        msg += " (Новый)"

    if result.get("extended_delivery_rf"):
        msg += " ⚠️ Внимание: доставка более 14 дней."
    if result.get("price_increase_over_15pct"):
        msg += " 🛑 Продвижение остановлено: рост цены > 15%."

    return {
        "status": "SUCCESS",
        "offer_id": result["offer_id"],
        "is_update": bool(existing_offer_id),
        "details": result,
        "message": msg
    }


def handle_publish_post(task: TaskRecord) -> Dict[str, Any]:
    payload = task.payload or {}
    ws_id = _get_workspace_id(task)

    offer_id = payload.get("offer_id")
    channel = payload.get("channel", "unknown_channel")
    external_url = payload.get("external_url")
    note_text = payload.get("note_text", "")

    if not offer_id:
        raise ValueError("Не указан offer_id для публикации")
    if not external_url:
        raise ValueError("Не указан external_url")

    result = pm.publish_partner_offer(
        db_path=DB_PATH,
        workspace_id=ws_id,
        offer_id=offer_id,
        channel=channel,
        external_url=external_url,
        previous_publication_id=payload.get("previous_publication_id"),
        diff_summary=payload.get("diff_summary"),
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


def handle_restore_offer(task: TaskRecord) -> Dict[str, Any]:
    """
    Восстанавливает товар из внутреннего архива (ARCHIVED_INTERNAL) в активный статус (ACTIVE).
    """
    payload = task.payload or {}
    ws_id = _get_workspace_id(task)

    offer_id = payload.get("offer_id")
    if not offer_id:
        raise ValueError("Не указан offer_id для восстановления")

    conn = get_connection(DB_PATH)
    try:
        # Проверяем, что товар существует и принадлежит этому workspace
        row = conn.execute(
            "SELECT status, price_rub FROM partner_offers WHERE offer_id = ? AND workspace_id = ?",
            (offer_id, ws_id)
        ).fetchone()

        if row is None:
            raise ValueError(f"Товар {offer_id} не найден в рабочем пространстве {ws_id}")

        current_status = row["status"]
        if current_status != 'ARCHIVED_INTERNAL':
            return {
                "status": "INFO",
                "message": f"Товар {offer_id} уже имеет статус {current_status}. Восстановление не требуется.",
                "is_restored": False
            }

        # Меняем статус на ACTIVE и сбрасываем причину архивации
        now_str = utc_now()  # Используем глобально импортированную функцию

        conn.execute(
            """
            UPDATE partner_offers 
            SET status = 'ACTIVE', 
                promotion_active = 1, 
                archive_reason = NULL, 
                updated_at = ? 
            WHERE offer_id = ? AND workspace_id = ?
            """,
            (now_str, offer_id, ws_id)
        )
        conn.commit()

        # Пишем аудит
        write_audit_event(
            DB_PATH,
            event_type="partner_offer_restore",
            decision="RESTORED",
            details={"offer_id": offer_id, "previous_status": "ARCHIVED_INTERNAL"},
            actor_id=task.owner_id,
            workspace_id=ws_id,
            operation_type="restore_offer"
        )

        return {
            "status": "SUCCESS",
            "offer_id": offer_id,
            "message": f"Товар {offer_id} успешно восстановлен и снова доступен для продвижения.",
            "is_restored": True
        }
    finally:
        conn.close()