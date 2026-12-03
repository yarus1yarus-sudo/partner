from __future__ import annotations

import json
import re
from typing import Any, Dict, List

from config import YANDEX_GPT_API_KEY, YANDEX_GPT_FOLDER_ID


def fetch_gpt_hypothesis() -> List[Dict[str, Any]]:
    """
    Запрашивает у YandexGPT список известных партнёрских сетей РФ.
    Возвращает список словарей с полями name, domain, description.
    """
    if not YANDEX_GPT_API_KEY or not YANDEX_GPT_FOLDER_ID:
        return [{"error": "YandexGPT не настроен. Добавьте ключи в config.ini (раздел YANDEX_GPT)."}]

    prompt = (
        "Составь список из 10 известных партнёрских сетей (CPA-сетей), которые работают с вебмастерами в России. "
        "Для каждой сети укажи: 1. Точное официальное название. 2. Официальный домен (например, admitad.com). "
        "3. Краткое описание условий (модель оплаты). "
        "Отвечай СТРОГО в формате JSON массива объектов: [{\"name\": \"...\", \"domain\": \"...\", \"description\": \"...\"}]. "
        "Не выдумывай несуществующие сети. Если не знаешь точный домен, не указывай его."
    )

    try:
        from core.partner_marketing import call_yandex_gpt_safe
        result = call_yandex_gpt_safe(prompt=prompt)
    except Exception as e:
        return [{"error": f"Ошибка вызова YandexGPT: {e}"}]

    if not result.get("ok"):
        return [{"error": f"YandexGPT вернул ошибку: {result.get('reason')}"}]

    # === УМНЫЙ ПАРСИНГ ОТВЕТА ===
    text = result.get("text", "")
    if not text:
        return [{"error": "YandexGPT вернул пустой ответ."}]

    # 1. Убираем markdown-обёртку ``` ... ``` (с json или без)
    import re
    json_match = re.search(r'```(?:json)?\s*\n?(.*?)\n?```', text, re.DOTALL)
    if json_match:
        text = json_match.group(1).strip()
    else:
        # Если закрывающих ``` нет (ответ обрезан) — берём всё после открывающих ```
        open_match = re.search(r'```(?:json)?\s*\n?(.*)', text, re.DOTALL)
        if open_match:
            text = open_match.group(1).strip()

    # 2. Ищем JSON-массив между первым '[' и последним ']'
    start = text.find('[')
    end = text.rfind(']')
    if start != -1 and end != -1 and end > start:
        text = text[start:end + 1]
    elif start != -1:
        # '[' найден, но ']' нет (ответ обрезан) — берём всё до конца
        text = text[start:]

    # 3. Пытаемся распарсить
    try:
        networks = json.loads(text)
        if isinstance(networks, list):
            return networks
        return [{"error": "YandexGPT вернул не массив, а другой тип данных."}]
    except json.JSONDecodeError as e:
        # Если ответ обрезан — пробуем восстановить: добавляем закрывающие скобки
        try:
            fixed = text.rstrip().rstrip(',') + ']}'
            # Убираем лишние закрывающие скобки
            while fixed.count('}') > fixed.count('{'):
                fixed = fixed[:fixed.rfind('}')]
            while fixed.count(']') > fixed.count('['):
                fixed = fixed[:fixed.rfind(']')]
            fixed = fixed.rstrip().rstrip(',') + ']'
            networks = json.loads(fixed)
            if isinstance(networks, list):
                return networks
        except Exception:
            pass

        # Финальная попытка: извлечь только полные объекты из массива
        try:
            objects = re.findall(r'\{[^{}]+\}', text)
            networks = [json.loads(obj) for obj in objects if '"name"' in obj and '"domain"' in obj]
            if networks:
                return networks
        except Exception:
            pass

        return [{
                    "error": f"Не удалось распарсить ответ YandexGPT как JSON: {e}. Сырой ответ (первые 500 символов): {result.get('text', '')[:500]}"}]