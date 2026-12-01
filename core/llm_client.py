# core/llm_client.py
from typing import List, Dict, Any, Tuple
import re
from datetime import datetime


class LLMPartnerClient:
    """
    Мок-клиент для симуляции работы YandexGPT.
    В будущем заменится на реальный HTTP-запрос к API Яндекса.
    """

    def generate_plan(self, user_goal: str) -> Tuple[str, List[Dict[str, Any]]]:
        """
        Разбивает человеческую цель на цепочку конкретных операций.

        Returns:
            (описание_плана, список_шагов)
            Каждый шаг: {"op": str, "payload": dict, "is_mutating": int}
        """
        low_text = user_goal.lower()
        steps = []
        summary_parts = []

        # Логика распознавания простых команд (эмуляция NLP)

        # 1. Проверка здоровья / статуса
        if any(w in low_text for w in ("статус", "здоровье", "проверка", "health")):
            steps.append({"op": "health_check", "payload": {}, "is_mutating": 0})
            summary_parts.append("проверка состояния системы")

        # 2. Публикация поста / маркетинг
        elif any(w in low_text for w in ("пост", "публикац", "товар", "продаж")):
            # Имитируем извлечение параметров товара из текста
            product_name = self._extract_product_name(low_text)
            price = self._extract_price(low_text)

            steps.append({
                "op": "create_marketing_post",
                "payload": {
                    "product_name": product_name or "Неизвестный товар",
                    "price_rub": price or 0,
                    "channel": "social_media"
                },
                "is_mutating": 1  # Требует одобрения/ресурсов
            })
            summary_parts.append(f"подготовка поста для '{product_name}'")

        # 3. Финансы / Баланс
        elif any(w in low_text for w in ("баланс", "деньги", "финанс", "rub")):
            steps.append({"op": "get_financial_balance", "payload": {}, "is_mutating": 0})
            summary_parts.append("запрос финансового баланса")

        # 4.通用 эхо (для теста)
        else:
            steps.append({
                "op": "echo",
                "payload": {"original_input": user_goal},
                "is_mutating": 0
            })
            summary_parts.append("повтор запроса (тестовый режим)")

        plan_description = "; ".join(summary_parts) if summary_parts else "Цель не распознана явно."
        return plan_description, steps

    def _extract_product_name(self, text: str) -> str:
        # Простой парсер: ищет слова после "товар", "продукт" или кавычек
        match = re.search(r'(?:товар|продукт|item)\s+["«]?([^"»\n]+)["»]?', text)
        if match:
            return match.group(1).strip()
        # Или берем первое существительное после глаголов действия
        words = text.split()
        for i, w in enumerate(words):
            if w in ("опубликуй", "сделай", "создай") and i + 1 < len(words):
                return words[i + 1].capitalize()
        return ""

    def _extract_price(self, text: str) -> float:
        # Ищем числа рядом с "руб", "₽", "цена"
        match = re.search(r'(\d+(?:\.\d+)?)\s*(?:руб|₽|цена)', text)
        if match:
            try:
                return float(match.group(1))
            except ValueError:
                pass
        return 0.0


# Глобальный экземпляр клиента (синглтон для простоты MVP)
llm_client = LLMPartnerClient()