import re
from typing import Any, Dict, List, Tuple


def _extract_quoted_or_after_keyword(text: str, keywords: List[str], default: str = "") -> str:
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

    # 0. Разбор входящих файлов (inbox)
    if any(w in low for w in ("входящ", "inbox", "разбери файл", "обработай файл", "прочитай файл", "выжимк")):
        steps.append({"op": "process_inbox", "payload": {}, "is_mutating": 1})
        steps.append({"op": "list_reports", "payload": {}, "is_mutating": 0})
        summary_parts.append("разбор новых файлов из data/inbox и обновление списка отчётов")

    # 1. Диагностика / здоровье / статус / статистика
    if any(w in low for w in ("здоров", "диагност", "провер", "статус", "состояни", "статистик", "очеред")):
        steps.append({"op": "health_check", "payload": {}, "is_mutating": 0})
        steps.append({"op": "queue_stats", "payload": {}, "is_mutating": 0})
        steps.append({"op": "storage_stats", "payload": {}, "is_mutating": 0})
        summary_parts.append("проверка здоровья системы, очереди и хранилища")

    # 2. Резервное копирование
    if any(w in low for w in ("бэкап", "резерв", "копи", "backup")):
        steps.append({"op": "backup_data", "payload": {}, "is_mutating": 1})
        steps.append({"op": "list_backups", "payload": {}, "is_mutating": 0})
        summary_parts.append("создание резервной копии и проверка списка бэкапов")

    # 3. Обслуживание / чистка / порядок
    if any(w in low for w in ("порядок", "чист", "обслуж", "завис", "очист")):
        steps.append(
            {
                "op": "maintenance_cycle",
                "payload": {"keep_audit": 500, "snapshot_title": "auto_maintenance"},
                "is_mutating": 1,
            }
        )
        summary_parts.append("цикл обслуживания (сброс зависших задач, обрезка аудита, снимок)")

    # 4. Поиск по заметкам
    if any(w in low for w in ("найд", "поиск", "ищи")) and any(w in low for w in ("заметк", "текст", "запис")):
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
    if any(w in low for w in ("список заметок", "все заметки", "покажи заметки")):
        steps.append({"op": "list_notes", "payload": {}, "is_mutating": 0})
        summary_parts.append("получение списка заметок")

    if any(w in low for w in ("список отчетов", "список отчётов", "все отчеты", "все отчёты")):
        steps.append({"op": "list_reports", "payload": {}, "is_mutating": 0})
        summary_parts.append("получение списка отчётов")

    # 7. Дайджест / итоговый отчёт / сводка
    if any(w in low for w in ("дайджест", "сводк", "итог", "отчет", "отчёт", "метрик")):
        steps.append({"op": "export_digest", "payload": {"name": "agent_digest"}, "is_mutating": 1})
        steps.append({"op": "read_digest", "payload": {"name": "agent_digest"}, "is_mutating": 0})
        steps.append({"op": "export_metrics", "payload": {"title": "agent_metrics"}, "is_mutating": 1})
        summary_parts.append("сборка и чтение итогового дайджеста и метрик")

    # 8. Одобрение / проверка ожидающих задач
    if any(w in low for w in ("одобр", "подтверд", "ожидающ")):
        steps.append({"op": "list_pending_approvals", "payload": {"limit": 20}, "is_mutating": 0})
        summary_parts.append("проверка задач, ожидающих одобрения")

    # Если цель нестандартная и ни одно правило явно не сработало —
    # фиксируем её в заметке и собираем актуальную сводку состояния агента
    if not steps:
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