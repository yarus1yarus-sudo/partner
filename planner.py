# planner.py
import re
from typing import Any, Dict, List, Tuple


def _extract_quoted_or_after_keyword(text: str, keywords: List[str], default: str = "") -> str:
    """Извлекает текст из кавычек или после ключевого слова."""
    quoted = re.findall(r'["«](.+?)["»]', text)
    if quoted:
        return quoted[0].strip()

    lowered = text.lower()
    for kw in keywords:
        idx = lowered.find(kw)
        if idx != -1:
            tail = text[idx + len(kw):].strip(" :,-—")
            if tail:
                return tail.strip()
    return default


def _parse_number_from_text(text: str, patterns: List[str]) -> float | None:
    """Пытается найти число по шаблонам (например, '50000 руб', 'цена 50')."""
    low = text.lower()
    for pattern in patterns:
        match = re.search(pattern, low)
        if match:
            try:
                # Удаляем нецифровые символы кроме точки/запятой для дробных
                num_str = match.group(1).replace(',', '.').strip()
                return float(num_str)
            except ValueError:
                continue
    return None


def build_plan_from_goal(goal_text: str) -> Tuple[str, List[Dict[str, Any]]]:
    """
    Разбирает человеческую цель на цепочку конкретных операций для очереди агента.
    Возвращает (краткое_описание_плана, список_шагов).
    Каждый шаг: {"op": str, "payload": dict, "is_mutating": int}
    """
    raw = goal_text.strip()
    low = raw.lower()
    steps: List[Dict[str, Any]] = []
    summary_parts: List[str] = []

    if not raw:
        return "Пустая цель -> проверка состояния", [
            {"op": "health_check", "payload": {}, "is_mutating": 0}
        ]

    # --- 1. Регистрация партнерской сети ---
    # Ключевые слова: сеть, network, подключи, зарегистрируй
    if any(w in low for w in ("сеть", "network", "подключи сеть", "зарегистрируй сеть", "добавь сеть")):
        url_match = re.search(r'(https?://[^\s]+)', raw)
        url_val = url_match.group(1) if url_match else ""

        # Название берем из текста до URL или после слова "сеть"
        name_part = raw.split(url_val)[0].replace("сеть", "").replace("network", "").strip()
        # Убираем лишние слова типа "подключи", "зарегистрируй"
        for stop_word in ["подключи", "зарегистрируй", "добавь", "создай"]:
            name_part = name_part.replace(stop_word, "").strip()

        if not name_part:
            name_part = "Новая сеть"

        if not url_val:
            # Если нет ссылки, просим её явно или ставим заглушку (лучше ошибка в payload)
            pass

        steps.append({
            "op": "register_network",
            "payload": {"name": name_part, "official_url": url_val},
            "is_mutating": 1
        })
        summary_parts.append(f"регистрация сети '{name_part}'")

    # --- 2. Добавление товара ---
    # Ключевые слова: товар, продукт, item, добавь товар, найди товар (пока просто добавление)
    elif any(w in low for w in ("товар", "продукт", "item", "добавь товар", "сохрани товар")):

        # Парсим цену
        price_patterns = [r'(\d+(?:[\.,]\d+)?)\s*руб', r'цена\s+(\d+)', r'price\s+(\d+)']
        price_rub = _parse_number_from_text(raw, price_patterns) or 0

        # Парсим дни доставки
        days_patterns = [r'доставк(?:а|е)\s+(\d+)\s+дн', r'(\d+)\s+дн.*доставк', r'delivery\s+(\d+)']
        delivery_days = _parse_number_from_text(raw, days_patterns) or 30  # Дефолт 30 дней

        # Парсим ссылку
        url_match = re.search(r'(https?://[^\s]+)', raw)
        official_url = url_match.group(1) if url_match else ""

        # Название товара: все слова, кроме цифр, слов-маркеров и URL
        words = [w for w in raw.split() if len(w) > 2 and not any(c.isdigit() for c in w)]
        # Исключаем служебные слова
        exclude_words = {"товар", "продукт", "цена", "руб", "рублей", "доставка", "дней", "ссылка", "url", "http",
                         "https", "добавь", "сохрани"}
        title_words = [w for w in words if w.lower().strip(",.!?\"'«»") not in exclude_words]

        title_guess = " ".join(title_words[:5]) or "Товар без названия"

        payload = {
            "title": title_guess,
            "price_rub": float(price_rub),
            "delivery_days_rf": int(delivery_days),
            "official_url": official_url,
            # network_id пока пустой, обработчик возьмет первую доступную сеть пользователя
            "network_id": payload.get("network_id")
        }

        steps.append({
            "op": "add_product",
            "payload": payload,
            "is_mutating": 1
        })
        summary_parts.append(f"добавление товара '{title_guess}' (цена {price_rub}, доставка {int(delivery_days)} дн.)")

    # --- 3. Публикация поста ---
    # Ключевые слова: пост, публикация, опубликуй, напиши пост
    elif any(w in low for w in ("пост", "публикац", "опубликуй", "напиши пост", "сделай рекламу")):

        # Ищем ID товара в тексте (обычно UUID или короткая строка)
        # Для MVP будем искать последнее добавленное предложение через payload.offer_id
        # Но так как у нас нет прямой связи "найди товар X", мы предполагаем, что пользователь хочет опубликовать последний товар
        # Или передает offer_id явно

        offer_id_match = re.search(r'id\s+([a-f0-9\-]{36})', raw, re.IGNORECASE)
        offer_id = offer_id_match.group(1) if offer_id_match else None

        channel_match = re.search(r'канал\s+(\w+)', raw)
        channel = channel_match.group(1) if channel_match else "telegram_default"

        ext_url_match = re.search(r'ссылка\s+(https?://[^\s]+)', raw)
        external_url = ext_url_match.group(
            1) if ext_url_match else "https://t.me/test_channel/draft"  # Заглушка для теста

        payload = {
            "offer_id": offer_id,  # Может быть None, тогда обработчик упадет с ошибкой "не указан offer_id"
            "channel": channel,
            "external_url": external_url,
            "note_text": _extract_quoted_or_after_keyword(raw, ["комментарий", "примечание"], default="")
        }

        steps.append({
            "op": "create_marketing_post",  # Используем ключ, который есть в handlers/__init__.py
            "payload": payload,
            "is_mutating": 1
        })
        summary_parts.append(f"публикация поста для товара {offer_id[:8] if offer_id else '(ID не найден)'}")

    # --- Старые правила (диагностика, заметки и т.д.) ---

    # 0. Разбор входящих файлов (inbox)
    elif any(w in low for w in ("входящ", "inbox", "разбери файл", "обработай файл", "прочитай файл", "выжимк")):
        steps.append({"op": "process_inbox", "payload": {}, "is_mutating": 1})
        steps.append({"op": "list_reports", "payload": {}, "is_mutating": 0})
        summary_parts.append("разбор новых файлов из data/inbox и обновление списка отчётов")

    # 1. Диагностика / здоровье / статус / статистика
    elif any(w in low for w in ("здоров", "диагност", "провер", "статус", "состояни", "статисти", "очеред")):
        steps.append({"op": "health_check", "payload": {}, "is_mutating": 0})
        steps.append({"op": "queue_stats", "payload": {}, "is_mutating": 0})
        steps.append({"op": "storage_stats", "payload": {}, "is_mutating": 0})
        summary_parts.append("проверка здоровья системы, очереди и хранилища")

    # 2. Резервное копирование
    elif any(w in low for w in ("бэкпап", "резерв", "копи", "backup")):
        steps.append({"op": "backup_data", "payload": {}, "is_mutating": 1})
        steps.append({"op": "list_backups", "payload": {}, "is_mutating": 0})
        summary_parts.append("создание резервной копии и проверка списка бэкапов")

    # 3. Обслуживание / чистка / порядок
    elif any(w in low for w in ("порядок", "чист", "обслуж", "завис", "очист")):
        steps.append(
            {
                "op": "maintenance_cycle",
                "payload": {"keep_audit": 500, "snapshot_title": "auto_maintenance"},
                "is_mutating": 1,
            }
        )
        summary_parts.append("цикл обслуживания (сброс зависших задач, обрезка аудита, снимок)")

    # 4. Поиск по заметкам
    elif any(w in low for w in ("найд", "поиск", "ищи")) and any(w in low for w in ("заметк", "текст", "запис")):
        query = _extract_quoted_or_after_keyword(raw, ["про ", "по слову ", "найти ", "поиск "], default="")
        if not query:
            words = [w.strip(".,!?\"'«»") for w in raw.split() if len(w.strip(".,!?\"'«»")) > 3]
            query = words[-1] if words else ""
        steps.append({"op": "search_notes", "payload": {"query": query}, "is_mutating": 0})
        summary_parts.append(f"поиск по заметкам по запросу '{query}'")

    # 5. Создание заметки
    elif any(w in low for w in ("заметк", "запиш", "сохрани текст")):
        content = _extract_quoted_or_after_keyword(raw, ["заметку", "запиши", "текст"], default=raw)
        steps.append(
            {
                "op": "write_note",
                "payload": {"name": "agent_note", "content": content},
                "is_mutating": 1,
            }
        )
        summary_parts.append("сохранение новой заметки")

    # 6. Список заметок / отчётов
    elif any(w in low for w in ("список заметок", "все заметки", "покажи заметки")):
        steps.append({"op": "list_notes", "payload": {}, "is_mutating": 0})
        summary_parts.append("получение списка заметок")

    elif any(w in low for w in ("список отчетов", "список отчётов", "все отчеты", "все отчёты")):
        steps.append({"op": "list_reports", "payload": {}, "is_mutating": 0})
        summary_parts.append("получение списка отчётов")

    # 7. Дайджест / итоговый отчёт / сводка
    elif any(w in low for w in ("дайджест", "сводк", "итог", "отчет", "отчёт", "метри")):
        steps.append({"op": "export_digest", "payload": {"name": "agent_digest"}, "is_mutating": 1})
        steps.append({"op": "read_digest", "payload": {"name": "agent_digest"}, "is_mutating": 0})
        steps.append({"op": "export_metrics", "payload": {"title": "agent_metrics"}, "is_mutating": 1})
        summary_parts.append("сборка и чтение итогового дайджеста и метрик")

    # 8. Одобрение / проверка ожидающих задач
    elif any(w in low for w in ("одобр", "подтверд", "ожидающ")):
        steps.append({"op": "list_pending_approvals", "payload": {"limit": 20}, "is_mutating": 0})
        summary_parts.append("проверка задач, ожидающих одобрения")

    # 9. Отчет по каталогу товаров
    elif any(w in low for w in ("каталог", "товары всего", "сколько товаров", "find_products")):
        steps.append({"op": "find_products", "payload": {}, "is_mutating": 0})
        summary_parts.append("генерация отчета по каталогу товаров")

    # Если цель нестандартная и ни одно правило явно не сработало —
    # фиксируем её в заметке и собираем актуальную сводку состояния агента
    else:
        steps.append(
            {
                "op": "write_note",
                "payload": {"name": "goal_inbox", "content": f"Поставлена цель: {raw}"},
                "is_mutating": 1,
            }
        )
        steps.append({"op": "health_check", "payload": {}, "is_mutating": 0})
        steps.append({"op": "export_digest", "payload": {"name": "agent_digest"}, "is_mutating": 1})
        summary_parts.append("фиксация новой цели в памяти агента + диагностика и сводка")

    plan_description = "; ".join(summary_parts)
    return plan_description, steps