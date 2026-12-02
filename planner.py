import re
from typing import Any, Dict, List, Tuple


def _extract_quoted_or_after_keyword(text: str, keywords: List[str], default: str = "") -> str:
    # Ищем текст в кавычках "..." или «...»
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
    low = text.lower()
    for pattern in patterns:
        match = re.search(pattern, low)
        if match:
            try:
                num_str = match.group(1).replace(',', '.').strip()
                return float(num_str)
            except ValueError:
                continue
    return None


def build_plan_from_goal(goal_text: str) -> Tuple[str, List[Dict[str, Any]]]:
    raw = goal_text.strip()
    low = raw.lower()
    steps: List[Dict[str, Any]] = []
    summary_parts: List[str] = []

    # Поиск партнёрок
    if any(w in low for w in ("найди партнёрок", "поиска сетей", "разведка", "discover networks", "сканируй рынок")):
        steps.append({
            "op": "run_scout_discovery",
            "payload": {"keywords": ["general"]},  # Можно передать конкретные категории
            "is_mutating": 1
        })
        summary_parts.append("автономный поиск новых партнёрских сетей")

    # Показать найденные сети
    elif any(w in low for w in ("покажи найденные", "список разведанных", "what did you find")):
        steps.append({
            "op": "list_discovered_networks",
            "payload": {},
            "is_mutating": 0
        })
        summary_parts.append("вывод списка найденных сетей")

    # ... остальные правила ...

    if not raw:
        return "Пустая цель -> проверка состояния", [{"op": "health_check", "payload": {}, "is_mutating": 0}]

    # 1. Регистрация партнерской сети
    if any(w in low for w in ("сеть", "network", "подключи сеть", "зарегистрируй сеть", "добавь сеть")):
        url_match = re.search(r'(https?://[^\s]+)', raw)
        url_val = url_match.group(1) if url_match else ""

        name_part = raw.split(url_val)[0].replace("сеть", "").replace("network", "").strip()
        for stop_word in ["подключи", "зарегистрируй", "добавь", "создай"]:
            name_part = name_part.replace(stop_word, "").strip()

        if not name_part:
            name_part = "Новая сеть"

        steps.append({
            "op": "register_network",
            "payload": {"name": name_part, "official_url": url_val},
            "is_mutating": 1
        })
        summary_parts.append(f"регистрация сети '{name_part}'")

    # 2. ВОССТАНОВЛЕНИЕ ТОВАРА (Перед добавлением!)
    elif any(w in low for w in ("верни товар", "восстанови", "разблокируй", "активируй товар", "верни id")):
        offer_id_match = re.search(r'id\s+([a-f0-9\-]{36})', raw, re.IGNORECASE)
        offer_id = offer_id_match.group(1) if offer_id_match else None

        if not offer_id:
            steps.append({"op": "health_check", "payload": {}, "is_mutating": 0})
            summary_parts.append("ошибка: не указан ID товара для восстановления")
        else:
            steps.append({
                "op": "restore_offer",
                "payload": {"offer_id": offer_id},
                "is_mutating": 1
            })
            summary_parts.append(f"восстановление товара {offer_id[:8]}...")

    # 3. Добавление или обновление товара
    elif any(w in low for w in
             ("товар", "продукт", "item", "добавь товар", "сохрани товар", "обнови товар", "измени цену",
              "новая цена")) and not any(
            w in low for w in ("пост", "публикац", "опубликуй", "напиши", "сделай рекламу")):
        price_patterns = [r'(\d+(?:[.,]\d+)?)\s*руб', r'цена\s+(\d+)', r'price\s+(\d+)']
        price_rub = _parse_number_from_text(raw, price_patterns) or 0

        days_patterns = [r'доставк(?:а|е)\s+(\d+)\s+дн', r'(\d+)\s+дн.*доставк', r'delivery\s+(\d+)']
        delivery_days = _parse_number_from_text(raw, days_patterns) or 30

        # ИСПРАВЛЕНО: берет всю ссылку, игнорируя только запятые, двоеточия и кавычки в конце
        url_match = re.search(r'(https?://[^\s,;:"]+)', raw)
        official_url = url_match.group(1) if url_match else ""

        words = [w for w in raw.split() if len(w) > 2 and not any(c.isdigit() for c in w)]
        exclude_words = {"товар", "продукт", "цена", "руб", "рублей", "доставка", "дней", "ссылка", "url", "http",
                         "https", "добавь", "сохрани", "обнови", "измени", "новая"}
        title_words = [w for w in words if w.lower().strip(",.!?'«»") not in exclude_words]
        title_guess = " ".join(title_words[:5]) or "Товар без названия"

        payload = {
            "title": title_guess,
            "price_rub": float(price_rub),
            "delivery_days_rf": int(delivery_days),
            "official_url": official_url,
        }

        steps.append({
            "op": "add_product",
            "payload": payload,
            "is_mutating": 1
        })
        summary_parts.append(
            f"добавление/обновление товара '{title_guess}' (цена {price_rub}, доставка {int(delivery_days)} дн.)")

    # 4. Публикация поста
    elif any(w in low for w in ("пост", "публикац", "опубликуй", "напиши пост", "сделай рекламу")):
        offer_id_match = re.search(r'id\s+([a-f0-9\-]{36})', raw, re.IGNORECASE)
        offer_id = offer_id_match.group(1) if offer_id_match else None

        channel_match = re.search(r'канал\s+(\w+)', raw)
        channel = channel_match.group(1) if channel_match else "telegram_default"

        ext_url_match = re.search(r'ссылка\s+(https?://[^\s]+)', raw)
        external_url = ext_url_match.group(1) if ext_url_match else "https://t.me/test_channel/draft"

        payload = {
            "offer_id": offer_id,
            "channel": channel,
            "external_url": external_url,
            "note_text": _extract_quoted_or_after_keyword(raw, ["комментарий", "примечание"], default="")
        }

        steps.append({
            "op": "create_marketing_post",
            "payload": payload,
            "is_mutating": 1
        })
        summary_parts.append(f"публикация поста для товара {offer_id[:8] if offer_id else '(ID не найден)'}")

    # Старые правила...
    elif any(w in low for w in ("входящ", "inbox", "разбери файл", "обработай файл", "прочитай файл", "выжимк")):
        steps.append({"op": "process_inbox", "payload": {}, "is_mutating": 1})
        steps.append({"op": "list_reports", "payload": {}, "is_mutating": 0})
        summary_parts.append("разбор новых файлов из data/inbox и обновление списка отчётов")

    elif any(w in low for w in ("здоров", "диагност", "провер", "статус", "состояни", "статисти", "очеред")):
        steps.append({"op": "health_check", "payload": {}, "is_mutating": 0})
        steps.append({"op": "queue_stats", "payload": {}, "is_mutating": 0})
        steps.append({"op": "storage_stats", "payload": {}, "is_mutating": 0})
        summary_parts.append("проверка здоровья системы, очереди и хранилища")

    elif any(w in low for w in ("бэкпап", "резерв", "копи", "backup")):
        steps.append({"op": "backup_data", "payload": {}, "is_mutating": 1})
        steps.append({"op": "list_backups", "payload": {}, "is_mutating": 0})
        summary_parts.append("создание резервной копии и проверка списка бэкапов")

    elif any(w in low for w in ("порядок", "чист", "обслуж", "завис", "очист")):
        steps.append({"op": "maintenance_cycle", "payload": {"keep_audit": 500, "snapshot_title": "auto_maintenance"},
                      "is_mutating": 1})
        summary_parts.append("цикл обслуживания (сброс зависших задач, обрезка аудита, снимок)")

    elif any(w in low for w in ("найд", "поиск", "ищи")) and any(w in low for w in ("заметк", "текст", "запис")):
        query = _extract_quoted_or_after_keyword(raw, ["про ", "по слову ", "найти ", "поиск "], default="")
        if not query:
            words = [w.strip(".!?'«»") for w in raw.split() if len(w.strip(".!?'«»")) > 3]
            query = words[-1] if words else ""
        steps.append({"op": "search_notes", "payload": {"query": query}, "is_mutating": 0})
        summary_parts.append(f"поиск по заметкам по запросу '{query}'")

    elif any(w in low for w in ("заметк", "запиш", "сохрани текст")):
        content = _extract_quoted_or_after_keyword(raw, ["заметку", "запиши", "текст"], default=raw)
        steps.append({"op": "write_note", "payload": {"name": "agent_note", "content": content}, "is_mutating": 1})
        summary_parts.append("сохранение новой заметки")

    elif any(w in low for w in ("список заметок", "все заметки", "покажи заметки")):
        steps.append({"op": "list_notes", "payload": {}, "is_mutating": 0})
        summary_parts.append("получение списка заметок")

    elif any(w in low for w in ("список отчетов", "список отчётов", "все отчеты", "все отчёты")):
        steps.append({"op": "list_reports", "payload": {}, "is_mutating": 0})
        summary_parts.append("получение списка отчётов")

    elif any(w in low for w in ("дайджест", "сводк", "итог", "отчет", "отчёт", "метри")):
        steps.append({"op": "export_digest", "payload": {"name": "agent_digest"}, "is_mutating": 1})
        steps.append({"op": "read_digest", "payload": {"name": "agent_digest"}, "is_mutating": 0})
        steps.append({"op": "export_metrics", "payload": {"title": "agent_metrics"}, "is_mutating": 1})
        summary_parts.append("сборка и чтение итогового дайджеста и метрик")

    elif any(w in low for w in ("одобр", "подтверд", "ожидающ")):
        steps.append({"op": "list_pending_approvals", "payload": {"limit": 20}, "is_mutating": 0})
        summary_parts.append("проверка задач, ожидающих одобрения")

    elif any(w in low for w in ("каталог", "товары всего", "сколько товаров", "find_products")):
        steps.append({"op": "find_products", "payload": {}, "is_mutating": 0})
        summary_parts.append("генерация отчета по каталогу товаров")

    else:
        steps.append({"op": "write_note", "payload": {"name": "goal_inbox", "content": f"Поставлена цель: {raw}"},
                      "is_mutating": 1})
        steps.append({"op": "health_check", "payload": {}, "is_mutating": 0})
        steps.append({"op": "export_digest", "payload": {"name": "agent_digest"}, "is_mutating": 1})
        summary_parts.append("фиксация новой цели в памяти агента + диагностика и сводка")

    plan_description = "; ".join(summary_parts)
    return plan_description, steps