from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List

from storage.database import get_connection, write_audit_event, utc_now
from core.scout.deduplicator import normalize_domain


def ensure_scout_tables(db_path: Path) -> None:
    """Создаёт таблицу discovered_networks, если её нет."""
    with get_connection(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS discovered_networks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER NOT NULL,
                network_title TEXT NOT NULL,
                official_domain TEXT NOT NULL UNIQUE,
                official_url TEXT,
                source_name TEXT NOT NULL DEFAULT 'manual',
                sources_list TEXT NOT NULL DEFAULT '[]',
                description TEXT,
                connection_status TEXT NOT NULL DEFAULT 'DISCOVERED',
                confidence_level TEXT NOT NULL DEFAULT 'hypothesis',
                research_date TEXT,
                created_at TEXT NOT NULL
            )
        """)
        conn.commit()


def get_existing_networks(db_path: Path, workspace_id: int) -> Dict[str, Dict]:
    """Возвращает словарь {домен: данные} существующих сетей."""
    ensure_scout_tables(db_path)
    with get_connection(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM discovered_networks WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchall()
    return {
        normalize_domain(row["official_url"] or row["official_domain"]): dict(row)
        for row in rows
    }


def run_scout_discovery(db_path: Path, workspace_id: int, actor_id: int = None) -> Dict[str, Any]:
    """
    Запускает разведку партнёрских сетей.
    Использует YandexGPT для генерации списка-гипотезы.
    Дедуплицирует по домену, не создаёт дубликаты.
    """
    ensure_scout_tables(db_path)
    existing = get_existing_networks(db_path, workspace_id)

    new_networks: List[str] = []
    updated_networks: List[str] = []
    errors: List[str] = []

    # 1. Получаем гипотезу от YandexGPT
    try:
        from core.scout.sources import fetch_gpt_hypothesis
        hypothesis = fetch_gpt_hypothesis()
    except Exception as e:
        return {"status": "FAILED", "message": f"Ошибка загрузки источников: {e}"}

    if not hypothesis:
        return {"status": "INFO", "message": "Список сетей пуст. Проверьте настройки YandexGPT в config.ini."}

    if "error" in hypothesis[0]:
        return {"status": "FAILED", "message": hypothesis[0]["error"]}

    now = utc_now()

    # 2. Обрабатываем каждую сеть
    for item in hypothesis:
        name = item.get("name", "Без названия")
        domain_raw = item.get("domain", "")
        desc = item.get("description", "")

        domain = normalize_domain(domain_raw)
        if not domain:
            continue

        confidence = "hypothesis"  # пока без проверки через поиск

        if domain in existing:
            # Сеть уже есть — не создаём дубликат
            db_record = existing[domain]
            if confidence == "verified" and db_record["confidence_level"] != "verified":
                with get_connection(db_path) as conn:
                    conn.execute(
                        "UPDATE discovered_networks SET confidence_level = ?, research_date = ? WHERE id = ?",
                        (confidence, now, db_record["id"]),
                    )
                    conn.commit()
                updated_networks.append(name)
        else:
            # Новая сеть — сохраняем
            url = f"https://{domain}"
            with get_connection(db_path) as conn:
                conn.execute(
                    """INSERT INTO discovered_networks 
                       (workspace_id, network_title, official_domain, official_url, 
                        source_name, sources_list, description, confidence_level, 
                        research_date, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (workspace_id, name, domain, url, "yandex_gpt",
                     '["yandex_gpt"]', desc, confidence, now, now),
                )
                conn.commit()
            new_networks.append(name)

    # 3. Запись в аудит
    write_audit_event(
        db_path,
        event_type="scout_discovery",
        decision="COMPLETED",
        details={
            "new_count": len(new_networks),
            "updated_count": len(updated_networks),
            "new_networks": new_networks,
        },
        workspace_id=workspace_id,
        actor_id=actor_id,
        operation_type="run_scout_discovery",
    )

    return {
        "status": "SUCCESS",
        "message": f"Разведка завершена. Найдено новых: {len(new_networks)}, Обновлено: {len(updated_networks)}.",
        "new_networks": new_networks,
        "updated_networks": updated_networks,
    }


def get_networks_for_suggestion(db_path: Path, workspace_id: int) -> List[Dict[str, Any]]:
    """Возвращает сети, которые можно предложить пользователю для подключения."""
    ensure_scout_tables(db_path)
    with get_connection(db_path) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """SELECT * FROM discovered_networks 
               WHERE workspace_id = ? 
               AND connection_status IN ('DISCOVERED', 'RESEARCHED')
               ORDER BY confidence_level DESC, research_date DESC""",
            (workspace_id,),
        ).fetchall()
    return [dict(r) for r in rows]