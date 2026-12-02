# core/scout.py
from typing import List, Dict, Any
from datetime import datetime
from storage.database import get_connection
from config import DB_PATH


class PartnershipScout:
    """
    Модуль автономного поиска партнёрских сетей.
    Согласно Ч.7 и Ч.10 ТЗ.
    """

    def __init__(self, workspace_id: int):
        self.ws_id = workspace_id

    def discover_new_networks(self, keywords: List[str]) -> List[Dict[str, Any]]:
        """
        Имитация поиска. В реальной версии здесь будет обращение
        к агрегаторам или парсинг страниц 'Партнёрам'.

        Args:
            keywords: Список ключевых слов для поиска (напр. ['электроника', 'одежда'])

        Returns:
            Список найденных сетей с деталями.
        """
        # ЗАГЛУШКА ДЛЯ ДЕМОНСТРАЦИИ ЛОГИКИ
        # В реальном коде тут будет requests.get(...) к API Admitad/Epn/etc.
        mock_results = [
            {
                "source_name": "EPN Affiliate",
                "network_title": "AliExpress Partner Program",
                "official_url": "https://portals.aliexpress.com/",
                "commission_model": "CPA/CPC",
                "payout_currency": "RUB",
                "rf_support_status": "YES",
                "api_available": True,
                "research_date": datetime.now().isoformat()
            },
            {
                "source_name": "Ozon Partners",
                "network_title": "Ozon Affiliate Network",
                "official_url": "https://affiliates.ozon.ru/",
                "commission_model": "% from sale",
                "payout_currency": "RUB",
                "rf_support_status": "YES",
                "api_available": False,  # Требует ручной регистрации
                "research_date": datetime.now().isoformat()
            }
        ]

        # Сохраняем результаты в БД как 'DISCOVERED'
        saved_items = []
        with get_connection(DB_PATH) as conn:
            for item in mock_results:
                try:
                    conn.execute("""
                        INSERT OR IGNORE INTO discovered_networks 
                        (workspace_id, source_name, network_title, official_url, 
                         commission_model, payout_currency, rf_support_status, api_available, research_date, connection_status)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'DISCOVERED')
                    """, (
                        self.ws_id,
                        item['source_name'],
                        item['network_title'],
                        item['official_url'],
                        item['commission_model'],
                        item['payout_currency'],
                        item['rf_support_status'],
                        item['api_available'],
                        item['research_date']
                    ))
                    saved_items.append(item)
                except Exception as e:
                    print(f"[SCOUT ERROR] Failed to save discovery: {e}")

        return saved_items

    def list_discovered_networks(self) -> List[Dict[str, Any]]:
        """Возвращает список всех найденных, но ещё не подключенных сетей."""
        with get_connection(DB_PATH) as conn:
            rows = conn.execute("""
                SELECT id, network_title, official_url, source_name, 
                       commission_model, rf_support_status, api_available, connection_status
                FROM discovered_networks
                WHERE workspace_id = ? AND connection_status IN ('DISCOVERED', 'MANUAL_REQUIRED')
                ORDER BY research_date DESC
            """, (self.ws_id,)).fetchall()
            return [dict(r) for r in rows]