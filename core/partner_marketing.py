from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import sqlite3
from typing import Any
from urllib.parse import urlparse
import uuid

from storage.database import get_connection, init_db, utc_now, write_audit_event

MAX_DELIVERY_DAYS_RF = 14
PRIORITY_DELIVERY_DAYS_RF = 5
PRICE_INCREASE_ALERT_PCT = Decimal("15.00")


def _rub(val: Any) -> Decimal:
    dec = Decimal(str(val))
    if dec.is_nan() or dec.is_infinite() or dec <= Decimal("0.00"):
        raise ValueError("Цена в рублях должна быть положительным числом")
    return dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _validate_official_url(url: str) -> str:
    clean = str(url or "").strip()
    parsed = urlparse(clean)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise ValueError("Требуется корректная официальная ссылка (http/https)")
    return clean


def init_marketing_tables(db_path: str | Path) -> None:
    init_db(db_path)
    with get_connection(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS partner_networks (
                network_id TEXT PRIMARY KEY,
                workspace_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                official_url TEXT NOT NULL,
                rf_supported INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS partner_offers (
                offer_id TEXT PRIMARY KEY,
                workspace_id INTEGER NOT NULL,
                network_id TEXT NOT NULL,
                title TEXT NOT NULL,
                official_url TEXT NOT NULL,
                currency TEXT NOT NULL DEFAULT 'RUB',
                price_rub TEXT NOT NULL,
                delivery_days_rf INTEGER NOT NULL,
                priority_delivery INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'ACTIVE',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS partner_publications (
                publication_id TEXT PRIMARY KEY,
                workspace_id INTEGER NOT NULL,
                offer_id TEXT NOT NULL,
                channel TEXT NOT NULL,
                external_url TEXT NOT NULL,
                published_price_rub TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'PUBLISHED',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS agent_modules (
                module_name TEXT NOT NULL,
                workspace_id INTEGER NOT NULL,
                version TEXT NOT NULL DEFAULT '1.0.0',
                enabled INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (workspace_id, module_name)
            );
            """
        )
        conn.commit()


def register_partner_network(
    db_path: str | Path,
    *,
    workspace_id: int,
    name: str,
    official_url: str,
    rf_supported: bool = True,
    actor_id: int | None = None,
) -> dict[str, Any]:
    init_marketing_tables(db_path)
    if not rf_supported:
        raise ValueError("Поддерживаются только партнёрские сети с работой по РФ")
    clean_name = str(name or "").strip()
    if not clean_name:
        raise ValueError("Название партнёрской сети не может быть пустым")
    clean_url = _validate_official_url(official_url)
    net_id = str(uuid.uuid4())
    now = utc_now()

    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO partner_networks (network_id, workspace_id, name, official_url, rf_supported, created_at)
            VALUES (?, ?, ?, ?, 1, ?)
            """,
            (net_id, int(workspace_id), clean_name, clean_url, now),
        )
        conn.commit()

    write_audit_event(
        db_path,
        event_type="partner_network",
        decision="REGISTERED",
        details={"network_id": net_id, "name": clean_name, "official_url": clean_url},
        actor_id=actor_id,
        workspace_id=workspace_id,
        operation_type="register_partner_network",
    )
    return {"network_id": net_id, "name": clean_name, "official_url": clean_url, "rf_supported": True}


def upsert_partner_offer(
    db_path: str | Path,
    *,
    workspace_id: int,
    network_id: str,
    title: str,
    official_url: str,
    price_rub: Any,
    delivery_days_rf: int,
    currency: str = "RUB",
    offer_id: str | None = None,
    actor_id: int | None = None,
) -> dict[str, Any]:
    """
    Добавляет или обновляет товарное предложение:
    - только валюта RUB;
    - доставка по РФ строго до 14 дней (до 5 дней помечается как приоритетная);
    - при росте цены более чем на 15% фиксирует сигнал о значительном росте цены.
    """
    init_marketing_tables(db_path)
    if str(currency or "RUB").strip().upper() != "RUB":
        raise ValueError("Разрешены только цены в рублях (RUB)")

    days = int(delivery_days_rf)
    if days <= 0 or days > MAX_DELIVERY_DAYS_RF:
        raise ValueError(f"Срок доставки по РФ должен быть от 1 до {MAX_DELIVERY_DAYS_RF} дней")

    clean_title = str(title or "").strip()
    if not clean_title:
        raise ValueError("Название товара не может быть пустым")

    clean_url = _validate_official_url(official_url)
    new_price = _rub(price_rub)
    priority = days <= PRIORITY_DELIVERY_DAYS_RF
    now = utc_now()

    price_spike = False
    growth_pct = Decimal("0.00")

    with get_connection(db_path) as conn:
        net = conn.execute(
            "SELECT network_id FROM partner_networks WHERE network_id = ? AND workspace_id = ?",
            (str(network_id), int(workspace_id)),
        ).fetchone()
        if net is None:
            raise ValueError("Партнёрская сеть не найдена в рабочем пространстве")

        existing = None
        if offer_id:
            existing = conn.execute(
                "SELECT * FROM partner_offers WHERE offer_id = ? AND workspace_id = ?",
                (str(offer_id), int(workspace_id)),
            ).fetchone()

        if existing is not None:
            old_price = _rub(existing["price_rub"])
            if new_price > old_price:
                growth_pct = ((new_price - old_price) / old_price * Decimal("100.00")).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                if growth_pct > PRICE_INCREASE_ALERT_PCT:
                    price_spike = True

            oid = str(existing["offer_id"])
            conn.execute(
                """
                UPDATE partner_offers
                SET title = ?, official_url = ?, price_rub = ?, delivery_days_rf = ?,
                    priority_delivery = ?, updated_at = ?
                WHERE offer_id = ?
                """,
                (clean_title, clean_url, f"{new_price:.2f}", days, 1 if priority else 0, now, oid),
            )
        else:
            oid = offer_id or str(uuid.uuid4())
            conn.execute(
                """
                INSERT INTO partner_offers (
                    offer_id, workspace_id, network_id, title, official_url,
                    currency, price_rub, delivery_days_rf, priority_delivery,
                    status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'RUB', ?, ?, ?, 'ACTIVE', ?, ?)
                """,
                (oid, int(workspace_id), str(network_id), clean_title, clean_url, f"{new_price:.2f}", days, 1 if priority else 0, now, now),
            )
        conn.commit()

    if price_spike:
        write_audit_event(
            db_path,
            event_type="partner_price_monitor",
            decision="PRICE_SPIKE_OVER_15PCT",
            details={"offer_id": oid, "growth_pct": str(growth_pct), "new_price_rub": f"{new_price:.2f}"},
            actor_id=actor_id,
            workspace_id=workspace_id,
            operation_type="upsert_partner_offer",
        )

    return {
        "offer_id": oid,
        "title": clean_title,
        "official_url": clean_url,
        "currency": "RUB",
        "price_rub": f"{new_price:.2f}",
        "delivery_days_rf": days,
        "priority_delivery": priority,
        "price_increase_over_15pct": price_spike,
        "growth_pct": str(growth_pct),
    }


def publish_partner_offer(
    db_path: str | Path,
    *,
    workspace_id: int,
    offer_id: str,
    channel: str,
    external_url: str,
    actor_id: int | None = None,
) -> dict[str, Any]:
    init_marketing_tables(db_path)
    clean_ext = _validate_official_url(external_url)
    clean_ch = str(channel or "").strip() or "channel"
    with get_connection(db_path) as conn:
        offer = conn.execute(
            "SELECT * FROM partner_offers WHERE offer_id = ? AND workspace_id = ?",
            (str(offer_id), int(workspace_id)),
        ).fetchone()
        if offer is None:
            raise ValueError("Товарное предложение не найдено")

        pub_id = str(uuid.uuid4())
        now = utc_now()
        conn.execute(
            """
            INSERT INTO partner_publications (
                publication_id, workspace_id, offer_id, channel, external_url,
                published_price_rub, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'PUBLISHED', ?, ?)
            """,
            (pub_id, int(workspace_id), str(offer_id), clean_ch, clean_ext, offer["price_rub"], now, now),
        )
        conn.commit()

    write_audit_event(
        db_path,
        event_type="partner_publication",
        decision="PUBLISHED",
        details={"publication_id": pub_id, "offer_id": offer_id, "channel": clean_ch},
        actor_id=actor_id,
        workspace_id=workspace_id,
        operation_type="publish_partner_offer",
    )
    return {
        "publication_id": pub_id,
        "offer_id": str(offer_id),
        "channel": clean_ch,
        "external_url": clean_ext,
        "published_price_rub": str(offer["price_rub"]),
        "status": "PUBLISHED",
    }


def mutate_external_publication(
    db_path: str | Path,
    *,
    workspace_id: int,
    publication_id: str,
    action: str,
    actor_id: int | None = None,
) -> tuple[bool, str]:
    """
    Жёстко запрещает удаление, скрытие или архивирование внешних публикаций.
    """
    init_marketing_tables(db_path)
    act = str(action or "").strip().lower()
    if act in ("delete", "remove", "hide", "unpublish", "archive", "archived", "hidden", "deleted"):
        msg = f"Запрещено политикой безопасности: действие '{act}' над внешней публикацией блокируется"
        write_audit_event(
            db_path,
            event_type="partner_publication_guard",
            decision="DENY",
            details={"publication_id": publication_id, "requested_action": act, "reason": msg},
            actor_id=actor_id,
            workspace_id=workspace_id,
            operation_type="mutate_external_publication",
        )
        return False, msg

    return False, f"Неподдерживаемое действие над внешней публикацией: '{act}'"


def generate_marketing_report(db_path: str | Path, *, workspace_id: int) -> dict[str, Any]:
    init_marketing_tables(db_path)
    with get_connection(db_path) as conn:
        nets = conn.execute(
            "SELECT COUNT(*) FROM partner_networks WHERE workspace_id = ?",
            (int(workspace_id),),
        ).fetchone()[0]
        offers = conn.execute(
            "SELECT price_rub, delivery_days_rf, priority_delivery FROM partner_offers WHERE workspace_id = ?",
            (int(workspace_id),),
        ).fetchall()
        pubs = conn.execute(
            "SELECT COUNT(*) FROM partner_publications WHERE workspace_id = ?",
            (int(workspace_id),),
        ).fetchone()[0]

    priority_cnt = sum(1 for r in offers if int(r["priority_delivery"] or 0) == 1)
    total_rub = sum((_rub(r["price_rub"]) for r in offers), Decimal("0.00"))
    return {
        "workspace_id": int(workspace_id),
        "currency": "RUB",
        "networks_count": int(nets),
        "offers_count": len(offers),
        "priority_offers_count": priority_cnt,
        "publications_count": int(pubs),
        "catalog_total_rub": f"{total_rub:.2f}",
    }


def call_yandex_gpt_safe(
    *,
    prompt: str,
    api_key: str | None,
    folder_id: str | None,
    paid_mode_enabled: bool,
    tariff_approved: bool = False,
) -> dict[str, Any]:
    """
    Безопасный вызов Яндекс GPT: блокируется, если нет ключей, не включён платный режим
    или не подтверждён тариф.
    """
    if not str(api_key or "").strip() or not str(folder_id or "").strip():
        return {"ok": False, "blocked": True, "reason": "Отсутствуют ключи или folder_id Яндекс GPT"}
    if not paid_mode_enabled:
        return {"ok": False, "blocked": True, "reason": "Платный режим выключен"}
    if not tariff_approved:
        return {"ok": False, "blocked": True, "reason": "Тариф Яндекс GPT не подтверждён"}

    return {
        "ok": True,
        "blocked": False,
        "provider": "yandex_gpt",
        "prompt_preview": str(prompt or "")[:120],
    }


def register_module(
    db_path: str | Path,
    *,
    workspace_id: int,
    module_name: str,
    version: str = "1.0.0",
    enabled: bool = True,
    actor_id: int | None = None,
) -> dict[str, Any]:
    init_marketing_tables(db_path)
    clean_name = str(module_name or "").strip()
    if not clean_name:
        raise ValueError("Имя модуля не может быть пустым")
    now = utc_now()
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO agent_modules (module_name, workspace_id, version, enabled, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(workspace_id, module_name) DO UPDATE SET
                version = excluded.version,
                enabled = excluded.enabled,
                updated_at = excluded.updated_at
            """,
            (clean_name, int(workspace_id), str(version), 1 if enabled else 0, now),
        )
        conn.commit()

    write_audit_event(
        db_path,
        event_type="module_registry",
        decision="ENABLED" if enabled else "DISABLED",
        details={"module_name": clean_name, "version": version, "enabled": enabled},
        actor_id=actor_id,
        workspace_id=workspace_id,
        operation_type="register_module",
    )
    return {"module_name": clean_name, "version": version, "enabled": bool(enabled)}


def is_module_enabled(db_path: str | Path, *, workspace_id: int, module_name: str) -> bool:
    init_marketing_tables(db_path)
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT enabled FROM agent_modules WHERE workspace_id = ? AND module_name = ?",
            (int(workspace_id), str(module_name).strip()),
        ).fetchone()
    return bool(row["enabled"]) if row is not None else False