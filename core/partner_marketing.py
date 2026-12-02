from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import sqlite3
from typing import Any
from urllib.parse import urlparse
import uuid
import requests

from storage.database import get_connection, init_db, utc_now, write_audit_event

PRIORITY_DELIVERY_DAYS_RF = 5
STANDARD_DELIVERY_DAYS_RF = 14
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


def build_delivery_label_rf(delivery_days_rf: int) -> tuple[str, bool, bool]:
    """
    Возвращает (метка_доставки, приоритетная_доставка, доставка_более_14_дней).
    - <= 5 дней: высший приоритет;
    - 6..14 дней: стандартный срок по РФ;
    - > 14 дней: допускается в работу с обязательной меткой о доставке более 14 дней.
    """
    days = int(delivery_days_rf)
    if days <= 0:
        raise ValueError("Срок доставки по РФ должен быть положительным числом дней")

    if days <= PRIORITY_DELIVERY_DAYS_RF:
        return f"Приоритетная доставка по РФ (до {PRIORITY_DELIVERY_DAYS_RF} дн., срок {days} дн.)", True, False
    if days <= STANDARD_DELIVERY_DAYS_RF:
        return f"Доставка по РФ до 14 дней ({days} дн.)", False, False
    return f"ВНИМАНИЕ: доставка по РФ более 14 дней ({days} дн.)", False, True


def build_short_post_text(
    *,
    title: str,
    price_rub: str,
    delivery_label_rf: str,
    diff_summary: str,
    previous_publication_id: str | None = None,
    note_text: str = "",
) -> str:
    """Формирует короткий, подробный по сути текст поста без «поэм»."""
    parts = [f"{title} — {price_rub} RUB."]
    if previous_publication_id:
        parts.append(f"К прошлому посту #{previous_publication_id[:8]}.")
    parts.append(diff_summary.strip() or "Изменений по товару нет: условия прежние.")
    if delivery_label_rf and delivery_label_rf not in " ".join(parts):
        parts.append(f"{delivery_label_rf}.")
    if note_text.strip():
        parts.append(f"{note_text.strip()}.")
    return " ".join(p.replace("..", ".") for p in parts if p.strip())


def _build_change_summary(
    *,
    old_price_str: str | None,
    new_price_str: str,
    old_days: int | None,
    new_days: int,
    old_promo: str,
    new_promo: str,
    old_discount: str,
    new_discount: str,
    old_stock: str,
    new_stock: str,
    old_delivery_info: str,
    new_delivery_info: str,
    price_spike: bool,
    growth_pct: Decimal,
) -> tuple[str, bool]:
    if old_price_str is None:
        base = ["Начальные условия товара"]
        if new_promo:
            base.append(f"акция: {new_promo}")
        if new_discount:
            base.append(f"скидка: {new_discount}")
        if new_stock and new_stock != "в наличии":
            base.append(f"наличие: {new_stock}")
        if new_delivery_info:
            base.append(f"доставка: {new_delivery_info}")
        return "Изменения: " + ", ".join(base), False

    changes: list[str] = []
    if old_price_str != new_price_str:
        if price_spike:
            changes.append(
                f"цена выросла с {old_price_str} до {new_price_str} RUB (+{growth_pct}%, больше 15% — "
                f"продвижение остановлено, товар в архиве, ищем замену, сообщим если цена вернётся)"
            )
        else:
            changes.append(f"цена изменилась с {old_price_str} до {new_price_str} RUB")

    if old_promo != new_promo:
        if new_promo and not old_promo:
            changes.append(f"появилась акция: {new_promo}")
        elif old_promo and not new_promo:
            changes.append(f"акция закончилась (была: {old_promo})")
        else:
            changes.append(f"акция обновилась ({old_promo} -> {new_promo})")

    if old_discount != new_discount:
        if new_discount and not old_discount:
            changes.append(f"появилась скидка: {new_discount}")
        elif old_discount and not new_discount:
            changes.append(f"скидка закончилась (была: {old_discount})")
        else:
            changes.append(f"скидка изменилась ({old_discount} -> {new_discount})")

    if old_stock != new_stock:
        changes.append(f"наличие: было «{old_stock}», стало «{new_stock}»")

    if old_days != new_days or old_delivery_info != new_delivery_info:
        if old_days != new_days and old_days is not None:
            changes.append(f"срок доставки по РФ изменился с {old_days} до {new_days} дн.")
        if old_delivery_info != new_delivery_info and new_delivery_info:
            changes.append(f"доставка: {new_delivery_info}")

    if not changes:
        return "Изменений по товару нет: условия по сравнению с прошлым постом прежние", False
    return "Изменения: " + "; ".join(changes), True


def _ensure_offer_columns(conn: sqlite3.Connection) -> None:
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(partner_offers)").fetchall()}
    additions = [
        ("extended_delivery_rf", "INTEGER NOT NULL DEFAULT 0"),
        ("delivery_label_rf", "TEXT NOT NULL DEFAULT ''"),
        ("promotion_active", "INTEGER NOT NULL DEFAULT 1"),
        ("archive_reason", "TEXT"),
        ("promo_text", "TEXT NOT NULL DEFAULT ''"),
        ("discount_text", "TEXT NOT NULL DEFAULT ''"),
        ("stock_status", "TEXT NOT NULL DEFAULT 'в наличии'"),
        ("delivery_info", "TEXT NOT NULL DEFAULT ''"),
        ("last_diff_summary", "TEXT NOT NULL DEFAULT ''"),
        ("has_real_changes", "INTEGER NOT NULL DEFAULT 0"),
    ]
    for col_name, col_def in additions:
        if col_name not in cols:
            conn.execute(f"ALTER TABLE partner_offers ADD COLUMN {col_name} {col_def}")


def _ensure_publication_columns(conn: sqlite3.Connection) -> None:
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(partner_publications)").fetchall()}
    additions = [
        ("previous_publication_id", "TEXT"),
        ("delivery_label_rf", "TEXT NOT NULL DEFAULT ''"),
        ("diff_summary", "TEXT NOT NULL DEFAULT ''"),
        ("post_text", "TEXT NOT NULL DEFAULT ''"),
        ("note_text", "TEXT NOT NULL DEFAULT ''"),
    ]
    for col_name, col_def in additions:
        if col_name not in cols:
            conn.execute(f"ALTER TABLE partner_publications ADD COLUMN {col_name} {col_def}")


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
                extended_delivery_rf INTEGER NOT NULL DEFAULT 0,
                delivery_label_rf TEXT NOT NULL DEFAULT '',
                promotion_active INTEGER NOT NULL DEFAULT 1,
                archive_reason TEXT,
                promo_text TEXT NOT NULL DEFAULT '',
                discount_text TEXT NOT NULL DEFAULT '',
                stock_status TEXT NOT NULL DEFAULT 'в наличии',
                delivery_info TEXT NOT NULL DEFAULT '',
                last_diff_summary TEXT NOT NULL DEFAULT '',
                has_real_changes INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'ACTIVE',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS partner_publications (
                publication_id TEXT PRIMARY KEY,
                workspace_id INTEGER NOT NULL,
                offer_id TEXT NOT NULL,
                previous_publication_id TEXT,
                channel TEXT NOT NULL,
                external_url TEXT NOT NULL,
                published_price_rub TEXT NOT NULL,
                delivery_label_rf TEXT NOT NULL DEFAULT '',
                diff_summary TEXT NOT NULL DEFAULT '',
                post_text TEXT NOT NULL DEFAULT '',
                note_text TEXT NOT NULL DEFAULT '',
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
        _ensure_offer_columns(conn)
        _ensure_publication_columns(conn)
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
    promo_text: str | None = None,
    discount_text: str | None = None,
    stock_status: str | None = None,
    delivery_info: str | None = None,
    actor_id: int | None = None,
) -> dict[str, Any]:
    """
    Добавляет или обновляет товарное предложение и формирует краткую сводку изменений
    (цена, акция, скидка, доставка, сроки доставки, наличие).
    """
    init_marketing_tables(db_path)
    if str(currency or "RUB").strip().upper() != "RUB":
        raise ValueError("Разрешены только цены в рублях (RUB)")

    days = int(delivery_days_rf)
    delivery_label, priority, extended_delivery = build_delivery_label_rf(days)

    clean_title = str(title or "").strip()
    if not clean_title:
        raise ValueError("Название товара не может быть пустым")

    clean_url = _validate_official_url(official_url)
    new_price = _rub(price_rub)
    new_price_str = f"{new_price:.2f}"
    now = utc_now()

    price_spike = False
    growth_pct = Decimal("0.00")
    promotion_active = True
    offer_status = "ACTIVE"
    archive_reason: str | None = None
    has_real_changes = False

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
            ex_keys = set(existing.keys())
            old_price = _rub(existing["price_rub"])
            old_price_str = f"{old_price:.2f}"
            old_days = int(existing["delivery_days_rf"])
            old_promo = str(existing["promo_text"] or "").strip() if "promo_text" in ex_keys else ""
            old_discount = str(existing["discount_text"] or "").strip() if "discount_text" in ex_keys else ""
            old_stock = str(existing["stock_status"] or "в наличии").strip() if "stock_status" in ex_keys else "в наличии"
            old_deliv_info = str(existing["delivery_info"] or "").strip() if "delivery_info" in ex_keys else ""

            final_promo = old_promo if promo_text is None else str(promo_text).strip()
            final_discount = old_discount if discount_text is None else str(discount_text).strip()
            final_stock = old_stock if stock_status is None else (str(stock_status).strip() or "в наличии")
            final_deliv_info = old_deliv_info if delivery_info is None else str(delivery_info).strip()

            if new_price > old_price:
                growth_pct = ((new_price - old_price) / old_price * Decimal("100.00")).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                if growth_pct > PRICE_INCREASE_ALERT_PCT:
                    price_spike = True
                    promotion_active = False
                    offer_status = "ARCHIVED_INTERNAL"
                    archive_reason = (
                        f"Цена выросла на {growth_pct}% (>15%): продвижение остановлено, "
                        f"ищем замену, сообщим если цена вернётся"
                    )

            oid = str(existing["offer_id"])
            if not price_spike:
                offer_status = str(existing["status"] or "ACTIVE")
                promotion_active = bool(existing["promotion_active"]) if "promotion_active" in ex_keys else True
                archive_reason = existing["archive_reason"] if "archive_reason" in ex_keys else None

            diff_summary, has_real_changes = _build_change_summary(
                old_price_str=old_price_str,
                new_price_str=new_price_str,
                old_days=old_days,
                new_days=days,
                old_promo=old_promo,
                new_promo=final_promo,
                old_discount=old_discount,
                new_discount=final_discount,
                old_stock=old_stock,
                new_stock=final_stock,
                old_delivery_info=old_deliv_info,
                new_delivery_info=final_deliv_info,
                price_spike=price_spike,
                growth_pct=growth_pct,
            )

            conn.execute(
                """
                UPDATE partner_offers
                SET title = ?, official_url = ?, price_rub = ?, delivery_days_rf = ?,
                    priority_delivery = ?, extended_delivery_rf = ?, delivery_label_rf = ?,
                    promotion_active = ?, archive_reason = ?, promo_text = ?, discount_text = ?,
                    stock_status = ?, delivery_info = ?, last_diff_summary = ?,
                    has_real_changes = ?, status = ?, updated_at = ?
                WHERE offer_id = ?
                """,
                (
                    clean_title,
                    clean_url,
                    new_price_str,
                    days,
                    1 if priority else 0,
                    1 if extended_delivery else 0,
                    delivery_label,
                    1 if promotion_active else 0,
                    archive_reason,
                    final_promo,
                    final_discount,
                    final_stock,
                    final_deliv_info,
                    diff_summary,
                    1 if has_real_changes else 0,
                    offer_status,
                    now,
                    oid,
                ),
            )
        else:
            oid = offer_id or str(uuid.uuid4())
            final_promo = str(promo_text or "").strip()
            final_discount = str(discount_text or "").strip()
            final_stock = str(stock_status or "в наличии").strip() or "в наличии"
            final_deliv_info = str(delivery_info or "").strip()
            diff_summary, has_real_changes = _build_change_summary(
                old_price_str=None,
                new_price_str=new_price_str,
                old_days=None,
                new_days=days,
                old_promo="",
                new_promo=final_promo,
                old_discount="",
                new_discount=final_discount,
                old_stock="",
                new_stock=final_stock,
                old_delivery_info="",
                new_delivery_info=final_deliv_info,
                price_spike=False,
                growth_pct=Decimal("0.00"),
            )
            conn.execute(
                """
                INSERT INTO partner_offers (
                    offer_id, workspace_id, network_id, title, official_url,
                    currency, price_rub, delivery_days_rf, priority_delivery,
                    extended_delivery_rf, delivery_label_rf, promotion_active,
                    archive_reason, promo_text, discount_text, stock_status,
                    delivery_info, last_diff_summary, has_real_changes,
                    status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'RUB', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    oid,
                    int(workspace_id),
                    str(network_id),
                    clean_title,
                    clean_url,
                    new_price_str,
                    days,
                    1 if priority else 0,
                    1 if extended_delivery else 0,
                    delivery_label,
                    1 if promotion_active else 0,
                    archive_reason,
                    final_promo,
                    final_discount,
                    final_stock,
                    final_deliv_info,
                    diff_summary,
                    1 if has_real_changes else 0,
                    offer_status,
                    now,
                    now,
                ),
            )
        conn.commit()

    if extended_delivery:
        write_audit_event(
            db_path,
            event_type="partner_delivery_label",
            decision="EXTENDED_DELIVERY_OVER_14D",
            details={"offer_id": oid, "delivery_days_rf": days, "label": delivery_label},
            actor_id=actor_id,
            workspace_id=workspace_id,
            operation_type="upsert_partner_offer",
        )

    if price_spike:
        write_audit_event(
            db_path,
            event_type="partner_price_monitor",
            decision="PRICE_SPIKE_OVER_15PCT",
            details={
                "offer_id": oid,
                "growth_pct": str(growth_pct),
                "new_price_rub": new_price_str,
                "promotion_paused": True,
                "internal_status": offer_status,
                "replacement_search_triggered": True,
                "diff_summary": diff_summary,
            },
            actor_id=actor_id,
            workspace_id=workspace_id,
            operation_type="upsert_partner_offer",
        )

    return {
        "offer_id": oid,
        "title": clean_title,
        "official_url": clean_url,
        "currency": "RUB",
        "price_rub": new_price_str,
        "delivery_days_rf": days,
        "priority_delivery": priority,
        "extended_delivery_rf": extended_delivery,
        "delivery_label_rf": delivery_label,
        "promotion_active": promotion_active,
        "status": offer_status,
        "archive_reason": archive_reason,
        "price_increase_over_15pct": price_spike,
        "replacement_search_triggered": price_spike,
        "growth_pct": str(growth_pct),
        "promo_text": final_promo,
        "discount_text": final_discount,
        "stock_status": final_stock,
        "delivery_info": final_deliv_info,
        "has_real_changes": has_real_changes,
        "diff_summary": diff_summary,
    }


def publish_partner_offer(
    db_path: str | Path,
    *,
    workspace_id: int,
    offer_id: str,
    channel: str,
    external_url: str,
    previous_publication_id: str | None = None,
    diff_summary: str | None = None,
    note_text: str = "",
    actor_id: int | None = None,
) -> dict[str, Any]:
    """
    Публикует пост по товару без удаления прошлых постов.
    Если по товару уже был пост, автоматически связывает новый пост с последним постом
    и кратко фиксирует разницу (или отметку, что изменений нет).
    """
    init_marketing_tables(db_path)
    clean_ext = _validate_official_url(external_url)
    clean_ch = str(channel or "").strip() or "channel"
    clean_note = str(note_text or "").strip()

    with get_connection(db_path) as conn:
        offer = conn.execute(
            "SELECT * FROM partner_offers WHERE offer_id = ? AND workspace_id = ?",
            (str(offer_id), int(workspace_id)),
        ).fetchone()
        if offer is None:
            raise ValueError("Товарное предложение не найдено")

        prev_id = str(previous_publication_id).strip() if previous_publication_id else None
        if not prev_id:
            prev_row = conn.execute(
                """
                SELECT publication_id FROM partner_publications
                WHERE offer_id = ? AND workspace_id = ?
                ORDER BY created_at DESC, rowid DESC LIMIT 1
                """,
                (str(offer_id), int(workspace_id)),
            ).fetchone()
            if prev_row is not None:
                prev_id = str(prev_row["publication_id"])

        days = int(offer["delivery_days_rf"])
        delivery_label, _, extended_delivery = build_delivery_label_rf(days)
        offer_keys = set(offer.keys())
        offer_diff = str(offer["last_diff_summary"] or "").strip() if "last_diff_summary" in offer_keys else ""
        has_real = bool(offer["has_real_changes"]) if "has_real_changes" in offer_keys else False

        if diff_summary is not None and str(diff_summary).strip():
            final_diff = str(diff_summary).strip()
        elif prev_id and has_real and offer_diff:
            final_diff = offer_diff
        elif prev_id:
            final_diff = "Изменений по товару нет: условия по сравнению с прошлым постом прежние"
        else:
            final_diff = offer_diff or "Первый пост по товару"

        post_text = build_short_post_text(
            title=str(offer["title"]),
            price_rub=str(offer["price_rub"]),
            delivery_label_rf=delivery_label,
            diff_summary=final_diff,
            previous_publication_id=prev_id,
            note_text=clean_note,
        )

        pub_id = str(uuid.uuid4())
        now = utc_now()
        conn.execute(
            """
            INSERT INTO partner_publications (
                publication_id, workspace_id, offer_id, previous_publication_id,
                channel, external_url, published_price_rub, delivery_label_rf,
                diff_summary, post_text, note_text, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PUBLISHED', ?, ?)
            """,
            (
                pub_id,
                int(workspace_id),
                str(offer_id),
                prev_id,
                clean_ch,
                clean_ext,
                str(offer["price_rub"]),
                delivery_label,
                final_diff,
                post_text,
                clean_note,
                now,
                now,
            ),
        )
        conn.execute(
            "UPDATE partner_offers SET has_real_changes = 0, updated_at = ? WHERE offer_id = ?",
            (now, str(offer_id)),
        )
        conn.commit()

    write_audit_event(
        db_path,
        event_type="partner_publication",
        decision="PUBLISHED",
        details={
            "publication_id": pub_id,
            "offer_id": offer_id,
            "previous_publication_id": prev_id,
            "channel": clean_ch,
            "extended_delivery_rf": extended_delivery,
            "delivery_label_rf": delivery_label,
            "diff_summary": final_diff,
        },
        actor_id=actor_id,
        workspace_id=workspace_id,
        operation_type="publish_partner_offer",
    )
    return {
        "publication_id": pub_id,
        "offer_id": str(offer_id),
        "previous_publication_id": prev_id,
        "channel": clean_ch,
        "external_url": clean_ext,
        "published_price_rub": str(offer["price_rub"]),
        "extended_delivery_rf": extended_delivery,
        "delivery_label_rf": delivery_label,
        "diff_summary": final_diff,
        "post_text": post_text,
        "note_text": clean_note,
        "status": "PUBLISHED",
    }


def update_partner_publication(
    db_path: str | Path,
    *,
    workspace_id: int,
    publication_id: str,
    price_rub: Any | None = None,
    diff_summary: str | None = None,
    note_text: str | None = None,
    actor_id: int | None = None,
) -> dict[str, Any]:
    """
    Обновляет существующий пост без удаления или скрытия: фиксирует новое пояснение
    о цене, акции, скидке, доставке или росте цены >15%.
    """
    init_marketing_tables(db_path)
    now = utc_now()
    with get_connection(db_path) as conn:
        pub = conn.execute(
            "SELECT * FROM partner_publications WHERE publication_id = ? AND workspace_id = ?",
            (str(publication_id), int(workspace_id)),
        ).fetchone()
        if pub is None:
            raise ValueError("Публикация не найдена в рабочем пространстве")

        pub_keys = set(pub.keys())
        new_price_str = f"{_rub(price_rub):.2f}" if price_rub is not None else str(pub["published_price_rub"])
        old_diff = str(pub["diff_summary"] or "").strip() if "diff_summary" in pub_keys else ""
        final_diff = str(diff_summary).strip() if (diff_summary is not None and str(diff_summary).strip()) else old_diff

        old_note = str(pub["note_text"] or "").strip()
        add_note = str(note_text or "").strip()
        merged_note = old_note
        if add_note and add_note not in old_note:
            merged_note = f"{old_note} | {add_note}".strip(" |") if old_note else add_note

        offer = conn.execute(
            "SELECT title, delivery_days_rf, delivery_label_rf FROM partner_offers WHERE offer_id = ?",
            (str(pub["offer_id"]),),
        ).fetchone()
        title = str(offer["title"]) if offer is not None else "Товар"
        if offer is not None and str(offer["delivery_label_rf"] or "").strip():
            delivery_label = str(offer["delivery_label_rf"]).strip()
        elif offer is not None:
            delivery_label = build_delivery_label_rf(int(offer["delivery_days_rf"]))[0]
        elif "delivery_label_rf" in pub_keys:
            delivery_label = str(pub["delivery_label_rf"] or "").strip()
        else:
            delivery_label = ""
        prev_id = str(pub["previous_publication_id"] or "").strip() or None if "previous_publication_id" in pub_keys else None

        updated_post_text = build_short_post_text(
            title=title,
            price_rub=new_price_str,
            delivery_label_rf=delivery_label,
            diff_summary=final_diff,
            previous_publication_id=prev_id,
            note_text=merged_note,
        )

        conn.execute(
            """
            UPDATE partner_publications
            SET published_price_rub = ?, delivery_label_rf = ?, diff_summary = ?,
                post_text = ?, note_text = ?, status = 'PUBLISHED', updated_at = ?
            WHERE publication_id = ? AND workspace_id = ?
            """,
            (
                new_price_str,
                delivery_label,
                final_diff,
                updated_post_text,
                merged_note,
                now,
                str(publication_id),
                int(workspace_id),
            ),
        )
        conn.commit()

    write_audit_event(
        db_path,
        event_type="partner_publication_update",
        decision="UPDATED",
        details={
            "publication_id": str(publication_id),
            "published_price_rub": new_price_str,
            "delivery_label_rf": delivery_label,
            "diff_summary": final_diff,
            "note_text": merged_note,
        },
        actor_id=actor_id,
        workspace_id=workspace_id,
        operation_type="update_partner_publication",
    )
    return {
        "publication_id": str(publication_id),
        "published_price_rub": new_price_str,
        "delivery_label_rf": delivery_label,
        "diff_summary": final_diff,
        "post_text": updated_post_text,
        "note_text": merged_note,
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
            "SELECT price_rub, delivery_days_rf, priority_delivery, extended_delivery_rf FROM partner_offers WHERE workspace_id = ?",
            (int(workspace_id),),
        ).fetchall()
        pubs = conn.execute(
            "SELECT COUNT(*) FROM partner_publications WHERE workspace_id = ?",
            (int(workspace_id),),
        ).fetchone()[0]

    priority_cnt = sum(1 for r in offers if int(r["priority_delivery"] or 0) == 1)
    extended_cnt = sum(
        1
        for r in offers
        if int(r["extended_delivery_rf"] or 0) == 1 or int(r["delivery_days_rf"] or 0) > STANDARD_DELIVERY_DAYS_RF
    )
    total_rub = sum((_rub(r["price_rub"]) for r in offers), Decimal("0.00"))
    return {
        "workspace_id": int(workspace_id),
        "currency": "RUB",
        "networks_count": int(nets),
        "offers_count": len(offers),
        "priority_offers_count": priority_cnt,
        "extended_delivery_offers_count": extended_cnt,
        "publications_count": int(pubs),
        "catalog_total_rub": f"{total_rub:.2f}",
    }


def call_yandex_gpt_safe(
        *,
        prompt: str,
        api_key: str | None = None,
        folder_id: str | None = None,
        paid_mode_enabled: bool = False,
        tariff_approved: bool = False,
) -> dict[str, Any]:
    """
    Безопасный вызов Yandex GPT.
    Строго проверяет конфигурацию. Не имитирует успешный ответ (ТЗ п. 16.11).
    """
    from config import YANDEX_GPT_API_KEY, YANDEX_GPT_FOLDER_ID, YANDEX_GPT_PAID_ENABLED

    actual_api_key = (api_key or YANDEX_GPT_API_KEY or "").strip()
    actual_folder_id = (folder_id or YANDEX_GPT_FOLDER_ID or "").strip()
    is_paid_enabled = paid_mode_enabled or YANDEX_GPT_PAID_ENABLED

    if not actual_api_key or not actual_folder_id:
        return {"ok": False, "blocked": True, "implemented": True,
                "reason": "Отсутствуют YANDEX_GPT_API_KEY или YANDEX_GPT_FOLDER_ID в config.ini"}

    if not is_paid_enabled:
        return {"ok": False, "blocked": True, "implemented": True,
                "reason": "Платный режим Yandex GPT выключен в config.ini (paid_enabled=false)."}

    url = "https://llm.api.cloud.yandex.net/foundationModels/v1/completion"
    headers = {
        "Authorization": f"Api-Key {actual_api_key}",
        "x-folder-id": actual_folder_id,
        "Content-Type": "application/json"
    }
    payload = {
        "modelUri": f"gpt://{actual_folder_id}/yandexgpt/latest",
        "completionOptions": {
            "stream": False,
            "temperature": 0.3,
            "maxTokens": "500"
        },
        "messages": [
            {"role": "system",
             "text": "Ты помощник для создания коротких, честных текстов для партнёрского маркетинга. Не выдумывай факты."},
            {"role": "user", "text": prompt}
        ]
    }

    try:
        response = requests.post(url, headers=headers, json=payload, timeout=15)
        response.raise_for_status()
        data = response.json()

        text = data.get("result", {}).get("alternatives", [{}])[0].get("message", {}).get("text", "")
        if not text:
            return {"ok": False, "blocked": True, "implemented": True, "reason": "API вернул пустой ответ"}

        return {"ok": True, "blocked": False, "implemented": True, "text": text, "provider": "yandex_gpt"}

    except requests.exceptions.HTTPError as e:
        return {"ok": False, "blocked": True, "implemented": True,
                "reason": f"Ошибка API Яндекс GPT: {e.response.status_code}"}
    except requests.exceptions.RequestException as e:
        return {"ok": False, "blocked": True, "implemented": True, "reason": f"Сетевая ошибка: {str(e)}"}
    except Exception as e:
        return {"ok": False, "blocked": True, "implemented": True, "reason": f"Неизвестная ошибка: {str(e)}"}

    return {
        "ok": False,
        "blocked": True,
        "implemented": False,
        "provider": "yandex_gpt",
        "prompt_preview": str(prompt or "")[:120],
        "reason": "Сетевой клиент Яндекс GPT ещё не подключён (имитация ответа запрещена ТЗ)",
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